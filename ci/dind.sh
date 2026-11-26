#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
source ci/images.env
workspace="$(pwd -P)"
: "${CI_CACHE_DIR:?Set CI_CACHE_DIR to a directory outside the checkout}"
: "${CI_DIND_NAME:?Set CI_DIND_NAME to a unique container name}"
mkdir -p "$CI_CACHE_DIR"
CI_CACHE_DIR="$(cd "$CI_CACHE_DIR" && pwd -P)"
case "$CI_CACHE_DIR/" in
    "$workspace/"*) echo "Use a cache directory outside the checkout" >&2; exit 2 ;;
esac
mkdir -p "$CI_CACHE_DIR/pip"

docker_in_dind() {
    docker exec "$CI_DIND_NAME" docker "$@"
}

case "${1:-}" in
    start)
        docker run --detach --privileged --cgroupns private --name "$CI_DIND_NAME" \
            --mount "type=bind,source=$workspace,target=/workspace" \
            --mount "type=bind,source=$CI_CACHE_DIR,target=/ci-cache" \
            --entrypoint /bin/sh "$DIND_IMAGE" -ec '
                # Delegate the private cgroup to nested containers with CPU and memory limits.
                if [ -f /sys/fs/cgroup/cgroup.controllers ]; then
                    cd /sys/fs/cgroup
                    mkdir dind-init
                    printf "%s\n" "$$" > dind-init/cgroup.procs
                    read -r controllers < cgroup.controllers
                    set --
                    for controller in $controllers; do
                        set -- "$@" "+$controller"
                    done
                    printf "%s " "$@" > cgroup.subtree_control
                fi
                exec dockerd --host=unix:///var/run/docker.sock
            '
        for ((attempt=1; attempt<=60; attempt++)); do
            sleep 1
            if docker_in_dind info >/dev/null 2>&1; then
                docker_in_dind build --build-arg "DIND_IMAGE=$DIND_IMAGE" \
                    -t campus-ci-checks -f /workspace/ci/Dockerfile /workspace/ci
                exit 0
            fi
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
            if [[ "$(docker inspect --format '{{.State.Running}}' "$CI_DIND_NAME")" == "true" ]]; then
                if [[ -n "${CI_LOCAL_OWNER:-}" ]]; then
                    docker exec "$CI_DIND_NAME" chown -R "$CI_LOCAL_OWNER" /workspace /ci-cache
                fi
                docker exec "$CI_DIND_NAME" chmod -R a+rX /ci-cache/pip || true
            fi
            docker rm --force --volumes "$CI_DIND_NAME" >/dev/null
        fi
        ;;
    *)
        echo "Usage: bash ci/dind.sh {start|run STAGE [BASE_SHA]|stop}" >&2
        exit 2
        ;;
esac
