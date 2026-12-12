"""账图根因诊断：合成账图单元测试 + 南京 / 淮南端到端 + 注入错例小规模回归。"""
import os
from pathlib import Path

import pytest

from ecoaudit.reason.ledger import Ledger

ROOT = Path(__file__).parent.parent
NJ = Path(os.environ.get("NJ_PDF", ROOT / "reports" / "南京_转向器项目报告表.pdf"))
HN = Path(os.environ.get("HN_TXT", ROOT / "reports" / "淮南_集中涂装中心报告书.txt"))


def _toy(m_table=300.0):
    """活性炭小账：m 在公式和正文各出现一次（1080），参数表写成 m_table。"""
    L = Ledger("T")
    for v, lab in (("m", "装填量"), ("n", "次数"), ("s", "吸附比例"), ("R", "削减量"), ("W", "废炭量")):
        L.var(v, lab)
    L.observe("m", 1080.0, "T_P48_L1", 48, "formula")
    L.observe("m", 1080.0, "T_P49_L4", 49, "formula")
    L.observe("m", m_table, "T_P49_TBL1_R9", 49, "param_table", group="1")
    L.observe("n", 4.0, "T_P14_L1", 14, "text")
    L.observe("s", 0.15, "T_P48_L2", 48, "formula")
    L.observe("R", 0.5274, "T_P34_TBL2_R3", 34, "emission_table")
    L.observe("W", 4.9, "T_P49_L6", 49, "text")
    L.relate("cap", "吸附能力 ≥ 削减量", "m·n·s ≥ R", ["m", "n", "s", "R"], "ge",
             lambda v: (v["m"] * v["n"] * v["s"], v["R"] * 1000), rtol=0)
    L.relate("waste", "废炭 = 用炭 + 吸附量", "W = m·n + R", ["W", "m", "n", "R"], "eq",
             lambda v: (v["W"] * 1000, v["m"] * v["n"] + v["R"] * 1000), rtol=0.05)
    return L


def test_consistent_ledger_has_no_cluster():
    r = _toy(1080.0).diagnose()
    assert r["inconsistent_clusters"] == 0 and r["root_causes"] == []


def test_toy_root_cause_is_table_value():
    r = _toy().diagnose()
    top = r["root_causes"][0]
    assert "300" in top["desc"] and top["p"] > 0.9
    assert top["fix"]["suggested_value"] == 1080.0


def test_implied_value_from_constraint():
    L = _toy(1080.0)
    L.claims["W#1"].value = 2.0           # 废炭量写错：应为 4.32 + 0.5274 = 4.8474
    r = L.diagnose()
    top = r["root_causes"][0]
    assert top["desc"].startswith("废炭量") and abs(top["fix"]["suggested_value"] - 4.8474) < 1e-3


def test_hs_tree_returns_minimal_diagnoses():
    r = _toy().diagnose()
    sets = [set(d["faulty"]) for c in r["clusters"] for d in c["diagnoses"]]
    for i, a in enumerate(sets):
        for j, b in enumerate(sets):
            assert i == j or not a < b


@pytest.fixture(scope="module")
def nj_result():
    if not NJ.exists():
        pytest.skip("南京报告表不在本机")
    from ecoaudit.reason.builders import load_ledger
    L = load_ledger(NJ, "NJ2025")
    return L, L.diagnose()


def test_nj_root_causes(nj_result):
    L, r = nj_result
    rc = {x["desc"].split("（")[0]: x for x in r["root_causes"]}
    assert rc["活性炭一次装填量 = 300.0kg"]["fix"]["suggested_value"] == 1080.0
    assert rc["活性炭一次装填量 = 300.0kg"]["p"] > 0.5
    sludge = next(x for x in r["root_causes"] if x["desc"].startswith("废漆渣"))
    assert abs(sludge["fix"]["suggested_value"] - 1.33699) < 1e-4
    vg = next(x for x in r["root_causes"] if x["desc"].startswith("VOCs 平衡·进入废气"))
    assert abs(vg["fix"]["suggested_value"] - 597.465) < 1e-3


@pytest.fixture(scope="module")
def hn_ledger():
    if not HN.exists():
        pytest.skip("淮南报告书不在本机")
    from ecoaudit.reason.builders import load_ledger
    return load_ledger(HN, "HN2024")


def test_hn_root_causes(hn_ledger):
    r = hn_ledger.diagnose()
    names = {c["name"] for c in r["clusters"]}
    assert "漆料平衡与废过滤棉" in names and "喷塑线活性炭" in names
    assert any(x["desc"].startswith("废机油产生量 = 1.0") for x in r["root_causes"])


def test_injection_regression(hn_ledger):
    from ecoaudit.reason.inject import run
    s = run(hn_ledger, trials_per_claim=1, seed=1)["summary"]["all"]
    assert s["detected"] > 50
    assert s["ours_top3"] >= 0.7 and s["ours_top1"] > s["symptom_top1"]
