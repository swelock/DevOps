#!/bin/bash
# Fail closed before the first workflow step. No checkout or PR jobs on this VM.
set -eu
test "$GITHUB_REPOSITORY" = swelock/DevOps
test "$GITHUB_EVENT_NAME" = push
test "$GITHUB_WORKFLOW_REF" = "swelock/DevOps/.github/workflows/cd.yml@$GITHUB_REF"
case "$GITHUB_REF" in
  refs/heads/main|refs/heads/develop) ;;
  *) test -f /etc/campus-actions/bootstrap-sha && test "$GITHUB_SHA" = "$(cat /etc/campus-actions/bootstrap-sha)" ;;
esac
