"""合成输入只用于核查逻辑回归，无网络、模型或外部报告依赖。"""
import pytest

from ecoaudit.calc.carbon import CarbonScenario, audit_activated_carbon
from ecoaudit.checks import carbon_audit, cross_chapter
from ecoaudit.checks.common import calc_text
from ecoaudit.extract.carbon import _value_in_text
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.tracer import verify_finding


def document(text=(), rows=(), table="3.1-1", title=""):
    idx = AssetIndex("EX", "synthetic", 2)
    for i, line in enumerate(text):
        idx.add(Asset(f"EX_P001_TXT_L{i:03d}", 1, "TXT", line, []))
    for i, line in enumerate(rows, 1):
        idx.add(Asset(f"EX_P002_TBL{table}_R{i:02d}", 2, "TBL", line, [], table, title, i))
    return idx


def powder(s=0.15, n=12, amount=0.117):
    return document([
        f"单位重量活性炭吸附 {s} 吨废气。塑粉固化需要被吸附的有机废气量为{amount} t/a。",
        f"本项目设置2个活性炭箱，每个活性炭箱一次性装填活性炭按400 kg计，一年更换{n}次。"
    ], ["喷塑 固化 非甲烷总烃 32000 0.13 0.13 4.05 90% 二级活性炭 90% 是 非甲烷总烃 32000 0.01 0.01 0.41 DA007 1000"])


def test_no_template_verdict_after_inputs_change():
    finding, info = cross_chapter.check_powder_carbon(powder(), "EX")
    assert finding is None and info["review_reasons"] == []
    assert info["inputs"]["s_report"] == 0.15 and info["inputs"]["n"] == 12
    assert info["inputs"]["m_fill_kg"] == 800
    assert info["inputs"]["hours"] == 1000


@pytest.mark.parametrize(("s", "n", "reason", "absent"), [
    (0.3, 12, "吸附比例", "平均间隔"),
    (0.15, 1, "平均间隔", "高于知识库参考值")
])
def test_ratio_and_frequency_are_independent(s, n, reason, absent):
    idx = powder(s, n)
    finding, _ = cross_chapter.check_powder_carbon(idx, "EX")
    assert reason in finding["conclusion"] and absent not in finding["conclusion"]
    assert verify_finding(finding, idx)[0]


@pytest.mark.parametrize(("text", "mismatch"), [
    ("每年产生约 1 吨。", True), ("产生量约为 1 t/a。", True),
    ("年产生量约为 1000 kg。", True), ("产生量为 2000 kg/a。", False),
    ("每日产生量为 1 t/d。", False), ("产生量约为 1 吨。", False)
])
def test_waste_quantity_handles_units_and_periods(text, mismatch):
    idx = document(["1）废润滑油：" + text], ["名称 废物类别 废物代码 产生量（t/a）",
                    "6 废润滑油 危险废物 HW08 900-217-08 2 设备维修"], title="固体废物源强")
    routing = {"core": [{"num": "3", "title": "工程分析", "page_start": 1, "page_end": 2}]}
    alerts = cross_chapter.check_hazwaste_cross(idx, "EX", routing)
    assert bool(alerts) == mismatch
    if alerts:
        assert verify_finding(alerts[0], idx)[0]
        assert "1 t/a" in alerts[0]["conclusion"] and "2 t/a" in alerts[0]["conclusion"]


def test_missing_flow_does_not_invent_period_or_corroboration():
    idx = document(["本项目采用蜂窝活性炭，整套装填量为1080kg。",
                    "活性炭3个月更换一次。", "s—动态吸附量，取15%", "活性炭吸附量为0.5274t/a。"],
                    ["一次装填量（kg） 300"], title="活性炭吸附装置技术参数")
    result = carbon_audit.run(idx)
    f = result["finding"]
    assert verify_finding(f, idx)[0]
    assert {x["value"] for x in result["conflicts"]["m_fill_kg"]} == {1080.0, 300.0}
    assert "648 kg" in f["conclusion"] and "180 kg" in f["conclusion"]
    assert "风险表" not in f["conclusion"] and "None" not in f["conclusion"] + calc_text(f["calculation_trace"])


def test_filter_is_not_carbon_and_waste_is_checked():
    idx = document(["过滤棉装填量约为50kg，每月更换一次。",
                    "活性炭吸附能力按照 1g 活性炭吸附有机物约 0.15g 设计。",
                    "活性炭对有机废气的吸附量为1.292t/a。",
                    "活性炭每3个月更换一次，单次装填量为2.8t。",
                    "废活性炭产生量为12.492t/a。"])
    result = carbon_audit.run(idx)
    assert result["status"] == "ok" and result["finding"] is None
    assert len(result["consistency_checks"]) == 2
    assert all(check["pass"] for check in result["consistency_checks"])
    assert result["scenarios"][0]["waste_expected_kg"] == 12492
    idx.assets[-1].text = "废活性炭产生量为1.2t/a。"
    result = carbon_audit.run(idx)
    assert result["finding"] and not result["consistency_checks"][-1]["pass"]


def test_ambiguous_frequency_without_ratio_keeps_both_scenarios():
    idx = document(["活性炭箱装填量为250kg。", "活性炭装置每季度更换一次。",
                    "活性炭每年需更换3次。", "活性炭废气吸附量为0.235t/a。",
                    "废活性炭产生量为1.235t/a。"])
    result = carbon_audit.run(idx)
    assert result["status"] == "insufficient"
    assert {x["waste_expected_kg"] for x in result["finding"]["calculation_trace"]["scenarios"]} == {985, 1235}
    assert "首装" in result["finding"]["conclusion"]


def test_cycle_uses_actual_operating_days():
    args = dict(label="test", m_fill_kg=100, s=0.1, s_source="test", n_per_a=1,
                R_kg_per_a=5, c_mg_m3=10, Q_m3_h=1000, t_h_d=10)
    assert audit_activated_carbon(CarbonScenario(**args)).cycle_meets_claimed is None
    assert audit_activated_carbon(CarbonScenario(**args, operating_days_per_a=200)).cycle_meets_claimed is False
    assert audit_activated_carbon(CarbonScenario(**args, operating_days_per_a=80)).cycle_meets_claimed is True


def test_guard_against_fabricated_unit_conversions():
    assert not _value_in_text("m_fill_kg", 0.3, "活性炭装填量300 kg")
    assert not _value_in_text("s", 15, "动态吸附量15%")
    assert _value_in_text("m_fill_kg", 300, "活性炭装填量0.3 t")
    assert _value_in_text("s", 0.15, "动态吸附量15%")


def test_merged_paint_rows_and_missing_values():
    idx = document([], ["投入 漆料 120 100 10 10", "输出 有组织排放 20 10 /",
                        "产品附着量 80 / /", "水 / / 10", "合计 100 10 10"], title="漆料平衡")
    assert cross_chapter.check_paint_balance(idx)["pass"]
    idx.assets[0].text = "投入 漆料 120 / 10 10"
    assert cross_chapter.check_paint_balance(idx) is None


def test_do_not_merge_parameters_across_explicit_outlets():
    idx = document(["DA001 活性炭箱装填量为250kg。", "DA002 活性炭每季度更换一次。",
                    "DA002 活性炭吸附量为0.235t/a。", "DA001 活性炭吸附比例15%。"])
    result = carbon_audit.run(idx)
    assert result["status"] == "insufficient"
    assert "分设施" in result["missing"][0]
    assert result["finding"] is None
