"""Deploy a published Campus image and certify its running release on Linux."""

import argparse
import hashlib
import http.cookiejar
import json
import math
import os
import re
import subprocess  # nosec B404
import sys
import urllib.request
from pathlib import Path
from urllib.error import URLError
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
SHA = re.compile(r"[a-f0-9]{40}")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def identity(tag, digest):
    require(SHA.fullmatch(tag) and DIGEST.fullmatch(digest), "Expected commit SHA and image digest")
    return {"tag": tag, "digest": digest}


def atomic_json(path, value):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(value) + "\n", encoding="utf-8")
    pending.replace(path)


def smoke(port, release, credentials, *, mutate=True):
    """Exercise the real HTTP login and inventory read through Nginx."""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
    )

    def request(path, payload=None, csrf=None):
        headers = {"Accept": "application/json"}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            headers.update({"Content-Type": "application/json", "X-CSRF-Token": csrf})
        target = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data, headers)
        with opener.open(target, timeout=5) as response:
            return response.status, json.loads(response.read()) if response.status != 204 else None

    require(request("/health") == (200, {"status": "ok", "database": "ok"}), "Health failed")
    _, version = request("/version")
    require(version["revision"] == release["tag"], "Wrong revision reported by application")
    _, session = request("/api/auth/session")
    require(session["user"] is None, "Anonymous session expected")
    _, login = request("/api/auth/login", credentials, session["csrf_token"])
    require(login["user"]["username"] == credentials["username"], "Unexpected account")
    csrf = login["csrf_token"]
    marker = "CD-" + uuid4().hex[:16]
    if not mutate:
        try:
            require(isinstance(request("/api/rooms")[1], list), "Room inventory is unavailable")
        finally:
            require(request("/api/auth/logout", {}, csrf)[0] == 204, "Logout failed")
        return
    created = []

    def create(resource, payload):
        _, entity = request("/api/" + resource, payload, csrf)
        created.append(f"/api/{resource}/{int(entity['id'])}")
        return entity["id"]

    try:
        building = create("buildings", {"name": marker, "address": "CI staging"})
        department = create("departments", {"name": marker})
        room_id = create(
            "rooms",
            {
                "building_id": building,
                "department_id": department,
                "number": marker,
                "area": 10,
                "height": 3,
                "capacity": 4,
            },
        )
        _, room = request(f"/api/rooms/{room_id}")
        require(room["volume"] == 30 and room["capacity"] == 4, "Room scenario failed")
        if "room_summary" in version.get("features", []):
            _, rooms = request("/api/rooms")
            _, summary = request("/api/rooms/summary")
            require(summary["rooms"] == len(rooms), "Room summary count is incorrect")
            require(summary["capacity"] == sum(r["capacity"] for r in rooms), "Wrong capacity")
            if "room_area" in version["features"]:
                require(
                    math.isclose(summary["area_m2"], math.fsum(r["area"] for r in rooms)),
                    "Wrong room area",
                )
    finally:
        try:
            for path in reversed(created):
                target = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    method="DELETE",
                    headers={"X-CSRF-Token": csrf},
                )
                with opener.open(target, timeout=5) as response:
                    require(response.status == 204, "Unable to clean staging fixtures")
        finally:
            require(request("/api/auth/logout", {}, csrf)[0] == 204, "Logout failed")


