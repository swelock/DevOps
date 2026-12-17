#!/usr/bin/env bash
set -euo pipefail
if [[ "$1" == local-incident ]]; then
    project=campus-lab
    out="reports/lab-$(date +%Y%m%d-%H%M%S)"
    mkdir -p "$out"
    revision=$(curl -fsS http://127.0.0.1:18080/version | jq -er .revision)
else
    [[ "$RUNNER_ENVIRONMENT" == github-hosted ]]
    project=campus-staging
    out=reports/staging
    revision=$GITHUB_SHA
fi
snapshot() {
    local phase=$1 revision=$2 status=200 ready=2 alarm='[]'
    if [[ $phase == incident ]]; then status=503; ready=0; alarm='["1"]'; fi
    for _ in {1..40}; do
        python3 monitoring/capture.py > "$out/$phase.json"
        if jq -e --arg sha "$revision" --argjson status "$status" --arg ready "$ready" --argjson alarm "$alarm" '
            .health.status == $status and .version.value.revision == $sha and
            .metrics.ready.value == [$ready] and .metrics.scrape.value == ["2"] and
            .metrics.node.value == ["1"] and .metrics.reporting.value == ["2"] and .metrics.database_alert.value == $alarm
        ' "$out/$phase.json" >/dev/null; then
            jq '{time, health, version, metrics: (.metrics | map_values(.value))}' "$out/$phase.json"
            return
        fi
        sleep 3
    done
    cat "$out/$phase.json"
    return 1
}
service() {
    docker ps -q --filter "label=com.docker.compose.project=$project" \
        --filter "label=com.docker.compose.service=$1"
}
case "$1" in
    before|after) snapshot "$1" "$2"; exit ;;
    local-incident) snapshot before "$revision" ;;
    incident) ;;
    *) exit 2 ;;
esac

db=$(service db)
[[ "$db" =~ ^[0-9a-f]{12}$ ]]
trap 'docker start "$db" >/dev/null' EXIT
docker stop "$db"
snapshot incident "$revision"
request=$(jq -er '.health.request_id' "$out/incident.json")
for app in app1 app2; do
    docker logs "$(service "$app")" 2>&1
done | jq -Rc --arg id "$request" 'fromjson? | select(.request_id == $id and .event == "database_unavailable" and .result == 503)' > "$out/incident-event.json"
jq -es 'length == 1' "$out/incident-event.json"
cat "$out/incident-event.json"
docker start "$db"
trap - EXIT
snapshot recovered "$revision"
if [[ $project == campus-staging ]]; then sudo python3 -I /opt/campus-release/release.py verify; fi
echo "Evidence saved in $out"
