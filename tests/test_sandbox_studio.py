"""Studio and JSON expose the same version-bound, read-only counterfactual result."""
from copy import deepcopy
import sys
from types import ModuleType

import pytest
from fastmcp import FastMCP
from starlette.testclient import TestClient

from ecoaudit.reason.counterfactual import solve_counterfactual
from ecoaudit.reason.ledger import Ledger
from ecoaudit.studio import sandbox


def _case(case, mode, version):
    ledger = Ledger(case)
    ledger.lifecycle = dict(snapshot_version=version or "a"*64)
    anchors = [dict(asset_id="A_P003_TBL1_R2", document="A", page=3, chapter="固废", table="表 1")]
    scenario = dict(variables={
        "m": dict(permission="TUNABLE", unit="kg", value=1, domain=[1, 2], fixed_cost=20),
        "n": dict(permission="TUNABLE", unit="次/年", value=1, domain=[1, 3], fixed_cost=5),
        "w": dict(permission="DERIVED", unit="kg/年", label="废活性炭", expr="m*n", value=9, anchors=anchors),
    }, constraints=[dict(lhs="w", op="ge", rhs=2, phase="compliance")])
    report = solve_counterfactual(ledger, scenario)
    report.update(case=case, mode=mode, project="试算</script><img src=x onerror=alert(1)>",
                  gate=dict(passed=True, checks=dict.fromkeys(sandbox.GATES, True), errors=[]),
                  references=[dict(**anchors[0], quote="<script>alert(2)</script>", sha256="b"*64)],
                  assumptions=["每年计次"])
    return report


@pytest.fixture
def client(monkeypatch, tmp_path):
    module = ModuleType("ecoaudit.reason.sandbox_cases")

    def load_case(out_dir, reports_dir, case, mode, version):
        assert (out_dir, reports_dir) == (tmp_path/"out", tmp_path/"reports")
        if version == "0"*64:
            raise ValueError("private path " + str(tmp_path))
        if version == "1"*64:
            raise FileNotFoundError(str(tmp_path))
        return _case(case, mode, version)

    module.load_case = load_case
    monkeypatch.setitem(sys.modules, module.__name__, module)
    mcp = FastMCP("sandbox-studio")
    sandbox.register(mcp, tmp_path/"out", tmp_path/"reports")
    app = mcp.http_app(transport="sse") if hasattr(mcp, "http_app") else mcp.sse_app()
    return TestClient(app)


def test_pareto_switch_and_provenance(client):
    html = client.get("/sandbox").text
    for token in ("原始填报态", "物理可实现态", "合规修复态", "全书级联修改清单", "物理态复算", "修复态联动",
                  "五重门禁 · 通过", "每年计次", "固废", "表 1", "第 3 页", "A_P003_TBL1_R2", "b"*64,
                  "固定变更成本", "归一化调整幅度", "年运行增量", "年危废处置增量"):
        assert token in html
    assert html.count("<section data-plan=") == 2
    assert html.count("<option value=") == 2 and html.count("selected>") == 1
    assert html.count("<script>") == 1 and "<img src=x" not in html
    assert html.count("未计入") == 4
    assert "&lt;script&gt;alert(2)" in html
    assert "/api/sandbox?case=demo&amp;mode=base&amp;version=" + "a"*64 in html


def test_api_version_and_no_store(client):
    for case, mode in [("huainan", "base"), ("dahua", "base"), ("demo", "upgrade")]:
        reply = client.get(f"/api/sandbox?case={case}&mode={mode}&version=" + "c"*64)
        assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
        assert reply.json() == _case(case, mode, "c"*64)
    assert client.get("/api/sandbox?version=").json()["case"] == "demo"


def test_bad_query_and_non_disclosing_errors(client, tmp_path):
    for path in ("/sandbox", "/api/sandbox"):
        for query in ("case=demo&case=dahua", "case=../", "mode=x", "case=dahua&mode=upgrade", "x=1",
                      "version=x", "version="+"g"*64):
            assert client.get(f"{path}?{query}").status_code == 400
        for input_version, status in (("0"*64, 409), ("1"*64, 404)):
            reply = client.get(f"{path}?version={input_version}")
            assert reply.status_code == status
            assert "private path" not in reply.text and tmp_path.name not in reply.text


def test_report_only_and_infeasible_cannot_show_an_engineering_repair():
    data = _case("demo", "base", None)
    correction = deepcopy(data["repair"])
    correction["blast_radius"][0]["support"] = dict(asset_ids=["A_P001_TXT_L001"], reason="复核另一章节")
    data.update(pareto=[], repair=None, corrections=[correction], status="report_only")
    html = sandbox.render_sandbox(data)
    assert "仅有报告勘误建议" in html and "勘误不改变实际治理能力" in html
    assert "A_P001_TXT_L001" in html and "复核另一章节" in html
    assert "无可展示方案" in html and "<option" not in html
    data.update(status="infeasible", corrections=[], errors=["工程上限不足"])
    data["diagnosis"] = {"root_causes": [{"desc": "漆雾平衡需核对"}]}
    html = sandbox.render_sandbox(data)
    assert "约束内无解" in html and "工程上限不足" in html and "无可展示方案" in html
    assert "漆雾平衡需核对" in html
