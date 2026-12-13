"""Live and portable views of the same phase-aware graph."""
import hashlib

import pytest
from fastmcp import FastMCP
from starlette.testclient import TestClient

from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.studio import web
from ecoaudit.studio.lifecycle import render_timeline


@pytest.fixture
def client(tmp_path):
    reports, out = tmp_path / "reports", tmp_path / "out"
    reports.mkdir()
    out.mkdir()
    for code, title in (("E", "环境影响报告表"), ("A", "竣工环境保护验收监测报告表")):
        name = f"{code}.txt"
        heading = "项目名称：年产十万台新型家电生产线改造项目"
        contents = f"{heading}\n{title}\n注塑废气经TA007处理后由DA010排放。".encode()
        (reports / name).write_bytes(contents)
        index = AssetIndex(code, name, 1, source_sha256=hashlib.sha256(contents).hexdigest())
        for n, line in enumerate(contents.decode().splitlines(), 1):
            index.add(Asset(f"{code}_P001_TXT_L{n:03}", 1, "TXT", line, [0, 11*n, 200, 11*n+10]))
        index.to_json(out / f"{code}_assets.json")
    mcp = FastMCP("ledger-web")
    web.register(mcp, out, reports)
    app = mcp.http_app(transport="sse") if hasattr(mcp, "http_app") else mcp.sse_app()
    return TestClient(app)


def test_single_stage_and_missing_slots(client, tmp_path):
    page = client.get("/lifecycle")
    assert page.status_code == 200 and page.text.count("待补证") == 4
    page = client.get("/lifecycle?eia=E&permit=")
    assert page.status_code == 200 and page.text.count("待补证") == 3
    assert "当前已验证阶段范围" in page.text and "TA007" in page.text
    result = client.get("/api/lifecycle?eia=E")
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert str(tmp_path) not in page.text and str(tmp_path.name) not in result.text
    assert [s["status"] for s in result.json()["lifecycle"]["stages"]] == ["available"] + ["missing"] * 3


def test_two_sources_and_stale_original(client, tmp_path):
    params = "?eia=E&acceptance=A"
    result = client.get("/api/lifecycle" + params)
    assert result.status_code == 200, result.text
    assert result.json()["lifecycle"]["links"][0]["outlet"] == "DA010"
    assert "待核实同一设施" in client.get("/lifecycle" + params).text
    (tmp_path / "reports" / "A.txt").write_text("new version", encoding="utf8")
    for base in ("/api/lifecycle", "/lifecycle"):
        response = client.get(base + params)
        assert response.status_code == 409 and "原件" in response.text
        assert tmp_path.name not in response.text and "TA007" not in response.text


def test_only_named_stages_and_local_codes(client):
    for query in ("", "?eia=../E", "?other=E", "?eia=E&eia=A", "?eia=E&permit=E"):
        assert client.get("/api/lifecycle" + query).status_code == 400
    assert client.get("/api/lifecycle?permit=E").status_code == 409
    assert client.get("/api/lifecycle?permit=absent").status_code == 404


def test_read_explicit_pinned_version_after_rollback(client, tmp_path):
    from ecoaudit.ontology.graph_store import build_graph, workspace, resolve_snapshot
    docs = {"eia": AssetIndex.from_json(tmp_path/"out"/"E_assets.json")}
    store = workspace(tmp_path/"out", docs)
    original = store.save(build_graph(docs))
    graph = store.load(original)
    assert len(resolve_snapshot(graph, {})["candidates"]) == 7
    graph.add_node("preview", layer="L4", kind="OntologyProposal")
    changed = store.save(graph, parent=original)
    store.rollback(original, actor="test", reason="演练")
    latest = client.get("/api/lifecycle?eia=E").json()["lifecycle"]
    assert latest["snapshot_version"] == original
    url = f"/lifecycle?eia=E&version={changed}"
    assert changed in client.get(url).text
    assert client.get("/api" + url).json()["lifecycle"]["layers"]["L4"] > latest["layers"]["L4"]
    assert client.get("/api/lifecycle?eia=E&version="+"a"*64).status_code == 409
    assert client.get("/api/lifecycle?eia=E&version=../").status_code == 400


def test_static_view_escapes_evidence_and_separates_quoted_from_measured(client):
    graph = client.get("/api/lifecycle?acceptance=A").json()
    data = graph["lifecycle"]
    data["project"] = "<script>alert(1)</script>"
    data["observations"] = [dict(stage="acceptance", document="A", nature="转引设计", scope="合计",
                                 field="fill_kg", value=4332, unit="kg", candidate_outlets=["DA010"],
                                 ids=["<img src=x>"])]
    graph["checks"] = [dict(label="年用量", formula="m×n", lhs=3, rhs=2, status="conflict")]
    html = render_timeline(graph)
    assert "<script>" not in html and "<img src=x>" not in html and "<form" not in html
    assert "&lt;img src=x&gt;" in html and "转引设计" in html and "建成实测值" in html
    assert "候选排口" in html and "核算冲突" in html and "4332 kg" in html
