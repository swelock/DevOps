"""Isolated Linux container acceptance; never touches the working Compose volumes."""

import argparse
import copy
import json
import os
import re
import secrets
import socket
import subprocess  # nosec B404
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def policy(config):
    """Reject unsafe rendered Compose before building or starting anything."""
    services = config["services"]
    require(set(services) == {"db", "migrate", "app1", "app2", "nginx"}, "Unexpected services")
    for name, service in services.items():
        image = service.get("image", "")
        require(image and ":latest" not in image, f"{name}: latest is forbidden")
        build = service.get("build", {})
        if build:
            require(
                set(build.get("args", {})) <= {"APP_REVISION"} and not build.get("secrets"),
                f"{name}: no build-time secrets",
            )
        if not build:
            require("@sha256:" in image, f"{name}: immutable image digest required")
        require(
            service.get("user", "").split(":")[0] not in ("", "0", "root"),
            f"{name}: explicit non-root user required",
        )
        health = service.get("healthcheck", {})
        require(
            health.get("test") and not health.get("disable") and health["test"][0] != "NONE",
            f"{name}: enabled healthcheck required",
        )
        require(
            int(service.get("mem_limit", 0)) > 0
            and float(service.get("cpus", 0)) > 0
            and service.get("pids_limit", 0) > 0,
            f"{name}: resource limits required",
        )
        require(
            not service.get("privileged") and service.get("network_mode") != "host",
            f"{name}: privileged/host network forbidden",
        )
        ports = service.get("ports", [])
        require(
            (name == "nginx" and len(ports) == 1 and ports[0]["target"] == 8080)
            or (name != "nginx" and not ports),
            f"{name}: extra published ports",
        )
        require("backend" in service.get("networks", {}), f"{name}: backend required")
        if name != "nginx":
            require(set(service["networks"]) == {"backend"}, f"{name}: external network forbidden")
    require(config["networks"]["backend"].get("internal"), "Backend must be internal")
    require(
        services["migrate"]["depends_on"]["db"]["condition"] == "service_healthy",
        "Migration must wait for DB health",
    )
    for name in ("app1", "app2"):
        require(
            services[name]["depends_on"]["migrate"]["condition"]
            == "service_completed_successfully",
            "App must wait for migrations",
        )
    require(any(v.get("type") == "volume" for v in services["db"]["volumes"]), "DB volume required")
    dockerfile = (ROOT / "Dockerfile").read_text()
    require(re.search(r"^FROM .+@sha256:[a-f0-9]{64}$", dockerfile, re.M), "Pin Docker base digest")
    require(re.search(r"^USER (?!root|0\b)\S+", dockerfile, re.M), "Docker USER required")
    require(
        "HEALTHCHECK " in dockerfile and "HEALTHCHECK NONE" not in dockerfile,
        "Docker healthcheck required",
    )
    require(
        "STOPSIGNAL SIGTERM" in dockerfile and 'CMD ["gunicorn"' in dockerfile,
        "Exec Gunicorn and SIGTERM required",
    )
    for line in dockerfile.splitlines():
        if line.startswith(("COPY ", "ADD ")):
            require(
                not re.search(r"(?:\s\.\s|\.env|secret|\.pem|\.key)", line, re.I),
                "Broad COPY / secret COPY forbidden",
            )
        if line.startswith(("ARG ", "ENV ")):
            require(not re.search(r"PASSWORD|SECRET_KEY|TOKEN", line), "No build-time secrets")
    ignored = (ROOT / ".dockerignore").read_text().splitlines()
    require(
        all(item in ignored for item in (".env", ".env.*", ".git", "*.key", "*.pem")),
        "Secret exclusions required",
    )


