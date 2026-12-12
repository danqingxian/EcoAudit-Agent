"""Public, synthetic acceptance tests. No report downloads and no model calls."""
import asyncio
from pathlib import Path

import pytest

from ecoaudit.parser.assets import AssetIndex
from ecoaudit.reconcile import reconcile, review_balance
from ecoaudit.tracer import check_finding
from examples.demo import generate, run
from mcp_servers import ecoaudit_mcp as M


@pytest.fixture
def pair(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    out = tmp_path / "out"
    monkeypatch.setattr(M, "REPORTS", reports)
    monkeypatch.setattr(M, "OUT", out)
    result, cross, scenarios = run(reports, out)
    return result, cross, scenarios


def test_two_files_two_scenarios_and_unrelated_project(pair):
    result, cross, checks = pair
    assert result["findings"] and "None" not in result["findings"][0]["conclusion"]
    assert result["meta"]["llm"] is None and len(result["meta"]["sha256"]) == 64
    assert cross["status"] == "review" and cross["comparisons"][0]["values"] == {
        "DEMO": [300, 1080], "SPEC": [1080]}
    assert [c["expected_kg"] for c in checks] == [4847.4, 1727.4]
    assert all("仅核对算术" in c["basis_note"] for c in checks)
    assert "1380 kg" in result["findings"][0]["conclusion"]
    assert "1727.4 kg" in result["findings"][0]["conclusion"]
    assert [c["status"] for c in checks] == ["consistent", "review"]
    a, b = M._index("DEMO"), M._index("SPEC")
    assert reconcile([a, b], "DA002")["status"] == "insufficient"
    for item in b.assets:
        item.text = item.text.replace("海棠", "梧桐")
    assert reconcile([a, b], "DA001")["status"] == "insufficient"


def test_arithmetic_and_evidence_must_be_anchored(pair):
    idx = M._index("DEMO")
    ids = [e["asset_id"] for e in pair[2][0]["evidence"]]
    data = {"asset_ids": ids, "basis": "内部算术校验"}
    assert not check_finding(dict(data, quotes={ids[2]: "年吸附量为 05274 t/a"}), idx)["passed"]
    assert not check_finding(dict(data, asset_ids=[ids[0] + "x", ids[1]]), idx)["passed"]
    with pytest.raises(ValueError):
        review_balance(idx, ids[1], *ids[1:])
    idx.get(ids[1]).text = idx.get(ids[1]).text.replace("DA001", "DA002")
    with pytest.raises(ValueError):
        review_balance(idx, *ids)


def test_document_scope_and_safe_defaults(pair):
    for path in ["../secret.txt", "https://example.org", "a/b.pdf", r"C:\file.pdf", ".."]:
        with pytest.raises(ValueError):
            M._resolve(path)
    with pytest.raises(ValueError):
        M._index("../elsewhere")
    with pytest.raises(ValueError):
        M._document("DEMO", "涂装_设备清单.pdf")
    with pytest.raises(FileExistsError):
        p = M.REPORTS / "manual.pdf"
        p.write_bytes(b"user document")
        generate(p)
    assert "rollback_kg" not in {row[0] for items in M.SERVICES.values() for row in items}


def test_mcp_roundtrip(pair):
    from fastmcp import Client
    async def exercise():
        async with Client(M.build_server("all")) as c:
            names = {tool.name for tool in await c.list_tools()}
            assert {"audit_report", "reconcile_carbon_documents", "extract_asset_graph"} <= names
            assert "rollback_kg" not in names
            for name, args in [
                ("list_reports", {}),
                ("audit_report", dict(report="涂装_演示报告.pdf", project_code="DEMO", crop_evidence=False)),
                ("extract_asset_graph", dict(report="涂装_演示报告.pdf", project_code="DEMO", pages=[1, 2])),
                ("reconcile_carbon_documents", dict(report_codes=["DEMO", "SPEC"], facility_id="DA001")),
            ]:
                response = await c.call_tool(name, args)
                assert not response.is_error
                if name == "audit_report":
                    assert response.data["coverage_note"] and response.data["findings"]
                if name == "extract_asset_graph":
                    assert response.data["summary"]["flow_edges"] >= 2
                if name == "reconcile_carbon_documents":
                    assert response.data["status"] == "review"
    asyncio.run(exercise())
