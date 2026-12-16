#!/usr/bin/env bash
# Prefer the last pre-feature build for the lab. After it expires, use the
# latest verified image on the current branch. A first install has no rollback.
set -euo pipefail
for branch in feature/lr6-8 "$GITHUB_REF_NAME"; do
    runs=$(gh api -X GET "repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/runs" \
        -f branch="$branch" -f event=push -f status=success -F per_page=5 \
        --jq '.workflow_runs[] | [.id, .head_sha] | @tsv')
    while read -r run sha; do
        [[ -n "$run" && "$sha" != "$GITHUB_SHA" ]] || continue
        name="campus-image-$sha"
        artifacts=$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$run/artifacts" \
            --jq '.artifacts[] | select(.expired == false) | .name')
        if grep -Fxq "$name" <<< "$artifacts"; then
            gh run download "$run" -n "$name" -D "$RUNNER_TEMP/campus/base"
            echo "Baseline $sha from run $run"
            echo "BASELINE_SHA=$sha" >> "$GITHUB_ENV"
            exit 0
        fi
    done <<< "$runs"
done
echo "No earlier verified artifact available, installing the first release."
