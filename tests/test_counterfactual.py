"""Counterfactuals never rewrite the report, metric bindings or approval decisions."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from ecoaudit.reason.counterfactual import solve_counterfactual, verify_plan
from ecoaudit.reason.ledger import Ledger


def _demo():
    ledger = Ledger("sample")
    for k, unit, value in (("m", "kg", 1080), ("m", "kg", 300), ("n", "次/a", 4),
                           ("target", "t/a", .5274), ("reported", "kg/年", 1727.4)):
        ledger.var(k, k, unit)
        ledger.observe(k, value, f"SAMPLE_P001_TXT_{k}_{value}", 1, "text")
    ledger.observe("reported", 1727.4, "SAMPLE_P003_TBL3-5_R02C1", 3, "param_table")
    ledger.lifecycle = dict(snapshot_version="snapshot-v1")
    ledger.relate("target", "物理吸附能力覆盖目标", "m*n*.15 >= R*1000", ["m", "n", "target"], "ge",
                  lambda v: (v["m"]*v["n"]*.15, v["target"]*1000), rtol=0)
    variables = {
        "m": dict(permission="TUNABLE", claim_id="m#2", domain=[300,600,900,1080,1200],
                  min=0, max=1080, fixed_cost=600),
        "n": dict(permission="TUNABLE", min=1, max=12, integer=True, fixed_cost=30),
        "R": dict(permission="LOCKED", var="target", unit="kg/年", verified=True),
        "s": dict(permission="LOCKED", unit="比例", value=.15),
        "capacity": dict(permission="DERIVED", unit="kg/年", expr="m*n*s"),
        "W": dict(permission="DERIVED", var="reported", unit="kg/年", expr="m*n+min(capacity,R)",
                  anchors=[dict(asset_id="SAMPLE_P003_TBL3-5_R02C1", chapter="固体废物")]),
        "storage": dict(permission="DERIVED", unit="kg", expr="W/n"),
        "rate": dict(permission="LOCKED", value=4, unit="元/kg"),
        "unit_fee": dict(permission="LOCKED", value=3, unit="元/kg"),
        "op": dict(permission="DERIVED", expr="m*n*rate", unit="元/年"),
        "disp": dict(permission="DERIVED", expr="W*unit_fee", unit="元/年"),
    }
    return ledger, dict(variables=variables, costs=dict(operation="op", disposal="disp"),
                        ledger_phases={"target": "compliance"})


def test_discrete_pareto_cascade_and_no_rewrite():
    ledger, scenario = _demo()
    previous, original = deepcopy(scenario), deepcopy(ledger.graph())
    report = solve_counterfactual(ledger, scenario)
    assert report["snapshot_version"] == "snapshot-v1"
    assert report["original"]["values"]["W"] == 1727.4
    assert report["physical"]["values"]["W"] == 1380
    assert report["physical"]["values"]["capacity"] == 180
    assert not report["physical"]["feasible"] and report["physical"]["physical_feasible"]
    assert report["search"]["evaluated"] == 48 and report["search"]["complete"]
    assert report["search"]["feasible"] == 26
    assert len({r["id"] for r in report["search"]["preferences"]}) == 2
    assert {(p["values"]["m"], p["values"]["n"]) for p in report["pareto"]} == {(300, 12), (600, 6)}
    for p in report["pareto"]:
        assert p["verified"] and verify_plan(ledger, scenario, p)["passed"]
        assert p["values"]["W"] == 4127.4 and p["values"]["R"] == 527.4
        assert p["objectives"]["operation"] == 9600 and p["objectives"]["disposal"] == 8242.2
        assert p["values"]["storage"] == pytest.approx(4127.4/p["values"]["n"])
        edits = [e for e in p["blast_radius"] if e["variable"] == "W"]
        assert {e["page"] for e in edits} == {1, 3}
        assert any(e["chapter"] == "固体废物" and e["table"] == "3-5"
                   and (e["old_value"], e["new_value"]) == (1727.4, 4127.4) for e in edits)
        assert all(e["page"] is None for e in p["blast_radius"] if not e["linked"])
    assert ledger.graph() == original and scenario == previous
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize("section,key", [
    ("values", "m"), ("values", "R"), ("values", "W"), ("objectives", "fixed"),
    ("checks", 0), ("blast_radius", 0),
])
def test_independent_arithmetic_rejects_tampering(section, key):
    ledger, scenario = _demo()
    plan = solve_counterfactual(ledger, scenario)["repair"]
    plan[section][key] = 9999
    assert not verify_plan(ledger, scenario, plan)["passed"]


def test_correction_needs_a_distinct_matching_source_and_does_not_become_an_engineering_plan():
    ledger, scenario = _demo()
    variables = scenario["variables"]
    variables["n"] = dict(permission="LOCKED")
    variables["m"] = dict(permission="CORRIGIBLE", claim_id="m#2", alternatives=[
        dict(value=1080, asset_ids=["SAMPLE_P001_TXT_m_1080"], reason="另处填报，须复核口径")])
    result = solve_counterfactual(ledger, scenario)
    assert result["status"] == "report_only" and not result["pareto"] and result["repair"] is None
    correction, = result["corrections"]
    assert not correction["physical_effect"] and correction["kind"] == "report_only"
    assert correction["objectives"]["operation"] == 0 and correction["objectives"]["disposal"] == 0
    assert result["physical"]["values"]["capacity"] == 180
    assert verify_plan(ledger, scenario, correction)["passed"]
    for invalid in ("SAMPLE_P001_TXT_m_300", "NOT_REAL"):
        variables["m"]["alternatives"][0]["asset_ids"] = [invalid]
        assert not solve_counterfactual(ledger, scenario)["corrections"]


def test_infeasible_unknown_and_search_budget_are_distinct():
    ledger, scenario = _demo()
    scenario["max_evaluations"] = 5
    report = solve_counterfactual(ledger, scenario)
    assert report["status"] == "unknown" and not report["search"]["complete"]
    del scenario["max_evaluations"]
    scenario["variables"]["n"]["max"] = 2
    assert solve_counterfactual(ledger, scenario)["status"] == "infeasible"
    scenario["variables"]["n"]["max"] = 12
    scenario["variables"]["storage"]["expr"] = "W/(n-n)"
    assert solve_counterfactual(ledger, scenario)["status"] == "unknown"


@pytest.mark.parametrize("change", [
    dict(verified=True), dict(scale=0), dict(claim_id="n#1"), dict(value=301),
    dict(permission="LOCKED"), dict(permission="DERIVED", expr="x"),
])
def test_claim_identity_and_permissions_are_enforced(change):
    ledger, scenario = _demo()
    scenario["variables"]["m"].update(change)
    with pytest.raises(ValueError):
        solve_counterfactual(ledger, scenario)


@pytest.mark.parametrize("expression", ["storage+W", "abs(m)", "__import__('os')", "n**2", "not_a_variable"])
def test_cycle_or_unbound_expression_is_rejected(expression):
    ledger, scenario = _demo()
    scenario["variables"]["storage"]["expr"] = expression
    with pytest.raises(ValueError):
        solve_counterfactual(ledger, scenario)


def test_velocity_dwell_discrete_count_and_zero_baseline():
    ledger = Ledger("velocity")
    scenario = dict(variables={
        "velocity": dict(permission="TUNABLE", value=0, unit="m/s", min=.3, max=.6, step=.1),
        "dwell": dict(permission="TUNABLE", value=0, unit="s", min=1, max=3, step=1),
        "n": dict(permission="TUNABLE", value=0, unit="次/年", domain=[1, 1.5, 2]),
    }, constraints=[dict(lhs="dwell", op="ge", rhs=2), dict(lhs="n", op="ge", rhs=1.5)])
    report = solve_counterfactual(ledger, scenario)
    assert report["search"]["evaluated"] == 24
    assert report["repair"]["values"] == {"velocity": .3, "dwell": 2, "n": 2}
    assert report["repair"]["objectives"]["adjustment"] > 0
    assert report["physical"]["projected"]
    assert report["physical"]["values"] == report["repair"]["values"]
    assert report["original"]["values"]["n"] == 0


def test_physical_projection_can_fall_short_of_target_in_tonnes():
    scenario = dict(variables={
        "w": dict(permission="TUNABLE", unit="t/a", value=0, domain=[1, 2]),
    }, constraints=[dict(lhs="w", rhs=2, op="ge", phase="compliance")])
    result = solve_counterfactual(Ledger("units"), scenario)
    assert result["physical"]["values"]["w"] == 1 and not result["physical"]["feasible"]
    assert result["repair"]["values"]["w"] == 2
    assert result["repair"]["checks"][-1]["rhs"] == 2000
    scenario["constraints"] = [dict(lhs=2, rhs="w", op="le")]
    assert solve_counterfactual(Ledger("units"), scenario)["repair"]["values"]["w"] == 2


def test_zero_cost_denominator_is_unknown_not_an_optimistic_zero():
    ledger, scenario = _demo()
    scenario["variables"]["op"]["expr"] = "m*n*rate/(s-s)"
    result = solve_counterfactual(ledger, scenario)
    assert result["status"] == "unknown" and not result["pareto"]
    assert "分母" in result["errors"][0]


def _real(code):
    from ecoaudit.studio.manual import _read
    path = Path("out", code+"_assets.json")
    if not path.exists():
        pytest.skip("requires local original and asset index "+code)
    return _read(path, code, Path("reports"))[0]


def test_real_dahua_pinned_ledger_isolates_the_other_outlet(tmp_path):
    from ecoaudit.ontology.graph_store import build_graph, compile_ledger
    from ecoaudit.ontology.snapshots import SnapshotStore
    store = SnapshotStore(tmp_path)
    version = store.save(build_graph({"eia":_real("GEIA"), "acceptance":_real("GSPEC")}))
    ledger = compile_ledger(store.load(version))
    c1, c2 = ledger.constraints.values()
    spec = {alias: dict(permission="LOCKED", var=vid) for alias,vid in c1.spec["bindings"].items()}
    result = solve_counterfactual(ledger, dict(variables=spec))
    assert result["status"] == "feasible" and result["snapshot_version"] == version
    assert c2.id in result["scope"]["unbound"]
    check = next(row for row in result["original"]["checks"] if row["id"] == c1.id)
    assert (check["lhs"], check["rhs"]) == (525, 521)
    assert not result["repair"]["physical_effect"] and not result["blast_radius"]


def test_huainan_real_mist_remains_infeasible_without_new_sources():
    from ecoaudit.reason.builders import build_ledger
    ledger = build_ledger(_real("HN266"))
    variables = {v:dict(permission="LOCKED") for v in ["fw","fnew","fmist","pb_治理设施去除量_固份"]}
    report = solve_counterfactual(ledger, dict(variables=variables))
    assert report["status"] == "infeasible"
    assert report["search"]["failed_checks"]["F_mist"] == 1
    assert report["variables"]["fmist"]["anchors"][0]["asset_id"] == "HN266_P136_TXT_L001"
