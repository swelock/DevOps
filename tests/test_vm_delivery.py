"""Contracts for the ARM64 lab VM and the public repository's runner."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_only_delivery_uses_the_vm():
    workflow = yaml.safe_load((ROOT / ".github/workflows/cd.yml").read_text())
    jobs = workflow["jobs"]
    assert {name for name, job in jobs.items() if "self-hosted" in job["runs-on"]} == {"deploy"}
    assert "ARM64" in jobs["deploy"]["runs-on"]
    assert jobs["deploy"]["needs"] == "sign"
    assert set(jobs["sign"]["needs"]) == {"arm", "staging"}
    assert jobs["sign"]["environment"] == "campus-vm"
    assert jobs["arm"]["needs"] == jobs["staging"]["needs"] == "gate"
    steps = str(jobs["deploy"]["steps"])
    assert "actions/checkout" not in steps and "secrets." not in steps
    assert "StrictHostKeyChecking=yes" in steps and "HEALTH_OK" in steps


@pytest.mark.parametrize(
    "event,ref,workflow,accepted",
    [
        ("push", "main", "cd", True),
        ("push", "develop", "cd", True),
        ("pull_request", "main", "cd", False),
        ("push", "main", "ci", False),
        ("push", "feature/1-other", "cd", False),
    ],
)
def test_runner_hook(event, ref, workflow, accepted):
    branch = f"refs/heads/{ref}"
    result = subprocess.run(
        ["bash", str(ROOT / "deploy/runner/guard.sh")],
        env={
            "PATH": os.environ["PATH"],
            "GITHUB_REPOSITORY": "swelock/DevOps",
            "GITHUB_EVENT_NAME": event,
            "GITHUB_REF": branch,
            "GITHUB_SHA": "0" * 40,
            "GITHUB_WORKFLOW_REF": f"swelock/DevOps/.github/workflows/{workflow}.yml@{branch}",
        },
        check=False,
    )
    assert (result.returncode == 0) is accepted


def test_postgres_image_rejects_sqlite_without_its_runtime(monkeypatch, tmp_path):
    from campus import backup, database

    for module in (database, backup):
        monkeypatch.setattr(module, "sqlite3", None)
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        database.connect({"DATABASE_ENGINE": "sqlite"})
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        backup._sqlite_source(tmp_path / "test.db")
