"""Private draft creation tests. No network, tenant, or user input."""
from io import BytesIO
import json
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import ProxyHandler

import pytest

from scripts import import_nexent as imp


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("No HTTP requests allowed")
    monkeypatch.setattr("urllib.request.OpenerDirector.open", forbidden)


class FakeNexent:
    def __init__(self, stop_at=""):
        self.calls, self.skills, self.draft = [], {}, {}
        self.stop_at = stop_at
        agent, _ = imp.template()
        self.tools = [dict(name=t["name"], tool_id=100 + i, source="mcp",
                           usage="ecoaudit", is_available=True) for i, t in enumerate(agent["tools"])]

    def __call__(self, path, payload=None):
        self.calls.append(path)
        if path == "/agent/check_name":
            return [dict(name_conflict=self.stop_at == "name", display_name_conflict=False)]
        if path == "/agent/check_skills":
            return {"skill_conflicts": [{}] if self.stop_at == "skills" else []}
        if path == "/tool/list":
            if "/mcp/add" not in self.calls:
                return self.tools[:1] if self.stop_at == "collision" else []
            return self.tools[:-1] if self.stop_at == "missing" else self.tools
        if path == "/mcp/test-connection":
            assert payload == {"server_url": "http://host.docker.internal:8900/sse"}
            return {"success": self.stop_at != "connection"}
        if path == "/mcp/add":
            assert payload["enabled"] and payload["ingroup_permission"] == "PRIVATE"
            assert payload["group_ids"] == "" and payload["name"] == "ecoaudit"
            if self.stop_at == "mcp":
                raise imp.Stop("http_409")
            return {"status": "success"}
        if path == "/tool/scan_tool":
            return {"status": "success"}
        if path == "/skills":
            assert payload["ingroup_permission"] == "PRIVATE" and payload["content"].startswith("#")
            self.skills[payload["name"]] = 200 + len(self.skills)
            return dict(payload, skill_id=self.skills[payload["name"]])
        if path == "/agent/update":
            assert "agent_id" not in payload and payload["version_no"] == 0
            assert payload["ingroup_permission"] == "PRIVATE" and "model_ids" not in payload
            assert payload["enabled_tool_ids"] == list(range(100, 122))
            assert payload["enabled_skill_ids"] == list(range(200, 204))
            self.draft = dict(payload, agent_id=42, tools=self.tools)
            return {"agent_id": 42}
        if path == "/agent/search_info":
            assert payload == {"agent_id": 42, "version_no": 0}
            if self.stop_at == "readback":
                self.draft["tools"] = []
            if self.stop_at == "published":
                self.draft["current_version_no"] = 1
            return self.draft
        if path == "/skills/instance/list?agent_id=42&version_no=0":
            return {"instances": [dict(skill_name=n, skill_id=i, enabled=self.stop_at != "disabled")
                                  for n, i in self.skills.items()]}
        pytest.fail(f"Unexpected operation: {path}")


def test_new_private_draft_only():
    api, report = FakeNexent(), {}
    imp.create_draft(api, report, *imp.template())
    assert report["status"] == "verified"
    assert (report["verified_tools"], report["verified_skills"]) == (22, 4)
    assert api.calls.count("/agent/update") == api.calls.count("/mcp/add") == 1
    assert api.calls.count("/skills") == 4


@pytest.mark.parametrize(("failure", "last"), [
    ("name", "/agent/check_name"), ("skills", "/agent/check_skills"),
    ("collision", "/tool/list"), ("connection", "/mcp/test-connection"),
    ("mcp", "/mcp/add"), ("missing", "/tool/list"), ("readback", "/agent/search_info"),
    ("disabled", "/skills/instance/list?agent_id=42&version_no=0"), ("published", "/agent/search_info"),
])
def test_stop_without_retry_or_overwrite(failure, last):
    api = FakeNexent(failure)
    with pytest.raises(imp.Stop):
        imp.create_draft(api, {}, *imp.template())
    assert api.calls[-1] == last
    assert api.calls.count("/mcp/add") <= 1
    if failure not in ("readback", "disabled", "published"):
        assert "/agent/update" not in api.calls


def test_no_proxy_redirect_or_unsafe_targets(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://example.invalid/")
    client = imp.LocalSession()
    assert not any(isinstance(h, ProxyHandler) and h.proxies for h in client.opener.handlers)
    with pytest.raises(imp.Stop, match="redirect_blocked"):
        imp.NoRedirect().redirect_request()
    for path in ("https://example.invalid", "/agent/import", "/agent/1/publish", "/mcp/list"):
        with pytest.raises(imp.Stop):
            client.request(path, {})
    with pytest.raises(imp.Stop, match="draft_only"):
        client.request("/agent/update", {"agent_id": 3, "version_no": 0, "ingroup_permission": "PRIVATE"})


def test_failed_session_no_login_retry_no_secret_output(monkeypatch, tmp_path, capsys):
    hidden = "private-placeholder"
    attempts = []
    def reject(req, timeout):
        attempts.append(req.full_url)
        raise HTTPError(req.full_url, 401, hidden, {}, BytesIO(hidden.encode()))
    client = imp.LocalSession()
    monkeypatch.setattr(client.opener, "open", reject)
    monkeypatch.setattr(imp, "LocalSession", lambda: client)
    monkeypatch.setattr(imp, "RESULT", tmp_path / "nexent-import.json")
    monkeypatch.setattr(imp.sys, "argv", ["import_nexent.py"])
    monkeypatch.setattr(imp.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(imp.sys.stderr, "isatty", lambda: True)
    inputs = iter([hidden + "@example.invalid", hidden])
    monkeypatch.setattr(imp.getpass, "getpass", lambda prompt: next(inputs))
    assert imp.main() == 1
    with pytest.raises(imp.Stop, match="duplicate_signin"):
        client.request("/user/signin", {})
    assert attempts == ["http://127.0.0.1:3000/api/user/signin"]
    output = imp.RESULT.read_text(encoding="utf-8")
    assert json.loads(output)["reason"] == "http_401"
    assert hidden not in output + "".join(capsys.readouterr())


def test_refuse_non_terminal(monkeypatch):
    monkeypatch.setattr(imp.sys, "stdin", SimpleNamespace(isatty=lambda: False))
    with pytest.raises(imp.Stop, match="interactive_terminal_required"):
        imp.LocalSession().signin()
