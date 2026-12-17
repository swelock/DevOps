PYTHON ?= python3
VENV = .venv/bin/python
FILE ?=

.PHONY: setup run test test-raw style sast quality format migrate backup restore mutation-check deploy-check verify ci-verify up down container-check postgres-check container-env container-policy container-backup container-restore
setup:
	$(PYTHON) -m venv .venv
	$(VENV) -m pip install -r requirements-dev.txt
	$(VENV) -m scripts.manage setup
run:
	$(VENV) run.py
test:
	mkdir -p reports
	$(VENV) -m pytest -q --explain --junitxml=reports/tests.xml --cov=campus --cov-branch --cov-report=term-missing --cov-report=xml:reports/coverage.xml --cov-report=html:reports/htmlcov --cov-fail-under=80
test-raw:
	$(VENV) -m pytest -v
style:
	$(VENV) -m ruff check .
	$(VENV) -m ruff format --check .
sast:
	mkdir -p reports
	$(VENV) -m bandit -r campus scripts migrations container release monitoring run.py -f json -o reports/bandit.json
quality: style sast
format:
	$(VENV) -m ruff format .
migrate:
	$(VENV) -m scripts.manage migrate
backup:
	$(VENV) -m scripts.manage backup $(if $(FILE),--file "$(FILE)",)
restore:
	$(VENV) -m scripts.manage restore $(if $(FILE),--file "$(FILE)",)
mutation-check:
	$(VENV) -m scripts.check_mutations
postgres-check:
	$(VENV) -m scripts.check_postgres
deploy-check:
	@for script in deploy/scripts/*.sh deploy/runner/*.sh ci/*.sh scripts/*.sh release/ssh-entrypoint; do bash -n "$$script" || exit 1; done
	@command -v rg >/dev/null
	@rg -n 'DATABASE_PASSWORD=[^$$<[:space:]]' --glob '*.sh' --glob '*.env*' --glob '*.service' deploy .env.example; test $$? -eq 1
	@rg -n 'postgres(ql)?://[^:[:space:]]+:[^@[:space:]]+@' --glob '!*.md' --glob '!*.example' .; test $$? -eq 1
verify:
	$(MAKE) quality
	$(MAKE) test
	$(MAKE) mutation-check
	$(MAKE) deploy-check
	git diff --check
CI_BASE ?= origin/develop
ci-verify:
	bash ci/local.sh "$(CI_BASE)"
CONTAINER_ENV ?= .env.container
container-env:
	CONTAINER_ENV=$(CONTAINER_ENV) $(PYTHON) -m scripts.container_env
up: container-check
	$(MAKE) container-env
	docker compose --env-file $(CONTAINER_ENV) build app1
	docker compose --env-file $(CONTAINER_ENV) up --no-build -d --wait
# down deliberately preserves all working data volumes.
down:
	docker compose --env-file $(CONTAINER_ENV) down
container-check:
	$(PYTHON) -m scripts.check_container
container-policy:
	$(PYTHON) -m scripts.check_container --policy-only
container-backup:
	CONTAINER_ENV=$(CONTAINER_ENV) $(PYTHON) -m scripts.container_backup backup $(if $(FILE),--file "$(FILE)",)

PROJECT ?= campus-restored
container-restore: container-check
	CONTAINER_ENV=$(CONTAINER_ENV) $(PYTHON) -m scripts.container_backup restore --project $(PROJECT) $(if $(FILE),--file "$(FILE)",)

.PHONY: lab-up lab-down lab-status lab-incident
lab-up lab-down lab-status lab-incident:
	bash scripts/lab.sh $(@:lab-%=%)

.PHONY: start submit
start submit:
	bash ci/submit.sh $@
