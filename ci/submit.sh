#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ -z "$(git status --porcelain)" ]] || { echo "Сначала сохраните изменения в коммитах."; exit 1; }
case "$1" in
    start)
        [[ "${ISSUE:-}" =~ ^[1-9][0-9]*$ && "${SLUG:-}" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]]
        [[ "$(gh issue view "$ISSUE" --json state --jq .state)" == OPEN ]]
        git fetch origin develop
        git switch --no-track -c "feature/$ISSUE-$SLUG" origin/develop
        ;;
    submit)
        branch=$(git branch --show-current)
        [[ "$branch" =~ ^(feature|hotfix)/([1-9][0-9]*)-[a-z0-9]+(-[a-z0-9]+)*$ ]]
        issue=${BASH_REMATCH[2]}
        base=develop
        if [[ "$branch" == hotfix/* ]]; then base=main; fi
        [[ "$(gh issue view "$issue" --json state --jq .state)" == OPEN ]]
        git fetch origin "$base"
        git merge-base --is-ancestor "origin/$base" HEAD
        sha=$(git rev-parse HEAD)
        make verify
        [[ -z "$(git status --porcelain)" && "$(git rev-parse HEAD)" == "$sha" ]]
        git -c credential.helper= -c 'credential.helper=!gh auth git-credential' push -u origin "$branch"
        if [[ -z "$(gh pr list -H "$branch" --json number --jq '.[].number')" ]]; then
            gh pr create --head "$branch" --base "$base" --title "$(gh issue view "$issue" --json title --jq .title)" --body "Refs #$issue"
        fi
        ;;
    *) exit 2 ;;
esac
