"""In-process MCP tests use temporary originals. No SSE port, Docker, network or live decisions."""
import asyncio
import json
from types import SimpleNamespace

from fastmcp import Client
import pytest

from ecoaudit.parser.loader import fingerprint
from examples.demo import generate
from mcp_servers import ecoaudit_mcp as host
from mcp_servers import v2_projects, v2_public
from mcp_servers.v2_tools import V2_NAMES, V2Tools
from test_evidence_gate import _docs, _finding
from test_real_domains import _fiscal_pair


@pytest.fixture
def tools(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "REPORTS", tmp_path)
    monkeypatch.setattr(host, "OUT", tmp_path / "out")
    return V2Tools(host)


@pytest.fixture
def pair(tools, tmp_path):
    idx, paths = _docs(tmp_path)
    tools.v2_archive({code: file.name for code, file in paths.items()})
    snapshot = tools.v2_build("AEIA")
    return tools, _finding(idx)["standard_context"], snapshot["version"]


@pytest.fixture
def sandbox(tools, tmp_path):
    for code in ("DEMO", "SPEC"):
        generate(tmp_path / (code + ".pdf"), code == "SPEC")
    tools.v2_archive({"DEMO": "DEMO.pdf", "SPEC": "SPEC.pdf"})
    tools.v2_build("DEMO")
    return tools


def test_mcp_catalogues_and_real_transport_serialization(pair):
    _, context, _ = pair

    async def exercise():
        async with Client(host.build_server("all")) as baseline, Client(host.build_server("v2")) as newer:
            legacy = {t.name for t in await baseline.list_tools()}
            catalog = {t.name for t in await newer.list_tools()}
            assert len(legacy - {"test_confirm_form"}) == 23
            assert catalog == set(V2_NAMES) and len(catalog) == 23 and catalog.isdisjoint(legacy)
            assert not any(name.startswith(("v2_approve", "v2_reject", "v2_rollback")) for name in catalog)
            result = await newer.call_tool("v2_evidence", {"project": "AEIA", "context": context})
            finding = result.data["finding"]
            assert [r["value"] for r in finding["evidence"]] == [2700, 4332]
            assert finding["calculation"]["result"] == 1632
            proof = await baseline.call_tool("verify_finding", {"finding": finding})
            assert proof.data["passed"] and all(proof.data["checks"].values())
            # Old clients require a nonempty text payload even for an empty result.
            none = await baseline.call_tool("search_assets", {"project_code": "AEIA", "keyword": "NONE"})
            assert none.content[0].text == "[]"

    asyncio.run(exercise())


def test_project_creation_does_not_replace_snapshots(pair, tmp_path):
    api, _, version = pair
    assert api.v2_build("AEIA")["created"] is False
    info = api.v2_inspect("AEIA", version)
    assert set(info["layers"]) == {"L1", "L2", "L3", "L4"}
    assert [r["stage"] for r in info["stages"] if r["status"] == "missing"] == ["procurement", "permit"]
    assert api.v2_flow("AEIA")["unavailable"] == ["AEIA", "ASPEC"]
    with pytest.raises(ValueError):
        api.v2_build("AEIA", {"eia": "ASPEC"})
    with pytest.raises(ValueError):
        api.v2_inspect("AEIA", "0" * 64)
    (tmp_path / "AEIA.txt").write_text("replacement", encoding="utf8")
    with pytest.raises(ValueError, match="变更"):
        api.v2_inspect("AEIA")


@pytest.mark.parametrize("field,value", [("source_sha256", None), ("source_pdf", "ASPEC.txt")])
def test_archive_rejects_old_index_without_matching_original(pair, field, value):
    api, _, _ = pair
    cache = host.OUT / "AEIA_assets.json"
    old = json.loads(cache.read_text(encoding="utf8"))
    old[field] = value
    cache.write_text(json.dumps(old), encoding="utf8")
    with pytest.raises(ValueError):
        api.v2_archive({"AEIA": "AEIA.txt"})


