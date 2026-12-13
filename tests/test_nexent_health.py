"""Nexent health checks must distinguish HTTP readiness from empty WSL mounts."""
import json
import sys

import pytest

from scripts import import_nexent, nexent_health as health


def test_import_stops_before_signin_on_empty_mount(tmp_path, monkeypatch, capsys):
    def forbid_login(self):
        pytest.fail("Do not request credentials for a broken deployment")

    monkeypatch.setattr(sys, "argv", ["import_nexent.py"])
    monkeypatch.setattr(import_nexent, "RESULT", tmp_path / "nexent-import.json")
    monkeypatch.setattr(import_nexent.LocalSession, "signin", forbid_login)
    monkeypatch.setattr(health, "get_status", lambda: {"nexent-postgresql": "running"})
    monkeypatch.setattr(health, "check_file_mounts", lambda status: {"nexent-postgresql": "missing_or_empty"})
    assert import_nexent.main() == 1
    report = json.loads(import_nexent.RESULT.read_text(encoding="utf-8"))
    assert report["reason"] == "mount_missing_or_empty"
    assert report["step"] == "mount_check"
    assert "原数据库目录" in report["message"] and report["message"] in capsys.readouterr().out


@pytest.mark.parametrize("broken", health.FILE_MOUNTS)
def test_empty_mount_overrides_http_success_and_blocks_autostart(tmp_path, monkeypatch, capsys, broken):
    state = {"nexent-postgresql": "exited", "nexent-config": "exited", "nexent-web": "running"}
    state[broken] = "running"

    def docker(*args):
        if args[0] == "inspect":
            assert args[-2] != "{{.State.Status}}", "Must skip the startup sequence"
            return health.FILE_MOUNTS[args[-1]]
        assert args[:2] == ("exec", broken)
        assert args[-1] == health.FILE_MOUNTS[broken]
        return "missing_or_empty"

    monkeypatch.setattr(health, "ROOT", tmp_path)
    monkeypatch.setattr(health, "get_status", lambda: state)
    monkeypatch.setattr(health, "probe", lambda target: 200)
    monkeypatch.setattr(health, "docker", docker)
    monkeypatch.setattr(sys, "argv", ["nexent_health.py", "--start-stopped"])
    assert health.main() == 1
    report = json.loads((tmp_path / "out" / "nexent-health.json").read_text(encoding="utf-8"))
    assert report["actions"] == {}
    assert report["config"] == report["api"] == 200
    assert report["file_mounts"][broken] == "missing_or_empty"
    assert health.FILE_MOUNTS[broken] in capsys.readouterr().out


def test_only_check_exact_file_mounts(monkeypatch):
    def docker(*args):
        assert args[0] == "inspect"
        return "/opt\n/opt/sync_user_supabase2pg.py.bak\n/var/lib/postgresql/data"

    monkeypatch.setattr(health, "docker", docker)
    assert health.check_file_mounts(dict.fromkeys(health.FILE_MOUNTS, "running")) == {}


def test_recheck_newly_started_service(tmp_path, monkeypatch):
    status = {"nexent-config": "exited", "nexent-web": "running"}

    def docker(*args):
        if args[0] == "inspect":
            return "exited" if args[-2] == "{{.State.Status}}" else health.FILE_MOUNTS["nexent-config"]
        if args[0] == "start":
            status["nexent-config"] = "running"
            return "nexent-config"
        assert args[:2] == ("exec", "nexent-config")
        return "ok"

    monkeypatch.setattr(health, "ROOT", tmp_path)
    monkeypatch.setattr(health, "get_status", lambda: status.copy())
    monkeypatch.setattr(health, "probe", lambda target: 200)
    monkeypatch.setattr(health, "docker", docker)
    monkeypatch.setattr(sys, "argv", ["nexent_health.py", "--start-stopped"])
    assert health.main() == 0
    report = json.loads((tmp_path / "out" / "nexent-health.json").read_text(encoding="utf-8"))
    assert report["actions"] == {"nexent-config": "started"}
    assert report["file_mounts"] == {"nexent-config": "ok"}
