from copy import deepcopy

import pytest

from ecoaudit.scenario_check import BALANCE, BATCH, CARBON, COMPONENT, verify_scenarios


def _card(tool, inputs, *rows):
    return {"tool": tool, "inputs": inputs, "scenarios": list(rows)}


@pytest.mark.parametrize("trace,field", [
    (_card(BATCH, dict(m_fill_kg=250, R_kg=235), dict(n_per_a=3, waste_expected_kg=985)), "waste_expected_kg"),
    (_card(BALANCE, dict(mist_removed_t=170.948, mist_in_filter_t=159),
           {"label": "差值", "diff_t": 11.948, "pass": False}), "diff_t"),
    (_card(BALANCE, dict(paint_balance_solid_kg=500, hazwaste_sludge_kg=555.0004),
           {"label": "差值", "diff_kg": -55, "pass": False}), "diff_kg"),
    (_card(CARBON, dict(R_kg=117, m_fill_kg=800, n=1, s_report=.3, Q=32000, c_gen=4.05, eff=.9, hours=1000),
           dict(s=.3, source="报告", carbon_needed_kg=390, fill_kg=800, supports=True, cycle_hours=2058)),
     "cycle_hours"),
    (_card(CARBON, dict(R_kg_per_a=527.4, n_per_a=4),
           dict(label="参数表", annual_carbon_kg=1200, max_adsorbed_kg=180, supports_reduction=False,
                cycle_days=None, m_fill_min_kg=879, waste_expected_kg=1380, passed=False, m_fill_kg=300, s=.15)),
     "waste_expected_kg"),
])
def test_legacy_scenario_rejects_tampered_totals_and_extras(trace, field):
    assert verify_scenarios(trace) == []
    broken = deepcopy(trace)
    broken["scenarios"][0][field] += .001
    assert verify_scenarios(broken)
    assert verify_scenarios(dict(trace, formula="0+1=9"))
    assert verify_scenarios(dict(trace, scenarios=[]))
    assert verify_scenarios(dict(trace, tool="unsupported"))


def test_capacity_alone_cannot_prove_cycle_meets_claimed_interval():
    trace = _card(CARBON, dict(R_kg_per_a=50, n_per_a=1, c_mg_m3=100, Q_m3_h=10000, t_h_d=10,
                                operating_days_per_a=300),
                  dict(label="原文", annual_carbon_kg=500, max_adsorbed_kg=50, supports_reduction=True,
                       cycle_days=5, m_fill_min_kg=500, waste_expected_kg=550, passed=False, m_fill_kg=500, s=.1))
    assert verify_scenarios(trace) == []
    trace["scenarios"][0]["passed"] = True
    assert verify_scenarios(trace)
    trace["scenarios"][0]["passed"] = 0
    assert verify_scenarios(trace)


def test_recompute_both_reported_and_repaired_balance():
    trace = _card(BALANCE, {"in": 100, "out_items": {"进入废气": 40, "进入固废": 15},
                            "process_sum": 85, "residual": 15},
                  {"label": "报告填报", "out_sum": 55, "pass": False},
                  {"label": "按正文更正", "out": {"进入废气": 85, "进入固废": 15}, "pass": True})
    assert verify_scenarios(trace) == []
    trace["scenarios"][1]["out"]["进入废气"] = 0
    assert verify_scenarios(trace)


def test_components_are_rounded_per_material_and_per_substance_separately():
    materials = [dict(material=k, usage_kg=1, volatile=[["甲苯", .1234]], voc_kg=.123) for k in ("甲", "乙")]
    trace = _card(COMPONENT, dict(materials=materials),
                  {"label": "成分账", "by_substance": {"甲苯": .247}, "voc_total_kg": .246, "pass": True})
    assert verify_scenarios(trace) == []
    materials[1]["voc_kg"] = .124
    assert verify_scenarios(trace)
    materials[1]["usage_kg"] = float("inf")
    assert verify_scenarios(trace)