def test_evidence_cannot_claim_uniqueness_from_first_page():
    pair = dict(status="review", left=dict(stage="eia", scope="合计", unit="kg"),
                right=dict(stage="acceptance", scope="合计", unit="kg"))
    offsets = []

    def diagnose(version, offset, limit):
        offsets.append(offset)
        return dict(items=[pair], next_offset=100 if offset == 0 else None)

    r = v2_projects.evidence(SimpleNamespace(diagnose=diagnose), "snapshot", {})
    assert offsets == [0, 100] and r["finding"] is None and r["status"] == "needs_evidence"


def test_user_supplied_project_uses_host_bound_names(tools, tmp_path):
    _, paths = _docs(tmp_path)
    tools.v2_archive({"NEW": paths["AEIA"].name, "NEWAC": paths["ASPEC"].name})
    built = tools.v2_build("NEW", {"eia": "NEW", "acceptance": "NEWAC"})
    assert tools.v2_inspect("NEW")["version"] == built["version"]
    hit = tools.v2_search("NEW", "2.7吨", page=34)["items"][0]
    assert "2.7 吨" in hit["quote"]
    assert tools.v2_search("NEW", asset_id=hit["asset_id"])["total"] == 1


def test_dynamic_six_steps_three_layers_and_diagnosis(pair):
    api, context, v = pair
    result = api.v2_match("AEIA", context, "DB44/814-2010", v)
    assert result["status"] == "excluded" and len(result["candidates"][0]["steps"]) == 6
    summary = api.v2_major_change("AEIA", v)
    assert summary["legal"]["determination"] is None
    for section in ("facts", "screening", "legal"):
        page = api.v2_change_page("AEIA", section, v, limit=1)
        assert page["total"] == summary[section]["total"]
        assert page["policy_hash"] == summary["policy_hash"]
    assert api.v2_align("AEIA", v)["version"] == v
    c = api.v2_diagnose("AEIA", v)["items"][0]
    assert c["supplementary_ids"] and c["before"][0]["kind"] != c["after"][0]["kind"]


def test_governance_cannot_apply_or_rebind_approval(pair):
    api, _, version = pair
    assert api.v2_mine("AEIA")["version"] == version
    status = api.v2_get_approval_status("AEIA")
    assert not status["can_approve"] and status["approval_url"].endswith("/approve")
    assert api.v2_proposals("AEIA")["version"] == version
    with pytest.raises(ValueError):
        api.v2_mine("AEIA", enqueue=True)
    with pytest.raises(ValueError):
        api.v2_backscan("AEIA", kg_version="../../escape")
    assert api.v2_backscan("AEIA")["approved"]["total"] == 0
    assert api.v2_inspect("AEIA")["head"] == version


def test_sandbox_preserves_inputs_and_pages_edits(sandbox):
    check = sandbox.v2_checks("DEMO", limit=1)
    assert check["mode"] == "sandbox_physical" and check["gate"]["passed"]
    assert (check["items"][0]["lhs"], check["items"][0]["rhs"]) == (180, 527.4)
    diagnosis = sandbox.v2_diagnose("DEMO")
    assert diagnosis["mode"] == "source_ledger" and diagnosis["items"][0]["kind"] == "ClaimError"
    result = sandbox.v2_sandbox(mode="upgrade")
    assert result["anchors"]["m"][0]["page"] == 2
    assert result["anchors"]["m"][0]["asset_id"].startswith("DEMO_P002_")
    assert result["gate"]["passed"] and len(result["pareto"]) == 2
    assert result["physical"]["W"] == 1380 and result["physical_conflicts"][0]["id"] == "capacity"
    plan = result["pareto"][0]
    page = sandbox.v2_plan_page(mode="upgrade", plan_id=plan["id"], version=result["version"], limit=1)
    assert page["edits"]["next_offset"] == 1 and page["edits"]["total"] == plan["edits"]
    custom = {"variables": {"x": dict(permission="TUNABLE", value=1, domain=[1, 2], min=1, max=2, unit="kg"),
                            "y": dict(permission="DERIVED", expr="x*3", unit="kg")}}
    assert not sandbox.v2_counterfactual("DEMO", custom)["provenance_verified"]


