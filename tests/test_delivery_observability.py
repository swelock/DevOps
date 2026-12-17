"""Exercise release HTTP acceptance and the monitoring contract."""

import json
import sqlite3
from threading import Thread

import pytest
from werkzeug.serving import make_server

from release.release import ReleaseHost, atomic_json, identity, smoke


def test_version_and_summary_are_tied_to_the_running_app(app, client):
    app.config["APP_REVISION"] = "revision-under-test"
    anonymous = app.test_client()
    assert anonymous.get("/version").json == {
        "revision": "revision-under-test",
        "features": ["room_summary", "room_area"],
    }
    assert anonymous.get("/api/rooms/summary").status_code == 401
    assert client.get("/api/rooms/summary").json == {"rooms": 0, "capacity": 0, "area_m2": 0}


def test_smoke_checks_the_real_http_scenario(app, monkeypatch):
    app.config["APP_REVISION"] = "a" * 40
    credentials = {"username": "smoke-test", "password": "valid-acceptance-password"}
    runner = app.test_cli_runner()
    result = runner.invoke(args=["sync-smoke-user"], input=json.dumps(credentials))
    assert result.exit_code == 0
    assert credentials["password"] not in result.output
    server = make_server("127.0.0.1", 0, app)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        smoke(server.server_port, {"tag": app.config["APP_REVISION"]}, credentials)
        with pytest.raises(RuntimeError, match="Wrong revision"):
            smoke(server.server_port, {"tag": "b" * 40}, credentials)
        monkeypatch.setitem(
            app.view_functions, "room_summary", lambda: {"rooms": 99, "capacity": 0}
        )
        with pytest.raises(RuntimeError, match="Room summary count is incorrect"):
            smoke(server.server_port, {"tag": app.config["APP_REVISION"]}, credentials)
    finally:
        server.shutdown()
        thread.join(timeout=10)
        server.server_close()
    with sqlite3.connect(app.config["DATABASE_PATH"]) as db:
        for table in ("rooms", "buildings", "departments"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_failure_restores_certified_release(tmp_path, monkeypatch, capsys):
    (tmp_path / "settings.json").write_text(
        json.dumps({"registry": "registry.example:5000", "project": "test-stage", "port": 18080})
    )
    (tmp_path / "smoke.json").write_text(json.dumps({"username": "tester", "password": "test"}))
    host = ReleaseHost(tmp_path)
    stable = identity("a" * 40, "sha256:" + "1" * 64)
    broken = identity("b" * 40, "sha256:" + "2" * 64)
    applied = []

    def apply(release):
        applied.append(release["tag"])
        if release == broken:
            raise RuntimeError("Smoke test failed")

    monkeypatch.setattr(host, "preflight", lambda _release: None)
    monkeypatch.setattr(host, "apply", apply)
    host.deploy(stable)
    with pytest.raises(RuntimeError, match="Smoke test failed"):
        host.deploy(broken)
    assert applied == [stable["tag"], broken["tag"], stable["tag"]]
    assert host.state() == {"current": stable}
    assert "ROLLBACK_OK" in capsys.readouterr().err


def test_database_incident_correlates_metrics_and_log_and_recovers(app, caplog):
    client = app.test_client()
    assert "campus_ready 1" in client.get("/metrics").text

    marker = "exercise-do-not-record-this-query"
    with sqlite3.connect(app.config["DATABASE_PATH"]) as db:
        db.execute("ALTER TABLE rooms RENAME TO rooms_exercise")
    assert "campus_ready 0" in client.get("/metrics").text
    response = client.get("/health", query_string={"token": marker})
    assert response.status_code == 503
    required = {"time", "level", "event", "operation", "result", "request_id", "instance"}
    events = [json.loads(rec.message) for rec in caplog.records if rec.name == "campus"]
    failure = next(event for event in events if event["event"] == "database_unavailable")
    assert set(failure) == required
    assert failure["request_id"] == response.headers["X-Request-ID"]
    assert failure["operation"] == "/health"
    assert marker not in caplog.text
    outage = client.get("/metrics").text
    assert 'route="/health",status="5xx"' in outage
    assert "# TYPE campus_http_request_duration_seconds histogram" in outage
    with sqlite3.connect(app.config["DATABASE_PATH"]) as db:
        db.execute("ALTER TABLE rooms_exercise RENAME TO rooms")
    assert client.get("/health").status_code == 200
    assert "campus_ready 1" in client.get("/metrics").text


def test_reconcile_applies_changed_configuration_until_success(tmp_path, monkeypatch):
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps({"registry": "registry.example:5000", "project": "demo", "port": 28080})
    )
    (tmp_path / "smoke.json").write_text(json.dumps({"username": "tester", "password": "test"}))
    for path in ("runtime.env", "compose.yaml", "release/compose.yaml", "container/nginx.conf"):
        config = tmp_path / path
        config.parent.mkdir(exist_ok=True)
        config.touch()
    host = ReleaseHost(tmp_path)
    stable = identity("a" * 40, "sha256:" + "1" * 64)
    initial = host.configuration()
    atomic_json(host.config_file, initial)
    monkeypatch.setattr(host, "compose", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(host, "verify", lambda _release: None)
    assert host.reconcile(stable) is False

    settings.write_text(settings.read_text().replace("28080", "28081"))
    assert host.configuration() != initial

    def failed_apply(_release):
        raise RuntimeError("New configuration failed smoke")

    monkeypatch.setattr(host, "apply", failed_apply)
    with pytest.raises(RuntimeError, match="failed smoke"):
        host.reconcile(stable)
    assert host.configuration_matches(initial)

    monkeypatch.setattr(
        host, "apply", lambda _: atomic_json(host.config_file, host.configuration())
    )
    assert host.reconcile(stable) is True
    assert host.reconcile(stable) is False
