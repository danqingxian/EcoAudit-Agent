import pytest
from ecoaudit.calc.carbon import CarbonScenario, audit_activated_carbon, replacement_cycle_days, implied_operating_days

BASE = dict(n_per_a=4, R_kg_per_a=527.4, c_mg_m3=9.9801, Q_m3_h=22000, t_h_d=8, s_source="test")


def test_report_formula_reproduced():
    # 报告第 48 页：T = 1080×15%÷(9.9801×10⁻⁶×22000×8) ≈ 92.23
    assert replacement_cycle_days(1080, 0.15, 9.9801, 22000, 8) == pytest.approx(92.23, abs=0.01)


def test_1080_passes():
    r = audit_activated_carbon(CarbonScenario("1080", 1080, 0.15, **BASE, reported_waste_kg_per_a=4900))
    assert r.passed and r.max_adsorbed_kg == 648 and r.cycle_days == pytest.approx(92.2, abs=0.1)
    assert r.waste_expected_kg == pytest.approx(4847.4, abs=0.1)
    assert r.m_fill_min_kg == pytest.approx(879, abs=0.5)


def test_300_fails():
    r = audit_activated_carbon(CarbonScenario("300", 300, 0.15, **BASE))
    assert not r.passed and not r.supports_reduction
    assert r.max_adsorbed_kg == 180 and r.cycle_days == pytest.approx(25.6, abs=0.1)


def test_300_honeycomb_still_fails():
    r = audit_activated_carbon(CarbonScenario("300蜂窝", 300, 0.20, **BASE))
    assert not r.passed and r.max_adsorbed_kg == 240
    assert r.cycle_days == pytest.approx(34.2, abs=0.1) and r.m_fill_min_kg == pytest.approx(659.2, abs=0.1)


def test_two_stage_600():
    assert replacement_cycle_days(600, 0.15, 9.9801, 22000, 8) == pytest.approx(51.2, abs=0.1)


def test_implied_days():
    assert implied_operating_days(527.4, 9.9801, 22000, 8) == pytest.approx(300.3, abs=0.1)


def test_invalid():
    with pytest.raises(ValueError):
        audit_activated_carbon(CarbonScenario("bad", 300, 0, **BASE))
