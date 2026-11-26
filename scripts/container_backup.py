"""Backup Compose PostgreSQL; restore only into an unused project and new volume."""

import argparse
import os
import subprocess  # nosec B404
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["backup", "restore"])
    parser.add_argument("--file")
    parser.add_argument("--project", default="campus-restored")
    args = parser.parse_args()
    base = ["docker", "compose", "--env-file", os.environ.get("CONTAINER_ENV", ".env.container")]

    def command(arguments, **kwargs):
        # Only fixed docker argv and CLI arguments; no shell or password in argv.
        return subprocess.run(  # nosec B603
            arguments, cwd=ROOT, check=True, timeout=180, **kwargs
        )

    if args.command == "backup":
        path = Path(args.file or datetime.now().strftime("backups/container-%Y%m%d-%H%M%S.dump"))
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as output:
                command(
                    base
                    + [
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
                    ],
                    stdout=output,
                )
        except Exception:
            path.unlink(missing_ok=True)
            raise
        print("Backup: " + str(path))
        return
    if not args.file or not Path(args.file).is_file():
        parser.error("Restore requires --file with an existing dump")
    # Refuse to overwrite any volume/container from an earlier recovery attempt.
    for kind in ("container", "volume"):
        result = command(
            [
                "docker",
                kind,
                "ls",
                *(["-a"] if kind == "container" else []),
                "-q",
                "--filter",
                "label=com.docker.compose.project=" + args.project,
            ],
            capture_output=True,
            text=True,
        )
        if result.stdout.strip():
            parser.error("Restore project already exists; choose a new PROJECT")
    target = base + ["-p", args.project]
    command(target + ["up", "-d", "--wait", "db"])
    with Path(args.file).open("rb") as source:
        command(
            target
            + [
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
                "--single-transaction",
                "--exit-on-error",
            ],
            stdin=source,
        )
    command(target + ["run", "--rm", "migrate"])
    print("Restored into new project " + args.project + "; DB is running, HTTP not published.")


if __name__ == "__main__":
    main()
