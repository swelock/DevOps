#!/usr/bin/env bash
# Forced SSH command. Only a signed package may reach the local Docker daemon.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077
cd /opt/campus-release
export DOCKER_CONFIG=$PWD/docker-credentials
exec 8>receive.lock
flock -n 8
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
IFS= read -r -n 160 header
IFS= read -r -n 2048 signature
read -r sha hash run <<<"$header"
[[ "$sha" =~ ^[0-9a-f]{40}$ && "$hash" =~ ^[0-9a-f]{64}$ && "$run" =~ ^[1-9][0-9]{0,16}$ ]]
printf '%s' "$signature" | base64 -d >"$work/manifest.sig"
printf '%s %s %s\n' "$sha" "$hash" "$run" |
  ssh-keygen -Y verify -f allowed_signers -I campus -n campus-cd -s "$work/manifest.sig"
if [[ -f last-run && $run -lt $(cat last-run) ]]; then echo "Stale delivery rejected"; exit 1; fi
# Use a size bound even for a correctly signed request.
head -c 209715200 >"$work/image.tar.gz"
echo "$hash  $work/image.tar.gz" | sha256sum -c -
docker load --input "$work/image.tar.gz"
image="campus:$sha"
test "$(docker image inspect --format '{{.Architecture}}' "$image")" = arm64
test "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")" = "$sha"
tag="127.0.0.1:5000/campus:$sha"
docker tag "$image" "$tag"
docker push "$tag" >"$work/publish.log"
digest=$(sed -nE 's/^.*digest: (sha256:[a-f0-9]{64}) .*$/\1/p' "$work/publish.log")
[[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]]
python3 -I release.py deploy "$sha" "$digest"
python3 -I release.py verify
printf '%s\n' "$run" >last-run.tmp
mv last-run.tmp last-run
curl -fsS http://127.0.0.1:18080/version | jq -e --arg sha "$sha" 'select(.revision == $sha)'
