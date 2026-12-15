"""Real Studio/approval HTTP routes with an isolated graph and invented readings."""
import json
from pathlib import Path

import pytest
from fastmcp import FastMCP
from starlette.testclient import TestClient

from ecoaudit.evolve import experience as library
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.parser.loader import fingerprint
from ecoaudit.parser.relation_reader import discover, observations
from ecoaudit.studio.intake import application, Task
from mcp_servers import approval_page


class HeaderProposal:
    def chat_json(self, *_):
        return {"choices": [dict(id=1, readings=[1, 2], summary=3, op="mean")]}


def index(code, sha, prefix, value):
    idx = AssetIndex(code, code + ".pdf", 1, source_sha256=sha)
    rows = [
        ["指标", "单位", prefix + "123456789101甲", prefix + "123456789101复测乙", "平均值"],
        ["实测浓度", "mg/m³", value, "7.7", "6.0"],
    ]
    for i, row in enumerate(rows, 1):
        for j, text in enumerate(row, 1):
            idx.add(Asset(f"{code}-r{i}c{j}", 1, "GRID", text, [50*j,20*i,50*j+50,20*i+20],
                          "T", "检测", i, j))
    return idx


def stage_source(root, code="A"):
    pdf = root / (code + ".pdf")
    pdf.write_bytes(code.encode())
    idx = index(code, fingerprint(pdf), "AB", "4.3")
    path = root / (code + ".json")
    idx.to_json(path)
    doc = dict(code=code, suffix=".pdf", index_sha256=fingerprint(path), sha256=idx.source_sha256,
               company="来源甲")
    receipt = discover(idx, doc, HeaderProposal())
    examples = [r["key"] for r in receipt["layout_examples"]]
    snapshot = root / "r1.json"
    snapshot.write_text(json.dumps(dict(revision=1, documents=[doc])), "utf8")
    return snapshot, examples


@pytest.fixture()
def approver(tmp_path, monkeypatch):
    monkeypatch.setenv("ECOAUDIT_APPROVAL_PIN", "543210")
    for k in ["records", "list_proposals"]:
        monkeypatch.setattr(approval_page.A, k, lambda: [])
    mcp = FastMCP("local-approval")
    approval_page.register(mcp, tmp_path, lambda: pytest.fail("a layout cannot run a rule"))
    app = mcp.http_app(transport="sse") if hasattr(mcp, "http_app") else mcp.sse_app()
    with TestClient(app, base_url="http://127.0.0.1:8900") as c:
        yield c


def test_submit_and_approve_cross_company_then_rollback(tmp_path, approver):
    with TestClient(application(tmp_path), base_url="http://127.0.0.1:8916") as c:
        c.get("/intake")
        path = Task(tmp_path/"private-intake", c.cookies["eco_intake"]).root
        _, examples = stage_source(path)
        data = dict(revision=1, code="A", examples=examples, consent=True)
        headers = {"X-Intake": "1"}
        assert c.post("/api/intake/layout", json=data).status_code == 403
        assert c.post("/api/intake/layout", headers=headers, json=dict(data, consent=False)).status_code == 400
        proposed = c.post("/api/intake/layout", headers=headers, json=data)
        assert proposed.status_code == 201
        assert c.post("/api/intake/layout", headers=headers, json=data).status_code == 400
        assert library.status(tmp_path)["pending"] == 1 and library.active(tmp_path) is None
        panel = approver.get("/approve").text
        assert proposed.json()["proposal"] in panel and "543210" not in panel
        form = dict(proposal=proposed.json()["proposal"], version=proposed.json()["version"],
                    action="approve", actor="本地测试", reason="核对列关系", token=approval_page.TOKEN, pin="543210")
        post = lambda fields: approver.post("/approve/layout", data=fields, follow_redirects=False)
        assert post(dict(form, pin="")).status_code == 403
        assert post(dict(form, token="wrong")).status_code == 403
        assert post(dict(form, reason="")).status_code == 400
        assert post(form).status_code == 303
        assert post(form).status_code == 400
        current = library.status(tmp_path)
        assert current["active"] and current["pending"] == 0
        assert current["version"][:12] in c.get("/intake").text
        profile = library.active(tmp_path)
        assert profile["profiles"][0]["status"] == "approved"
        assert "来源甲" not in json.dumps(profile, ensure_ascii=False) and "AB12345" not in json.dumps(profile)
        target = index("B", "b"*64, "CD", "9.8")
        doc = dict(company="接收乙", sha256=target.source_sha256)
        assert not discover(target, doc)["decisions"]
        assert not discover(target, dict(doc, company="来源甲"), experience=profile)["decisions"]
        enriched = discover(target, doc, experience=profile)
        assert list(enriched["decisions"].values()) == ["knowledge"]
        assert doc["experience_release"] == current["version"]
        assert [x["value"] for x in observations(doc, target)] == [9.8, 7.7, 6.0]
        assert post(dict(form, action="rollback", version=current["version"])).status_code == 303
        assert library.active(tmp_path) is None
        assert not discover(target, doc, experience=library.active(tmp_path))["decisions"]
        assert "experience_release" not in doc
        assert [h["action"] for h in library.status(tmp_path)["history"]] == ["propose", "approve", "rollback"]


@pytest.mark.parametrize("filename", ["A.pdf","A.json","r1.json"])
def test_reopen_source_before_release(tmp_path, filename):
    receipt, keys = stage_source(tmp_path)
    proposal = library.propose(tmp_path, receipt, "A", keys)
    p = tmp_path / filename
    p.write_bytes(p.read_bytes() + b" ")
    with pytest.raises(ValueError):
        library.decide(tmp_path, proposal["version"], proposal["proposal"], "approve", "test", "changed")
    assert library.active(tmp_path) is None
    library.decide(tmp_path, proposal["version"], proposal["proposal"], "reject", "test", "changed")
    assert library.status(tmp_path)["pending"] == 0


def test_rollback_preserves_unrelated_newer_pending_layout(tmp_path):
    path, keys = stage_source(tmp_path)
    q = library.propose(tmp_path, path, "A", keys)
    head = library.decide(tmp_path, q["version"], q["proposal"], "approve", "test", "check")
    folder = tmp_path / "other"
    folder.mkdir()
    path2, more = stage_source(folder, "OTHER")
    q2 = library.propose(tmp_path, path2, "OTHER", more)
    with pytest.raises(ValueError):
        library.store(tmp_path).rollback(q["version"], actor="test", reason="stale", expected_head=head)
    library.decide(tmp_path, q2["version"], "", "rollback", "test", "error")
    assert library.status(tmp_path)["pending"] == 2 and library.active(tmp_path) is None
