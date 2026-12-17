#!/usr/bin/env bash
# The default branch doesn't need to contain workflow_run for an initial rollout.
set -euo pipefail
api="repos/$GITHUB_REPOSITORY/actions"
for _ in {1..170}; do
    if ! json=$(gh api -X GET "$api/workflows/ci.yml/runs" -f event=push \
        -f head_sha="$GITHUB_SHA" -f branch="$GITHUB_REF_NAME" -F per_page=5); then
        sleep 15
        continue
    fi
    run=$(jq -r '.workflow_runs | max_by(.id) | .id // empty' <<<"$json")
    if [[ -n "$run" ]]; then
        result=$(jq -r '.workflow_runs | max_by(.id) | .conclusion // "pending"' <<<"$json")
        echo "CI $run for $GITHUB_SHA: $result"
        if [[ "$result" == success ]]; then
            gh api "$api/runs/$run/jobs" | jq -e 'any(.jobs[]; .name=="DinD gates" and .conclusion=="success")'
            echo "run=$run" >> "$GITHUB_OUTPUT"
            echo "Verified [CI run $run]($GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$run) for $GITHUB_SHA" >> "$GITHUB_STEP_SUMMARY"
            exit 0
        fi
        [[ "$result" == pending ]] || exit 1
    fi
    sleep 15
done
echo "No successful CI run for the requested commit" >&2
exit 1
