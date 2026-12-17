"""Rehearse release acceptance using disposable Docker resources on loopback."""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess  # nosec B404
import sys
import tempfile
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from release.release import ReleaseHost, identity, require

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = "registry@sha256:82f6ff4a7f982960c8aa51617fea3aabc485df6e55cce80d22deb1de36f1bc3c"


def run(*args, cwd=ROOT, stdin=None, capture=False, check=True):
    return subprocess.run(  # nosec B603
        args, cwd=cwd, stdin=stdin, text=True, capture_output=capture, check=check, timeout=600
    )


def available_ports():
    with socket.socket() as app, socket.socket() as registry:
        for listener in (app, registry):
            listener.bind(("127.0.0.1", 0))
        return app.getsockname()[1], registry.getsockname()[1]


def prepare(root, project, app_port, registry_address):
    for name in ("container", "release"):
        shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns("__pycache__"))
    # Accelerate only the three app-image healthchecks in the rehearsal.
    stack = (ROOT / "compose.yaml").read_text().replace("retries: 30", "retries: 6", 1)
    (root / "compose.yaml").write_text(stack)
    shutil.copyfile(ROOT / "release/release.py", root / "release.py")
    (root / "settings.json").write_text(
        json.dumps({"registry": registry_address, "project": project, "port": app_port})
    )
    (root / "smoke.json").write_text(
        json.dumps({"username": "defense-smoke", "password": secrets.token_hex(24)})
    )
    (root / "runtime.env").write_text(
        "".join(
            f"{name}={secrets.token_hex(32)}\n"
            for name in ("SECRET_KEY", "POSTGRES_PASSWORD", "APP_DATABASE_PASSWORD")
        )
    )
    # A disposable DOCKER_CONFIG needs its own plugin link on Docker Desktop for Mac.
    default_plugin = Path("/Applications/Docker.app/Contents/Resources/cli-plugins/docker-compose")
    if default_plugin.is_file():
        plugins = root / "docker-credentials/cli-plugins"
        plugins.mkdir(parents=True)
        (plugins / "docker-compose").symlink_to(default_plugin)


def publish(repository, local_image, tag):
    target = f"{repository}:{tag}"
    run("docker", "tag", local_image, target)
    output = run("docker", "push", target, capture=True).stdout
    match = re.search(r"digest: (sha256:[a-f0-9]{64})", output)
    require(match is not None, "Registry did not return a digest")
    release = identity(tag, match[1])
    print(f"REGISTRY {tag}@{release['digest']}", flush=True)
    return release


def variant(root, base, candidate, revision, scenario, source_revision):
    fixture = root / scenario
    fixture.mkdir()
    dockerfile = [
        f"FROM {base}",
        f"ENV APP_REVISION={revision}",
        f"LABEL org.opencontainers.image.revision={revision}",
    ]
    if scenario != "second":
        source = run("git", "show", f"{source_revision}:campus/__init__.py", capture=True).stdout
        old, new = {
            "smoke": (
                "return jsonify(dict(rows.fetchone()))",
                "return jsonify(rooms=-1, capacity=0)",
            ),
            "health": (
                'return jsonify(status="ok", database="ok")',
                'return jsonify(status="exercise failure"), 503',
            ),
        }[scenario]
        require(source.count(old) == 1, f"The {scenario} exercise needs a source update")
        (fixture / "exercise.py").write_text(source.replace(old, new))
        dockerfile.append("COPY --chmod=0644 exercise.py /app/campus/__init__.py")
    (fixture / "Dockerfile.exercise").write_text("\n".join(dockerfile) + "\n")
    run("docker", "build", "-f", "Dockerfile.exercise", "-t", candidate, ".", cwd=fixture)