def reject_probes(config):
    """The policy itself must reject representative forbidden changes."""
    mutations = [
        ("latest", lambda c: c["services"]["db"].update(image="postgres:latest")),
        ("root", lambda c: c["services"]["app1"].update(user="0:0")),
        ("health", lambda c: c["services"]["db"]["healthcheck"].update(disable=True)),
        ("ports", lambda c: c["services"]["db"].update(ports=[{"target": 5432}])),
        ("limits", lambda c: c["services"]["app1"].update(mem_limit=0)),
    ]
    for name, mutate in mutations:
        candidate = copy.deepcopy(config)
        mutate(candidate)
        try:
            policy(candidate)
        except RuntimeError:
            continue
        raise RuntimeError("Policy accepted forbidden mutation: " + name)
    print("PASS policy and 5 forbidden-change probes", flush=True)


def run(args, *, data=None, binary=False):
    # argv only; generated secrets are in a 0600 env file, never command arguments.
    environment = os.environ.copy()
    if "--env-file" in args:
        for line in Path(args[args.index("--env-file") + 1]).read_text().splitlines():
            environment.pop(line.partition("=")[0], None)
    result = subprocess.run(  # nosec B603
        args,
        cwd=ROOT,
        env=environment,
        input=data,
        capture_output=True,
        text=not binary,
        timeout=600,
    )
    if result.returncode:
        details = (
            (result.stdout + result.stderr).decode(errors="replace")
            if binary
            else result.stdout + result.stderr
        )
        if "--env-file" in args:
            env_path = Path(args[args.index("--env-file") + 1])
            for line in env_path.read_text().splitlines():
                key, _, value = line.partition("=")
                if value and ("PASSWORD" in key or "SECRET" in key):
                    details = details.replace(value, "<redacted>")
        print(details[-6000:], flush=True)
        raise RuntimeError(f"Command failed ({result.returncode}): " + " ".join(args[:8]))
    return result.stdout


def wait_for(description, check):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(1)
    raise RuntimeError(f"Timed out: {description}")