class ReleaseHost:
    def __init__(self, root):
        self.root = root
        self.settings = json.loads((root / "settings.json").read_text(encoding="utf-8"))
        self.credentials = json.loads((root / "smoke.json").read_text(encoding="utf-8"))
        self.state_file = root / "state.json"
        self.config_file = root / "applied-config.json"
        registry = self.settings["registry"]
        require(re.fullmatch(r"[a-z0-9.-]+:[0-9]{1,5}", registry), "Invalid registry")
        require(re.fullmatch(r"[a-z0-9][a-z0-9-]+", self.settings["project"]), "Invalid project")
        require(
            type(self.settings["port"]) is int and 1 <= self.settings["port"] <= 65535,
            "Invalid port",
        )
        require(
            set(self.credentials) == {"username", "password"}
            and all(isinstance(value, str) and value for value in self.credentials.values()),
            "Invalid health-check credentials",
        )
        self.repository = f"{registry}/campus"
        self.monitoring = self.settings.get("monitoring", False)

    def run(self, *args, operation, env=None, stdin=None):
        environment = os.environ.copy() if env is None else env.copy()
        environment["DOCKER_CONFIG"] = str(self.root / "docker-credentials")
        result = subprocess.run(  # nosec B603
            args,
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
            env=environment,
            input=stdin,
        )
        require(result.returncode == 0, f"{operation} failed (exit {result.returncode})")
        return result.stdout.strip()

    def compose(self, release, *args, operation, stdin=None):
        image = f"{self.repository}:{release['tag']}@{release['digest']}"
        environment = {
            key: os.environ[key]
            for key in ("PATH", "HOME", "DOCKER_CONFIG", "LANG")
            if key in os.environ
        }
        environment.update(
            RELEASE_IMAGE=image,
            CONTAINER_BIND="127.0.0.1",
            CONTAINER_PORT=str(self.settings["port"]),
        )
        overrides = ("-f", "monitoring/compose.yaml") if self.monitoring else ()
        return self.run(
            "docker",
            "compose",
            "--project-name",
            self.settings["project"],
            "--env-file",
            "runtime.env",
            "-f",
            "compose.yaml",
            "-f",
            "release/compose.yaml",
            *overrides,
            *args,
            operation=operation,
            env=environment,
            stdin=stdin,
        )

    def verify_image(self, release):
        # Resolve the tag independently. Docker uses the digest as identity when both are given.
        tag = f"{self.repository}:{release['tag']}"
        self.run("docker", "pull", tag, operation="Pull release tag")
        info = json.loads(self.run("docker", "image", "inspect", tag, operation="Inspect image"))[0]
        require(
            f"{self.repository}@{release['digest']}" in info["RepoDigests"],
            "Expected digest is not associated with the registry tag",
        )
        label = info["Config"]["Labels"].get("org.opencontainers.image.revision")
        require(label == release["tag"], "Image OCI revision does not match the tag")

    def preflight(self, release):
        self.compose(release, "config", "--quiet", operation="Validate environment")
        self.verify_image(release)
        extras = ("prometheus", "grafana", "node-exporter") if self.monitoring else ()
        self.compose(
            release, "pull", "db", "nginx", "app1", *extras, operation="Pull pinned images"
        )

    def configuration(self):
        paths = [
            "settings.json",
            "runtime.env",
            "smoke.json",
            "compose.yaml",
            "release/compose.yaml",
            "container/nginx.conf",
        ]
        if self.monitoring:
            paths.extend(
                path.relative_to(self.root).as_posix()
                for path in (self.root / "monitoring").rglob("*")
                if path.suffix in {".yaml", ".yml", ".json"} and path.is_file()
            )
        files = {
            path: hashlib.sha256((self.root / path).read_bytes()).hexdigest()
            for path in sorted(paths)
        }
        return {"sha256": hashlib.sha256(json.dumps(files).encode()).hexdigest()}

    def configuration_matches(self, desired):
        return (
            self.config_file.exists()
            and json.loads(self.config_file.read_text(encoding="utf-8")) == desired
        )

    def reconcile(self, release):
        self.compose(release, "config", "--quiet", operation="Validate environment")
        if self.configuration_matches(self.configuration()):
            try:
                self.verify(release)
            except (RuntimeError, URLError, TimeoutError):
                # The files can match while a managed container is stopped.
                pass
            else:
                return False
        extras = ("prometheus", "grafana", "node-exporter") if self.monitoring else ()
        self.compose(
            release,
            "pull",
            "--policy",
            "missing",
            "db",
            "nginx",
            *extras,
            operation="Pull missing infrastructure images",
        )
        self.apply(release)
        return True

    def verify_containers(self, release):
        for name in ("app1", "app2"):
            cid = self.compose(release, "ps", "-q", name, operation=f"Locate {name}")
            require(re.fullmatch(r"[a-f0-9]{12,64}", cid), f"Invalid container ID for {name}")
            state = json.loads(self.run("docker", "inspect", cid, operation=f"Inspect {name}"))[0]
            require(state["State"]["Health"]["Status"] == "healthy", f"{name} is unhealthy")
            require(
                state["Config"]["Labels"]["org.opencontainers.image.revision"] == release["tag"],
                f"Wrong image on {name}",
            )

    def verify(self, release):
        self.verify_containers(release)
        smoke(self.settings["port"], release, self.credentials, mutate=False)

    def apply(self, release):
        desired = self.configuration()
        # Compose compares mount paths, not the contents of provisioned files.
        refresh = (
            ("--force-recreate",)
            if self.state_file.exists() and not self.configuration_matches(desired)
            else ()
        )
        start = (
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never",
            "--wait",
        )
        extras = ("prometheus", "grafana", "node-exporter") if self.monitoring else ()
        self.compose(
            release,
            *start,
            "--wait-timeout",
            "130",
            *refresh,
            "db",
            "migrate",
            "app1",
            "app2",
            *extras,
            operation="Start release replicas and wait for healthchecks",
        )
        # A proxy can remain unhealthy from the rejected revision during rollback.
        # Recreate it only after the selected replicas have passed their checks.
        self.compose(
            release,
            *start,
            "--wait-timeout",
            "35",
            "--no-deps",
            "--force-recreate",
            "nginx",
            operation="Start proxy and wait for healthcheck",
        )
        self.verify_containers(release)
        self.compose(
            release,
            "exec",
            "-T",
            "app1",
            "flask",
            "--app",
            "campus:create_app",
            "sync-smoke-user",
            operation="Provision staging smoke account",
            stdin=json.dumps(self.credentials),
        )
        smoke(self.settings["port"], release, self.credentials)
        atomic_json(self.config_file, desired)

    def state(self):
        if not self.state_file.exists():
            return {}
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        for release in state.values():
            identity(release["tag"], release["digest"])
        return state

    def deploy(self, release, *, repull=True):
        state = self.state()
        known = state.get("current")
        if repull:
            self.preflight(release)
        else:
            self.compose(release, "config", "--quiet", operation="Validate environment")
        next_state = state
        if known != release:
            next_state = {"current": release}
            if known:
                next_state["previous"] = known
        try:
            self.apply(release)
            atomic_json(self.state_file, next_state)
        except Exception:
            if known and known != release:
                try:
                    self.apply(known)
                except Exception as rollback_error:
                    detail = (
                        str(rollback_error)
                        if type(rollback_error) is RuntimeError
                        else type(rollback_error).__name__
                    )
                    print(f"ROLLBACK_FAILED {detail}", file=sys.stderr)
                else:
                    print(f"ROLLBACK_OK {known['tag']}", file=sys.stderr)
            elif known is None:
                try:
                    self.compose(
                        release,
                        "stop",
                        "nginx",
                        "app1",
                        "app2",
                        operation="Stop first uncertified release",
                    )
                except Exception:
                    print("STOP_FAILED", file=sys.stderr)
            raise
        print(f"RELEASE_OK {release['tag']} {release['digest']}")

    def rollback(self):
        state = self.state()
        require("previous" in state, "No previously certified release")
        self.deploy(state["previous"], repull=False)


