#!/usr/bin/env bash
# Local lab data lives in its own project. Never use the original LR4 volumes.
set -euo pipefail
cd "$(dirname "$0")/.."
compose=(docker compose -p campus-lab --env-file .env.lab -f compose.yaml -f monitoring/compose.yaml)
case "$1" in
    up)
        if [[ ! -e .env.lab ]]; then
            umask 077
            python3 - <<'PY'
from secrets import token_hex
with open(".env.lab", "x") as env:
    for key in ("SECRET_KEY", "POSTGRES_PASSWORD", "APP_DATABASE_PASSWORD",
                "GRAFANA_ADMIN_PASSWORD", "LAB_PASSWORD"):
        print(f"{key}={token_hex(32)}", file=env)
    print("CONTAINER_BIND=127.0.0.1\nCONTAINER_PORT=18080\nGRAFANA_PORT=13000\nPROMETHEUS_PORT=19090", file=env)
PY
        fi
        APP_REVISION="$(git rev-parse HEAD)"
        export APP_REVISION
        "${compose[@]}" build app1
        "${compose[@]}" up -d --no-build --wait --wait-timeout 160
        python3 - <<'PY' | "${compose[@]}" exec -T app1 flask --app campus:create_app sync-smoke-user
import json
from pathlib import Path
lines = Path(".env.lab").read_text().splitlines()
print(json.dumps(dict(username="operator", password=next(
    line.split("=", 1)[1] for line in lines if line.startswith("LAB_PASSWORD=")))))
PY
        curl -fsS http://127.0.0.1:18080/version
        ;;
    status) python3 monitoring/capture.py ;;
    down) "${compose[@]}" down ;;
    incident)
        test -f .env.lab
        bash ci/observe.sh local-incident
        ;;
    *) exit 2 ;;
esac