def test_each_pareto_point_explains_annual_totals_and_increments(sandbox):
    result = sandbox.v2_sandbox(mode="upgrade")
    basis = result["cost_basis"]
    assert basis["unit"] == "元/年"
    assert basis["annual_baseline"] == dict(operation=4800, disposal=4140)
    assert {(p["values"]["m"], p["values"]["n"]) for p in result["pareto"]} == {(300, 12), (600, 6)}
    for p in result["pareto"]:
        assert p["annual_increment"] == dict(operation=9600, disposal=8242.2)
        assert p["annual_total"] == dict(operation=14400, disposal=12382.2)
        for category in ("operation", "disposal"):
            assert p["annual_total"][category] == pytest.approx(
                p["annual_increment"][category] + basis["annual_baseline"][category])
    edit, = result["report_only"]
    assert edit["annual_total"] is None and edit["annual_increment"] is None
    other, = [p for p in result["pareto"] if p["id"] != result["selected"]]
    page = sandbox.v2_plan_page(mode="upgrade", plan_id=other["id"])
    assert page["cost_basis"] == basis and page["values"] == other["values"]
    assert page["choices"] == result["pareto"] + result["report_only"]


def test_custom_counterfactual_annual_baseline_precedes_physical_projection(sandbox):
    variables = dict(
        x=dict(permission="TUNABLE", value=1, domain=[2, 3], min=2, max=3, unit="kg/年"),
        rate=dict(permission="LOCKED", value=2, unit="元/kg"),
        annual=dict(permission="DERIVED", unit="元/年", expr="x*rate"))
    test = sandbox.v2_counterfactual("DEMO", {"variables": variables, "costs": {"operation": "annual"}})
    assert test["cost_basis"]["annual_baseline"] == {"operation": 2}
    plan, = test["pareto"]["items"]
    assert test["repair"] == plan
    assert plan["annual_total"] == {"operation": 4}
    assert plan["annual_increment"] == {"operation": 2}


def test_real_review_recomputes_fiscal_claim_and_refuses_edited_source(tools, tmp_path, monkeypatch):
    paths, idx = _fiscal_pair(tmp_path, "2025", "项目甲")
    expected = {}
    for code, key in (("GBUDGET", "B"), ("GFINAL", "F")):
        path = paths[key].with_suffix(".html")
        paths[key].rename(path)
        doc = idx[key]
        doc.project_code, doc.source_pdf = code, path.name
        expected[code] = doc
        monkeypatch.setitem(v2_public.MANIFEST, code, dict(sha256=fingerprint(path)))
    monkeypatch.setenv("ECOAUDIT_REAL_SAMPLES", str(tmp_path))
    monkeypatch.setattr(v2_public, "read_sources", lambda paths, cache: expected)
    page = tools.v2_review_page("G1", limit=1)
    final = page["total"] - 1
    claim = tools.v2_review_page("G1", final)["rows"][0]
    assert claim["calculation"]["lhs"] == .7
    claim["calculation"]["lhs"] = 999
    proof = tools.v2_verify_review("G1", final, claim["review_id"])
    assert proof["passed"] and proof["calculation"]["lhs"] == .7
    assert len(proof["checks"]) == 5 and proof["cross_document"]
    assert proof["evidence"]["decrease_rate"]["excerpt"] == "30%"
    assert all("测试局" not in r["quote"] for r in proof["basis_excerpts"])
    assert {r["quote"] for r in proof["basis_excerpts"]} >= {
        "一般公共预算支出表（按功能分类）", "一般公共预算财政拨款支出决算表", "单位：万元"}
    with pytest.raises(ValueError):
        tools.v2_verify_review("G1", final, "wrong-version")
    path.write_text("changed original", encoding="utf8")
    with pytest.raises(ValueError):
        tools.v2_verify_review("G1", final)


