#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
source ci/images.env
workspace="$(pwd -P)"
: "${CI_CACHE_DIR:?Set CI_CACHE_DIR to a directory outside the checkout}"
: "${CI_DIND_NAME:?Set CI_DIND_NAME to a unique container name}"
CI_CACHE_DIR="$(realpath -m "$CI_CACHE_DIR")"
case "$CI_CACHE_DIR/" in
    "$workspace/"*) echo "Use a cache directory outside the checkout" >&2; exit 2 ;;
esac
mkdir -p "$CI_CACHE_DIR/pip"

docker_in_dind() {
    docker exec "$CI_DIND_NAME" docker "$@"
}

case "${1:-}" in
    start)
        docker run --detach --privileged --name "$CI_DIND_NAME" \
            --mount "type=bind,source=$workspace,target=/workspace" \
            --mount "type=bind,source=$CI_CACHE_DIR,target=/ci-cache" \
            --entrypoint dockerd "$DIND_IMAGE" --host=unix:///var/run/docker.sock
        for ((attempt=1; attempt<=60; attempt++)); do
            if docker_in_dind info >/dev/null 2>&1; then
                docker_in_dind build --build-arg "DIND_IMAGE=$DIND_IMAGE" \
                    -t campus-ci-checks -f /workspace/ci/Dockerfile /workspace/ci
                exit 0
            fi
            sleep 1
        done
        docker logs "$CI_DIND_NAME" >&2
        exit 1
        ;;
    run)
        shift
        # Loopback here belongs to DinD, where the LR4 check publishes its test port.
        docker_in_dind run --rm --network host \
            --mount type=bind,source=/workspace,target=/workspace \
            --mount type=bind,source=/ci-cache,target=/ci-cache \
            --mount type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock \
            --workdir /workspace --env PIP_CACHE_DIR=/ci-cache/pip \
            campus-ci-checks bash ci/check.sh "$@"
        ;;
    stop)
        if docker container inspect "$CI_DIND_NAME" >/dev/null 2>&1; then
            docker exec "$CI_DIND_NAME" chmod -R a+rX /ci-cache/pip || true
            docker rm --force --volumes "$CI_DIND_NAME" >/dev/null
        fi
        ;;
    *)
        echo "Usage: bash ci/dind.sh {start|run STAGE [BASE_SHA]|stop}" >&2
        exit 2
        ;;
esac
