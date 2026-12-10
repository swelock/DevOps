#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
repository="$(pwd -P)"
: "${1:?Usage: bash ci/local.sh BASE_REF [--publish]}"
base="$(git rev-parse --verify --end-of-options "$1^{commit}")"
revision="$(git rev-parse HEAD)"
if [[ -n "${2:-}" && "$2" != "--publish" ]]; then
    echo "Expected --publish or no second argument" >&2
    exit 2
fi

scratch="$(mktemp -d)"
run_id="$(basename "$scratch")"
export CI_DIND_NAME="campus-ci-$run_id"
export CI_CACHE_DIR="$scratch/cache"
if [[ "$(uname -s)" == "Linux" ]]; then
    CI_LOCAL_OWNER="$(id -u):$(id -g)"
    export CI_LOCAL_OWNER
fi
reports="$repository/reports/ci-$run_id"
mkdir -p "$reports"
printf 'Reports: %s\n' "$reports"

finish() {
    if [[ -d "$scratch/project/.git" ]]; then
        cd "$scratch/project"
        bash ci/dind.sh stop
        if [[ -d reports ]]; then
            find reports -maxdepth 1 -type f -exec cp {} "$reports/" \;
            if [[ -d reports/htmlcov ]]; then
                cp -R reports/htmlcov "$reports/"
            fi
        fi
    fi
    rm -rf -- "$scratch"
}
trap finish EXIT
git clone --quiet --no-local "$repository" "$scratch/project"
cd "$scratch/project"
git checkout --quiet --detach "$revision"

bash ci/dind.sh start 2>&1 | tee "$reports/start.log"
for stage in secrets setup style tests migrations backup security monitoring containers build scan-image; do
    printf '\n== %s ==\n' "$stage"
    bash ci/dind.sh run "$stage" "$base" 2>&1 | tee "$reports/$stage.log"
done

if [[ "${2:-}" == "--publish" ]]; then
    export GITHUB_SHA="$revision" GITHUB_RUN_ID="$run_id" GITHUB_RUN_ATTEMPT=1
    bash ci/dind.sh run export
    bash ci/publish.sh reports/candidate 2>&1 | tee "$reports/publish.log"
fi
