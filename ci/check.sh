#!/usr/bin/env bash
set -euo pipefail
source ci/images.env
mkdir -p reports

sha="$(git rev-parse HEAD)"
image="campus:$sha"

case "${1:-}" in
    route)
        python ci/gitflow.py route "$2" "$3"
        ;;
    setup)
        python -m venv .venv
        .venv/bin/python -m pip install --upgrade pip==26.3
        .venv/bin/python -m pip install -r requirements-dev.txt
        # Keep the auditor isolated from the application environment.
        python -m venv /ci-cache/audit
        /ci-cache/audit/bin/python -m pip install pip-audit==2.10.1
        ;;
    secrets)
        if [[ ! "${2:-}" =~ ^[0-9a-f]{40}$ ]]; then
            echo "Expected the event base SHA (or all zeros for a new ref)" >&2
            exit 2
        fi
        base="$2"
        if [[ "$base" == 0000000000000000000000000000000000000000 ]]; then
            base="$(git merge-base HEAD origin/develop 2>/dev/null || git merge-base HEAD origin/main)"
        fi
        # Scan the committed tree plus the introduced commits, including deleted secrets.
        tree="$(mktemp -d /workspace/reports/scan.XXXXXXXX)"
        trap 'rm -rf -- "$tree"' EXIT
        git archive HEAD | tar -xf - -C "$tree"
        docker run --rm --mount type=bind,source=/workspace,target=/workspace \
            "$GITLEAKS_IMAGE" dir "$tree" --redact=100 --report-format json \
            --report-path /workspace/reports/gitleaks-tree.json
        docker run --rm --mount type=bind,source=/workspace,target=/workspace \
            -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/workspace \
            "$GITLEAKS_IMAGE" git /workspace --log-opts "$base..HEAD" --redact=100 \
            --report-format json --report-path /workspace/reports/gitleaks-commits.json
        ;;
    style)
        make style
        ;;
    tests)
        make test mutation-check
        ;;
    migrations)
        directory="$(mktemp -d)"
        trap 'rm -rf -- "$directory"' EXIT
        export DATABASE_ENGINE=sqlite DATABASE_PATH="$directory/migrations.sqlite3"
        make migrate
        make migrate
        ;;
    backup)
        directory="$(mktemp -d)"
        trap 'rm -rf -- "$directory"' EXIT
        export DATABASE_ENGINE=sqlite DATABASE_PATH="$directory/source.sqlite3"
        make migrate
        .venv/bin/python - "$DATABASE_PATH" <<'PY'
import sqlite3
import sys

with sqlite3.connect(sys.argv[1]) as db:
    db.execute("INSERT INTO buildings (name, address) VALUES (?, ?)", ("CI корпус", "Москва"))
PY
        make backup FILE="$directory/copy.sqlite3"
        DATABASE_PATH="$directory/restored.sqlite3" make restore FILE="$directory/copy.sqlite3"
        .venv/bin/python - "$DATABASE_PATH" "$directory/restored.sqlite3" <<'PY'
import sqlite3
import sys
from pathlib import Path


def snapshot(filename):
    uri = Path(filename).as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise SystemExit("SQLite integrity check failed")
        return list(db.iterdump())


if snapshot(sys.argv[1]) != snapshot(sys.argv[2]):
    raise SystemExit("Restored database differs from its source")
print("SQLite backup and restore: schema and rows match")
PY
        ;;
    security)
        make sast deploy-check
        git diff --check
        /ci-cache/audit/bin/python -m pip_audit --strict \
            --path "$(.venv/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')" \
            --format json --output reports/pip-audit.json
        ;;
    monitoring)
        image="$(.venv/bin/python -c 'from pathlib import Path; import yaml; print(yaml.safe_load(Path("monitoring/compose.yaml").read_text())["services"]["prometheus"]["image"])')"
        docker run --rm --entrypoint /bin/promtool \
            --mount type=bind,source=/workspace/monitoring/prometheus,target=/etc/prometheus/campus,readonly \
            --workdir /etc/prometheus/campus "$image" check config prometheus.yml
        docker run --rm --entrypoint /bin/promtool \
            --mount type=bind,source=/workspace/monitoring/prometheus,target=/etc/prometheus/campus,readonly \
            --workdir /etc/prometheus/campus "$image" test rules rules.test.yml
        ;;
    containers)
        make container-check 2>&1 | tee reports/container-check.log
        ;;
    build)
        docker build --build-arg "APP_REVISION=$sha" --tag "$image" .
        ;;
    scan-image)
        mkdir -p /ci-cache/trivy
        docker run --rm \
            --mount type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock \
            --mount type=bind,source=/workspace/reports,target=/reports \
            --mount type=bind,source=/ci-cache/trivy,target=/cache \
            "$TRIVY_IMAGE" image --cache-dir /cache --image-src docker --scanners vuln \
            --severity HIGH,CRITICAL --exit-code 1 --format json --output /reports/trivy.json \
            "$image"
        ;;
    export)
        mkdir -p reports/candidate
        docker save "$image" | gzip > reports/candidate/campus.tar.gz
        (cd reports/candidate && sha256sum campus.tar.gz > sha256sum.txt)
        ;;
    *)
        echo "Unknown CI stage" >&2
        exit 2
        ;;
esac