def test_public_excerpts_never_return_mixed_ocr_or_contact_fields():
    assert v2_public._excerpt("用户姓名：甲 证明材料") is None
    assert v2_public._excerpt("13812345678") is None
    assert v2_public._excerpt("35%，主要变动情况：联系人甲") == "35%"
    assert v2_public._excerpt("甲方向乙方支付合同总价50%合同款，联系人甲") == "支付合同总价50%合同款"


def test_demo_and_registered_dsl_are_distinct_from_public_data(tools):
    page = tools.v2_demo("mfg_bom_audit", limit=1)
    assert page["synthetic"] and page["items"][0]["passed"] and "expected" not in page["items"][0]
    facts = dict(qty={"value": 3, "unit": "件"}, quota={"value": 2, "unit": "kg/件"},
                 demand={"value": 100, "unit": "kg"})
    result = tools.v2_evaluate("mfg_bom_audit", "bom_demand", facts)
    assert result["status"] == "conflict" and not result["provenance_verified"]


@pytest.mark.parametrize("method,params", [
    ("v2_archive", {"documents": {"A": "../x.pdf"}}),
    ("v2_archive", {"documents": {"GFINAL": "x.pdf"}}),
    ("v2_review_page", {"project": "../G1"}),
    ("v2_search", {"project_code": "../../X"}),
    ("v2_build", {"project": ".."}),
    ("v2_checks", {"project": "DEMO", "offset": -1}),
    ("v2_mine", {"project": "DEMO", "max_chunks": 11}),
    ("v2_plan_page", {"case": "demo", "limit": 11}),
])
def test_bounded_mcp_paths_and_paging(tools, method, params):
    with pytest.raises(ValueError):
        getattr(tools, method)(**params)

def test_evidence_preserves_exact_pre_handoff_check(pair, monkeypatch):
    api, context, _ = pair
    monkeypatch.delenv("ECOAUDIT_MCP_PROJECTION", raising=False)
    packet = api.v2_evidence("AEIA", context=context)
    certificate = packet["source_verification"]
    assert certificate["passed"] and len(certificate["checks"]) == 5
    assert all(certificate["checks"].values())
    packet["finding"]["evidence"][0].pop("sha256")
    assert not host.t_verify_finding(finding=packet["finding"])["passed"]
    monkeypatch.setenv("ECOAUDIT_MCP_PROJECTION", "study")
    assert "source_verification" not in api.v2_evidence("AEIA", context=context)


def test_capacity_response_separates_required_removal_and_shortfall():
    from mcp_servers.v2_tools import _outlet_summary
    data = _outlet_summary({"capDA010": 525, "RDA010": 521, "capDA011": 100, "RDA011": 200})
    assert [r["年需削减量"] for r in data] == [521, 200]
    assert [r["额外容量缺口"] for r in data] == [0, 100]
    assert [r["余量"] for r in data] == [4, 0]


def test_dont_lose_value_cells_to_header_truncation():
    from mcp_servers.v2_tools import _quantity_anchors
    support = [dict(asset_id=f"P_TBL_R01C{n}", quote="表头") for n in range(6)]
    cell = dict(asset_id="P_TBL_R02C6", quote="0.521")
    var = dict(label="DA010 removed_kg_y", anchors=support+[cell], unit="kg/年")
    rows = _quantity_anchors(var, 521)
    assert len(rows) == 5
    assert rows[0]["asset_id"] == cell["asset_id"] and rows[0]["raw_unit"] == "t/a"
    assert all(row["role"] == "context" for row in rows[1:])
    assert all("role" not in row for row in _quantity_anchors(var, 522))


def test_months_are_inverse_to_yearly_changes(sandbox, monkeypatch):
    monkeypatch.delenv("ECOAUDIT_MCP_PROJECTION", raising=False)
    plans = sandbox.v2_sandbox(mode="upgrade")["更换安排"]
    assert {(p["年更换次数"], p["平均换炭间隔月"]) for p in plans} == {(6, 2), (12, 1)}
