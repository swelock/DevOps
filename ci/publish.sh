#!/usr/bin/env bash
set -euo pipefail

source ci/images.env
: "${REGISTRY_USERNAME:?Set the environment secret REGISTRY_USERNAME}"
: "${REGISTRY_PASSWORD:?Set the environment secret REGISTRY_PASSWORD}"
[[ "${GITHUB_SHA:-}" =~ ^[0-9a-f]{40}$ ]]
registry=registry.campus.test:5000
ca_target="/etc/docker/certs.d/$registry/ca.crt"
ca="${REGISTRY_CA_FILE:-$ca_target}"
candidate="$(cd "$1" && pwd -P)"
name="campus-publish-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
test -r "$ca"

docker run --detach --privileged --network campus-registry --name "$name" \
    --mount "type=bind,source=$ca,target=$ca_target,readonly" \
    --mount "type=bind,source=$candidate,target=/candidate,readonly" \
    --entrypoint dockerd "$DIND_IMAGE" --host=unix:///var/run/docker.sock \
    --bridge=none --iptables=false --ip6tables=false
trap 'docker rm --force --volumes "$name" >/dev/null' EXIT

for ((attempt=1; attempt<=60; attempt++)); do
    if docker exec "$name" docker info >/dev/null 2>&1; then
        break
    fi
    sleep 1
done
docker exec "$name" docker info >/dev/null
docker exec --workdir /candidate "$name" sha256sum -c sha256sum.txt
docker exec "$name" docker load --input /candidate/campus.tar.gz

image="campus:$GITHUB_SHA"
revision="$(docker exec "$name" docker image inspect \
    --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")"
[[ "$revision" == "$GITHUB_SHA" ]]
printf '%s\n' "$REGISTRY_PASSWORD" | docker exec --interactive "$name" \
    docker login --username "$REGISTRY_USERNAME" --password-stdin "$registry"
docker exec "$name" docker tag "$image" "$registry/$image"
publication="$(docker exec "$name" docker push "$registry/$image")"
printf '%s\n' "$publication"
digest="$(printf '%s\n' "$publication" | sed -nE 's/^.*digest: (sha256:[a-f0-9]{64}) .*$/\1/p')"
[[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]]
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    printf 'digest=%s\n' "$digest" >> "$GITHUB_OUTPUT"
fi