def main():
    import fcntl

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("deploy", "rollback", "verify", "start", "reconcile"), nargs="?"
    )
    parser.add_argument("tag", nargs="?")
    parser.add_argument("digest", nargs="?")
    parser.add_argument("--remote", action="store_true")
    args = parser.parse_args()
    action, tag, digest = args.action, args.tag, args.digest
    if args.remote:
        command = sys.stdin.readline(160).split()
        require(len(command) == 3 and command[0] == "deploy", "Remote deploy command required")
        action, tag, digest = command
    require(action is not None, "Missing release action")
    os.umask(0o077)
    host = ReleaseHost(ROOT)
    with (ROOT / "release.lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another deployment is running") from exc
        if action == "deploy":
            host.deploy(identity(tag or "", digest or ""))
        elif action == "rollback":
            host.rollback()
        else:
            current = host.state().get("current")
            require(current, "No certified release")
            if action == "reconcile":
                if host.reconcile(current):
                    print("CONFIG_APPLIED")
            elif action == "start":
                host.apply(current)
            else:
                host.verify(current)
            print(f"HEALTH_OK {current['tag']}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Never include arbitrary exception text from HTTP, JSON, or configuration parsing.
        detail = str(error) if type(error) is RuntimeError else type(error).__name__
        print(f"RELEASE_FAILED {detail}", file=sys.stderr)
        sys.exit(1)
