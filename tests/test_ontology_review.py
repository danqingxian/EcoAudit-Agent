"""Manual-only ontology review, exercising HTTP forms against a temporary queue."""
import pytest
from fastmcp import FastMCP
from starlette.testclient import TestClient

from ecoaudit.studio import ontology_review as ui
from mcp_servers import approval_page as page


@pytest.fixture()
def review(tmp_path, monkeypatch):
    monkeypatch.setenv("ECOAUDIT_APPROVAL_PIN", "515171")
    items = [
        dict(bundle="a"*64, version="b"*64, id=f"P{i}", project="小样", source=f"工序{i}",
             target="TA003", relation="treated_by", document="LAB", ids=["LAB_P001_TXT_L001"],
             excerpts=["喷漆 <script>bad()</script>"], priority=i*2, confidence=.72,
             channel="rule", status="pending") for i in (1, 2)
    ]
    calls = []

    def preview(out_dir):
        assert out_dir == tmp_path
        return items

    def decide(out_dir, bundle, version, proposal_id, *, actor, reason, decision, metrics):
        assert out_dir == tmp_path
        item = next(r for r in items if r["id"] == proposal_id)
        if item["status"] != "pending" or version != item["version"] or item["bundle"] != bundle:
            raise ValueError("stale")
        calls.append((proposal_id, decision, actor, reason, metrics))
        item.update(version="d"*64, actor=actor, reason=reason,
                    status="approved" if decision == "approve" else "rejected")
        return item

    monkeypatch.setattr(ui, "_preview", preview)
    monkeypatch.setattr(ui, "_decide", decide)
    for key in ("records", "list_proposals"):
        monkeypatch.setattr(page.A, key, lambda: [])
    mcp = FastMCP("ontology")
    page.register(mcp, tmp_path, lambda: pytest.fail("not a rule decision"))
    app = mcp.http_app(transport="sse") if hasattr(mcp, "http_app") else mcp.sse_app()
    with TestClient(app, base_url="http://127.0.0.1:8900") as client:
        form = dict(token=page.TOKEN, pin="515171", bundle="a"*64, version="b"*64,
                    proposal_id="P2", actor="甲", decision="approve", reason="已核对")
        yield client, form, calls


def test_preview_html_pin_not_exposed_no_default_approval(review):
    client, form, calls = review
    result = client.get("/approve")
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    body = result.text.split('id="ontology"', 1)[1].split("</section>", 1)[0]
    assert body.index("工序2") < body.index("工序1")
    assert "LAB_P001_TXT_L001" in body and "&lt;script&gt;" in body and "<script>" not in body
    assert " checked" not in body and form["pin"] not in body
    assert form["token"] in body and form["version"] in body
    assert 'action="/approve/ontology"' in body and not calls


def test_auth_stale_and_no_side_effect_on_incomplete_decisions(review):
    client, form, calls = review
    for override, status in [
        (dict(pin="000000"), 403), (dict(token="invalid"), 403),
        (dict(decision=""), 400), (dict(decision="return"), 400),
        (dict(actor="  "), 400), (dict(reason=""), 400),
        (dict(bundle="../"), 400), (dict(version="f"*64), 409),
    ]:
        res = client.post("/approve/ontology", data={**form, **override}, follow_redirects=False)
        assert res.status_code == status
    assert not calls


@pytest.mark.parametrize("decision,status,share,metrics", [
    ("approve", "已批准", "yes", dict(clicks=7, elapsed_ms=14237)),
    ("reject", "已驳回", "", None),
])
def test_explicit_click_single_version_optional_timing(review, decision, status, share, metrics):
    client, form, calls = review
    data = dict(form, decision=decision, share=share, clicks="7", elapsed_ms="14237")
    result = client.post("/approve/ontology", data=data, follow_redirects=False)
    assert result.status_code == 303 and result.headers["location"] == "/approve#ontology"
    assert calls == [("P2", decision, "甲", "已核对", metrics)]
    body = client.get("/approve").text
    assert status in body and "已核对" in body and "d"*64 in body
    assert body.count('action="/approve/ontology"') == 1
    assert client.post("/approve/ontology", data=data).status_code == 409
    assert len(calls) == 1


def test_missing_graph_cannot_disable_rule_page(review, monkeypatch):
    def broken(out_dir):
        raise OSError("private path")

    monkeypatch.setattr(ui, "_preview", broken)
    client, _, calls = review
    response = client.get("/approve")
    assert response.status_code == 200 and "待审批提案" in response.text
    assert "本体队列读取失败" in response.text and "private path" not in response.text and not calls


def test_temporary_original_and_versioned_snapshot_review_end_to_end(tmp_path, monkeypatch):
    import networkx as nx
    from ecoaudit.ontology.governance import queue_preview, stage_candidates, review_metrics
    from ecoaudit.ontology.snapshots import SnapshotStore
    from ecoaudit.parser.loader import index_any

    monkeypatch.setenv("ECOAUDIT_APPROVAL_PIN", "555777")
    monkeypatch.setenv("ECOAUDIT_REPORTS", str(tmp_path))
    out = tmp_path / "out"
    out.mkdir()
    source = tmp_path / "review.txt"
    source.write_text("喷漆工序亦称喷涂工序。", encoding="utf8")
    index, _ = index_any(source, "LAB")
    index.to_json(out / "LAB_assets.json")
    graph = nx.MultiDiGraph(project="本体审核测试")
    graph.add_node("doc:LAB", layer="L1", kind="Document", sha256=index.source_sha256)
    stage_candidates(graph, {"LAB": index}, [dict(
        source="喷漆", target="喷涂", document="LAB", relation="SYNONYM",
        confidence=.7, ids=[index.assets[0].asset_id], channel="rule")])
    store = SnapshotStore(out / "ontology" / ("e"*64))
    first = store.save(graph)
    proposal, = queue_preview(out)
    mcp = FastMCP("review")
    page.register(mcp, out, lambda: pytest.fail("unexpected rule mutation"))
    app = mcp.http_app(transport="sse") if hasattr(mcp, "http_app") else mcp.sse_app()
    with TestClient(app, base_url="http://127.0.0.1:8900") as client:
        assert proposal["id"] in client.get("/approve").text
        data = dict(bundle=proposal["bundle"], version=first, proposal_id=proposal["id"],
                    actor="模拟复核员", reason="模拟同义词", decision="approve", token=page.TOKEN,
                    pin="555777", clicks="5", elapsed_ms="12000", share="yes")
        response = client.post("/approve/ontology", data=data)
        assert response.status_code == 200 and "模拟同义词" in response.text
        assert "12000 毫秒" in response.text and "已批准" in response.text
        assert client.post("/approve/ontology", data=data).status_code == 409
    assert store.head() != first
    assert review_metrics(store.load(first))["measured"] == 0
    assert review_metrics(store.load())["clicks"] == 5
    assert sum(d["relation"] == "SYNONYM" for _, _, d in store.load().edges(data=True)) == 1