def exercise(root, project, scenarios):
    app_port, registry_port = available_ports()
    registry_address = f"127.0.0.1:{registry_port}"
    registry_name = project + "-registry"
    prepare(root, project, app_port, registry_address)
    host = ReleaseHost(root)
    source_revision = run("git", "rev-parse", "HEAD", capture=True).stdout.strip()
    baseline_image = f"{project}:baseline"
    image_refs = [baseline_image]
    opener = build_opener(ProxyHandler({}))
    stable = None
    registry_started = False

    def version(expected):
        with opener.open(f"http://127.0.0.1:{app_port}/version", timeout=5) as reply:
            running = json.load(reply)["revision"]
        require(running == expected, f"Unexpected /version: {running}")
        print(f"VERSION_OK {running}", flush=True)

    def cli(*args, expected=0, message=""):
        result = run(sys.executable, "-I", "release.py", *args, cwd=root, capture=True, check=False)
        output = result.stdout + result.stderr
        print(output, end="", flush=True)
        require(
            result.returncode == expected and message in output,
            f"Unexpected release result ({result.returncode}): expected {expected} and {message!r}",
        )
        return output

    def deploy(release, **kwargs):
        return cli("deploy", release["tag"], release["digest"], **kwargs)

    def new_release(scenario):
        label = f"{project}:{scenario}"
        revision = hashlib.sha256(f"{source_revision}:{scenario}".encode()).hexdigest()[:40]
        variant(root, baseline_image, label, revision, scenario, source_revision)
        image_refs.extend((label, f"{host.repository}:{revision}"))
        return publish(host.repository, label, revision)

    try:
        run(
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            registry_name,
            "-p",
            f"127.0.0.1:{registry_port}:5000",
            REGISTRY,
        )
        registry_started = True
        snapshot = root / "source.tar"
        run("git", "archive", f"--output={snapshot}", source_revision)
        with snapshot.open("rb") as context:
            run(
                "docker",
                "build",
                "--build-arg",
                f"APP_REVISION={source_revision}",
                "-t",
                baseline_image,
                "-",
                stdin=context,
            )
        image_refs.append(f"{host.repository}:{source_revision}")
        stable = publish(host.repository, baseline_image, source_revision)
        print("Подготовка: принимаем исходный релиз и запоминаем его /version", flush=True)
        deploy(stable)
        version(stable["tag"])
        if "tag" in scenarios:
            print("1. Неверный тег", flush=True)
            cli("deploy", "1" * 40, stable["digest"], expected=1, message="Pull release tag failed")
            version(stable["tag"])
        if "variable" in scenarios:
            print("2. Отсутствует обязательная переменная SECRET_KEY", flush=True)
            path = root / "runtime.env"
            saved = path.read_text()
            try:
                path.write_text(
                    "\n".join(
                        line for line in saved.splitlines() if not line.startswith("SECRET_KEY=")
                    )
                )
                deploy(stable, expected=1, message="Validate environment failed")
            finally:
                path.write_text(saved)
            version(stable["tag"])
        if "health" in scenarios:
            print("3. Неуспешный healthcheck отдельного образа", flush=True)
            bad = new_release("health")
            output = deploy(
                bad, expected=1, message="Start release replicas and wait for healthchecks failed"
            )
            require(f"ROLLBACK_OK {stable['tag']}" in output, "Rollback was not confirmed")
            version(stable["tag"])
        if "smoke" in scenarios:
            print("4. Приложение запустилось, но пользовательский сценарий сломан", flush=True)
            bad = new_release("smoke")
            output = deploy(bad, expected=1, message="Room summary count is incorrect")
            require(f"ROLLBACK_OK {stable['tag']}" in output, "Rollback was not confirmed")
            version(stable["tag"])
        if "rollback" in scenarios:
            print("6. Второй релиз и ручной возврат предыдущей версии", flush=True)
            second = new_release("second")
            deploy(second)
            version(second["tag"])
            cli("rollback", message="RELEASE_OK")
            version(stable["tag"])
        if "registry" in scenarios:
            print("5. Останавливаем демонстрационный Registry", flush=True)
            run("docker", "stop", registry_name)
            registry_started = False
            deploy(stable, expected=1, message="Pull release tag failed")
            version(stable["tag"])
        cli("verify", message="HEALTH_OK")
        print("ЛР6: все выбранные сценарии прошли", flush=True)
    finally:
        try:
            if stable:
                host.compose(
                    stable, "down", "--volumes", "--remove-orphans", operation="Remove demo stack"
                )
        finally:
            if registry_started:
                run("docker", "stop", registry_name, capture=True, check=False)
            run("docker", "image", "rm", *image_refs, capture=True, check=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cases = ("tag", "variable", "health", "smoke", "registry", "rollback")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--full", action="store_true", help="run all six cases")
    selection.add_argument("--scenario", choices=cases, help="run a single defense case")
    args = parser.parse_args()
    scenarios = (args.scenario,) if args.scenario else cases
    if not args.full and not args.scenario:
        scenarios = tuple(case for case in cases if case != "health")
    run("docker", "info", capture=True)
    os.umask(0o077)
    project = "campus-defense6-" + secrets.token_hex(4)
    print(f"Изолированный Docker-стенд: {project}. SHA пробных образов синтетические.", flush=True)
    with tempfile.TemporaryDirectory(prefix=project + "-") as directory:
        exercise(Path(directory), project, scenarios)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.SubprocessError, URLError) as error:
        sys.exit(f"Показ ЛР6 прерван: {error}")
