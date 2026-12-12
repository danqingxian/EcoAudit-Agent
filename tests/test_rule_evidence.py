"""独立于真实项目数据的反例、证据归属、审批及回滚回归测试。"""
from copy import deepcopy

import pytest

from ecoaudit.evolve import rules as R
from ecoaudit.evolve.demo import demo
from ecoaudit.parser.assets import Asset, AssetIndex

PROBLEM = "报告中未结合表调剂的组分（含有三聚磷酸钠）分析表调废水水质，遗漏表调废水特征因子TP的识别与分析。"
SOURCE = {"id": "R-DEMO-01", "title": "合成通报", "item": 1, "quote": PROBLEM, "project": "甲项目"}
MATERIAL = "原料表：表调剂组分含三聚磷酸钠。"
WATER = "表调废水污染物：COD、氨氮"


def report(name="甲", *body, code=None):
    rows = ["建设项目环境影响报告表", f"项目名称：{name}项目", *body]
    return AssetIndex(code or name, "report.txt", 1,
                      [Asset(f"{name}_{i}", 1, "TXT", t, []) for i, t in enumerate(rows)])


@pytest.fixture
def hyps():
    return R.propose_hypotheses(PROBLEM, SOURCE)


def test_public_notice_is_not_full_report(hyps):
    idx = report("甲", "拟批准建设项目环评信息公示表", MATERIAL, WATER)
    for h in hyps:
        assert R.run_rule(h, idx)["status"] == "UNKNOWN"
    idx.add(Asset("B", 1, "TXT", "乙项目污水排放指标：总磷。", []))
    assert R.run_rule(hyps[1], idx)["status"] == "UNKNOWN"
    assert R.run_rule(hyps[1], report("甲", MATERIAL, WATER, "项目名称：乙项目"))["status"] == "UNKNOWN"


def test_same_process_and_material_are_required(hyps):
    h1, h2 = hyps
    assert R.run_rule(h1, report("甲", MATERIAL, WATER))["status"] == "UNKNOWN"
    assert R.run_rule(h2, report("甲", "清洗剂含三聚磷酸钠", WATER))["status"] == "UNKNOWN"
    assert R.run_rule(h2, report("甲", MATERIAL, "表调废水经污水处理站处理"))["status"] == "UNKNOWN"
    assert R.run_rule(h2, report("甲", MATERIAL, WATER, "生活污水污染物：总磷"))["status"] == "VIOLATION"
    assert R.run_rule(h2, report("甲", MATERIAL + "含磷酸盐", WATER))["status"] == "VIOLATION"
    assert R.run_rule(h2, report("甲", MATERIAL, WATER + "、总磷"))["status"] == "PASS"
    assert R.run_rule(h2, report("甲", MATERIAL, WATER, WATER + "、TP"))["status"] == "UNKNOWN"
    incomplete = report("甲", MATERIAL, WATER)
    incomplete.n_pages = 2
    assert R.run_rule(h2, incomplete)["status"] == "UNKNOWN"


def test_weak_negatives_exclude_inapplicable_and_duplicates(hyps):
    h1, h2 = hyps
    positive = report("甲", MATERIAL, WATER)
    excluded = [report("乙", "无关项目"), report("丙", WATER), report("甲", MATERIAL, WATER + "、总磷", code="dup")]
    v = R.verify(hyps, positive, excluded)
    detail = v["per_rule"][h2.rule_id]
    assert detail["n_decidable"] == 0 and detail["negative_trigger_rate"] is None
    assert R.accept(v, h2.rule_id)[0] == "待验证"
    assert all(row["consistent"] is None for row in v["consistency"])
    v = R.verify(hyps, positive, excluded + [report("丁", MATERIAL, WATER + "、TP")])
    assert v["per_rule"][h2.rule_id]["n_decidable"] == 1
    assert R.accept(v, h2.rule_id)[0] == "可提交审批"
    assert R.accept(v, h1.rule_id)[0] == "待验证"
    v = R.verify(hyps, positive, excluded + [report("丁", MATERIAL, WATER)])
    assert v["per_rule"][h2.rule_id]["negative_trigger_rate"] == 1
    assert R.accept(v, h2.rule_id)[0] == "未通过"


def test_wrong_positive_or_contradiction_prevents_acceptance(hyps):
    h2 = hyps[1]
    good = report("乙", MATERIAL, WATER + "、总磷")
    v = R.verify(hyps, report("丙", MATERIAL, WATER), [good])
    assert R.accept(v, h2.rule_id)[0] == "待验证"
    other = deepcopy(h2)
    other.rule_id = "R-DEMO-01-H3"
    other.require_any = ["氨氮"]
    v = R.verify([h2, other], report("甲", MATERIAL, WATER), [good])
    assert v["consistency"][0]["consistent"] is False
    assert R.accept(v, h2.rule_id)[0] == "未通过"


def test_carbon_only_single_nonregenerating_facility():
    item = "遗漏活性炭的一次填装量、更换周期。"
    h = R.propose_hypotheses(item, dict(SOURCE, quote=item))[0]
    waste = "废活性炭年产生量为2.2t/a。"
    assert R.run_rule(h, report("甲", "采用2套活性炭吸附装置", waste))["status"] == "UNKNOWN"
    assert R.run_rule(h, report("甲", "采用1套活性炭吸附装置，蒸汽脱附再生", waste))["status"] == "UNKNOWN"
    assert R.run_rule(h, report("甲", "采用1套活性炭吸附装置", waste, "一次装填量见图"))["status"] == "UNKNOWN"


def test_carbon_demo_approval_and_rollback():
    outcome = demo()
    assert outcome["synthetic"] and outcome["positive"] == "VIOLATION" and outcome["control"] == "PASS"
    assert outcome["before"] == outcome["after_rollback"] == []
    assert "更换周期" in outcome["after_approval"][0]["reason"]
    assert outcome["version"] == ["KG_v0.1", "KG_v0.2", "KG_v0.1"]
    assert outcome["records"] == ["批准", "回滚"]