def check_database_outage(compose, port):
    def health(status):
        try:
            with urllib.request.urlopen(  # nosec B310
                f"http://127.0.0.1:{port}/health", timeout=3
            ) as reply:
                return reply.status == status
        except HTTPError as error:
            with error:
                return error.headers.get("X-Request-ID") if error.code == status else None
        except (URLError, TimeoutError):
            return None

    def metrics(ready):
        samples = [
            compose(
                "exec",
                "-T",
                app,
                "python",
                "-c",
                "import urllib.request; print(urllib.request.urlopen("
                "'http://127.0.0.1:8000/metrics', timeout=3).read().decode())",
            ).splitlines()
            for app in ("app1", "app2")
        ]
        return all(
            f"campus_ready {ready}" in rows
            and any(row.startswith("campus_rooms ") for row in rows) == bool(ready)
            for rows in samples
        )

    wait_for("ready metrics before database stop", lambda: metrics(1))
    compose("stop", "-t", "5", "db")
    try:
        request_id = wait_for("bounded 503 during PostgreSQL outage", lambda: health(503))
        wait_for("scrapable unready metrics on both replicas", lambda: metrics(0))
        require(
            all(health(503) for _ in range(8)),
            "The reverse proxy must continue returning HTTP 503 during a database outage",
        )
        logs = compose("logs", "--no-color", "app1", "app2")
        require(
            any(
                request_id in row and '"event":"database_unavailable"' in row
                for row in logs.splitlines()
            ),
            "The failed request ID is missing from database error logs",
        )
    finally:
        compose("start", "db")
    wait_for("HTTP recovery after PostgreSQL restart", lambda: health(200))
    wait_for("ready metrics after PostgreSQL restart", lambda: metrics(1))
    print(
        "PASS PostgreSQL outage yields 503, correlated logs, live metrics and recovery", flush=True
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy-only", action="store_true")
    args = parser.parse_args()
    run(["docker", "info"])
    if not args.policy_only:
        require(os.uname().sysname == "Linux", "Acceptance build/run must be on Linux VM")
    name = "campus-check-" + secrets.token_hex(4)
    with tempfile.TemporaryDirectory(prefix="campus-check-") as temporary:
        env = Path(temporary) / "check.env"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        env.write_text(
            "\n".join(
                [
                    "SECRET_KEY=" + secrets.token_hex(32),
                    "POSTGRES_PASSWORD=" + secrets.token_hex(24),
                    "APP_DATABASE_PASSWORD=" + secrets.token_hex(24),
                    f"CONTAINER_PORT={port}",
                    "CONTAINER_BIND=127.0.0.1",
                    "APP_REVISION=" + name,
                ]
            )
            + "\n"
        )
        env.chmod(0o600)

        def compose(*arguments, project=name, data=None, binary=False):
            return run(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    str(env),
                    "-p",
                    project,
                    "-f",
                    str(ROOT / "compose.yaml"),
                    *arguments,
                ],
                data=data,
                binary=binary,
            )

        def inspect(service):
            cid = compose("ps", "-aq", service).strip()
            require(cid, f"Missing {service}")
            return json.loads(run(["docker", "inspect", cid]))[0]

        def sql(statement, project=name):
            return compose(
                "exec",
                "-T",
                "db",
                "psql",
                "-X",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "campus_owner",
                "-d",
                "campus",
                "-Atc",
                statement,
                project=project,
            ).strip()

        def request():
            # The URL is fixed to HTTP loopback and a locally allocated numeric port.
            with urllib.request.urlopen(  # nosec B310
                f"http://127.0.0.1:{port}/health", timeout=5
            ) as reply:
                require(reply.status == 200, "HTTP health failed")
                return reply.headers.get("X-Instance-ID")

        restore_project = name + "-restore"
        config = json.loads(compose("config", "--format", "json"))
        policy(config)
        reject_probes(config)
        if args.policy_only:
            return
        try:
            compose("build", "app1")
            compose("up", "-d", "--wait", "--wait-timeout", "120")
            for service in config["services"]:
                state = inspect(service)
                require(
                    state["Config"]["User"].split(":")[0] not in ("", "0", "root"),
                    "Runtime root: " + service,
                )
                require(state["HostConfig"]["Memory"] > 0, "Runtime memory missing")
                if service != "migrate":
                    require(state["State"]["Health"]["Status"] == "healthy", service + " unhealthy")
                    uid = compose("exec", "-T", service, "id", "-u").strip()
                    require(uid != "0", "Process UID is root")
            require(sql("SELECT version_num FROM alembic_version") == "003", "Migration missing")
            require(
                sql("SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname='campus_app'")
                == "f",
                "Runtime DB role privileged",
            )
            print("PASS Linux build, non-root processes, health, migrations and limits", flush=True)
            require({request() for _ in range(12)} == {"app1", "app2"}, "No load balancing")
            sql(
                "INSERT INTO departments(name) VALUES ('lr4-persist'); "
                "INSERT INTO buildings(name,address) VALUES ('lr4-building','Campus'); "
                "INSERT INTO rooms(building_id,department_id,number,area,height,capacity) "
                "VALUES (1,1,'101',40.5,3.2,40); "
                "INSERT INTO users(username,password_hash) VALUES ('check','test-hash')"
            )

            def snapshot(project=name):
                return [
                    # Table names are fixed program constants.
                    sql(
                        f"SELECT row_to_json(t)::text FROM {table} t ORDER BY 1",  # nosec B608
                        project=project,
                    )
                    for table in ("buildings", "departments", "rooms", "users", "alembic_version")
                ]

            original_data = snapshot()
            built = json.loads(run(["docker", "image", "inspect", inspect("app1")["Image"]]))[0]
            metadata = json.dumps(built) + run(
                ["docker", "history", "--no-trunc", inspect("app1")["Image"]]
            )
            for line in env.read_text().splitlines():
                key, _, value = line.partition("=")
                if "PASSWORD" in key or "SECRET" in key:
                    require(value not in metadata, "Secret found in image metadata")
            old_image = inspect("app1")["Image"]
            old_volume = next(m["Name"] for m in inspect("db")["Mounts"] if m["Type"] == "volume")
            compose("down")
            compose("up", "-d", "--wait", "--wait-timeout", "120")
            require(
                sql("SELECT name FROM departments WHERE name='lr4-persist'") == "lr4-persist",
                "Data lost after recreation",
            )
            require(snapshot() == original_data, "Recreation changed complete dataset")
            print("PASS recreation preserves named-volume data", flush=True)
            # Environment change is attempted only after the preceding baseline passes.
            env.write_text(
                env.read_text().replace("APP_REVISION=" + name, "APP_REVISION=" + name + "-updated")
            )
            compose("build", "app1")
            compose("up", "-d", "--wait", "--wait-timeout", "120")
            require(inspect("app1")["Image"] != old_image, "Image update was not performed")
            require(
                sql("SELECT name FROM departments WHERE name='lr4-persist'") == "lr4-persist",
                "Data lost after image update",
            )
            require(snapshot() == original_data, "Image update changed complete dataset")
            print("PASS actual image update preserves data after successful baseline", flush=True)
            backup = compose(
                "exec",
                "-T",
                "db",
                "pg_dump",
                "-U",
                "campus_owner",
                "-d",
                "campus",
                "-Fc",
                "--no-owner",
                "--no-acl",
                binary=True,
            )
            require(len(backup) > 0, "Empty backup")
            compose("up", "-d", "--wait", "db", project=restore_project)
            compose(
                "exec",
                "-T",
                "db",
                "pg_restore",
                "-U",
                "campus_owner",
                "-d",
                "campus",
                "--no-owner",
                "--no-acl",
                "--exit-on-error",
                "--single-transaction",
                project=restore_project,
                data=backup,
                binary=True,
            )
            require(
                sql(
                    "SELECT name FROM departments WHERE name='lr4-persist'", project=restore_project
                )
                == "lr4-persist",
                "Restore lost data",
            )
            require(snapshot(restore_project) == original_data, "Restore changed complete dataset")
            restored = json.loads(
                run(
                    [
                        "docker",
                        "inspect",
                        compose("ps", "-q", "db", project=restore_project).strip(),
                    ]
                )
            )[0]
            require(
                any(
                    m.get("Name") != old_volume for m in restored["Mounts"] if m["Type"] == "volume"
                ),
                "Restore reused original volume",
            )
            print("PASS pg_dump/pg_restore into a different new volume", flush=True)
            for lost, survivor in (("app1", "app2"), ("app2", "app1")):
                compose("stop", "-t", "25", lost)
                stopped = inspect(lost)["State"]
                require(
                    stopped["ExitCode"] == 0 and not stopped.get("OOMKilled"),
                    "App failed graceful SIGTERM shutdown",
                )
                logs = compose("logs", "--no-color", lost)
                require(
                    "Handling signal: term" in logs and "Shutting down: Master" in logs,
                    "Gunicorn graceful-shutdown evidence missing",
                )
                # No client retries: even a single gateway error is a failed release.
                require({request() for _ in range(12)} == {survivor}, "Failover failed")
                print(f"PASS SIGTERM exit=0 and service survives loss of {lost}", flush=True)
                compose("start", lost)
                wait_for(
                    "restarted replica health",
                    lambda name=lost: inspect(name)["State"]["Health"]["Status"] == "healthy",
                )
                # Refresh Docker DNS immediately instead of waiting for the cached failure.
                compose("exec", "-T", "nginx", "nginx", "-s", "reload")
                time.sleep(1)
                require({request() for _ in range(12)} == {"app1", "app2"}, "Recovery failed")
                print(f"PASS recovered {lost} joins load balancing", flush=True)
            check_database_outage(compose, port)
            print("ALL CONTAINER CHECKS PASSED", flush=True)
        finally:
            # Only generated check projects are removed, never the working lab volumes.
            compose("down", "--volumes", "--remove-orphans", project=restore_project)
            compose("down", "--volumes", "--remove-orphans")
            tags = run(["docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}"])
            for tag in ("campus-lr4:" + name, "campus-lr4:" + name + "-updated"):
                if tag in tags.splitlines():
                    run(["docker", "image", "rm", tag])


if __name__ == "__main__":
    main()
