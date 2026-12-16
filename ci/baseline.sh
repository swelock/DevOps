#!/usr/bin/env bash
# Roll back to a real verified build. First installation can lack a predecessor.
set -euo pipefail
branches=("$GITHUB_REF_NAME")
[[ "$GITHUB_REF_NAME" == develop ]] || branches+=(develop)
[[ "$GITHUB_REF_NAME" == main ]] || branches+=(main)
for branch in "${branches[@]}"; do
    runs=$(gh api -X GET "repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/runs" \
        -f branch="$branch" -f event=push -f status=success -F per_page=5 \
        --jq '.workflow_runs[] | [.id, .head_sha] | @tsv')
    while read -r run sha; do
        [[ -n "$run" && "$sha" != "$GITHUB_SHA" ]] || continue
        # Legacy runs contained staging in CI. New runs must have a successful CD too.
        if ! gh api "repos/$GITHUB_REPOSITORY/actions/runs/$run/jobs" \
            --jq '.jobs[] | select(.name | startswith("Ubuntu staging")) | .conclusion' | grep -qx success; then
            deployed=$(gh api -X GET "repos/$GITHUB_REPOSITORY/actions/workflows/cd.yml/runs" \
                -f branch="$branch" -f event=push -f head_sha="$sha" -f status=success \
                --jq '.total_count')
            [[ "$deployed" -gt 0 ]] || continue
        fi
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
