"""Synthetic variants; tests do not require access to the external H originals."""
import pytest

from ecoaudit.intake_identity import identify
from ecoaudit.intake_changes import changes
from ecoaudit.intake_prose import prose
from ecoaudit.intake_wide import context_role, wide
from ecoaudit.parser.assets import Asset, AssetIndex
from scripts.phase2_h_regression import fingerprint, grounded


def report(*lines):
    return AssetIndex("X", "do-not-infer-from-title.pdf", 14,
                      [Asset(f"X_P001_TXT_L{i:03}", 1, "TXT", s, []) for i, s in enumerate(lines, 1)])


def cell(idx, page, table, r, c, text, shift=0):
    x = 40*c + shift
    idx.add(Asset(f"X_P{page:03}_TBL{table}_R{r:02}C{c}", page, "CELL", text,
                  [x, 10*r, x+40, 10*r+10], table, row=r, col=c))


def test_quarterly_is_a_derived_frequency_not_an_explicit_days_count():
    data = report("项目一级活性炭箱设置活性炭装载量为0.9t，则二级活性炭箱设置活",
                  "性炭装载量为1.8t，拟每季度更换一次，合计活性炭使用量为7.2t/a。",
                  "废活性炭产生量=使用量+吸附量，即7.2+0.3=7.5t/a。")
    facts = prose(data, "eia")
    assert {(a["field"], a["value"]) for a in facts} == {
        ("fill_kg", 900), ("fill_kg", 1800), ("times_per_year", 4),
        ("annual_kg", 7200), ("waste_kg_y", 7500)}
    f = next(a for a in facts if a["field"] == "times_per_year")
    assert f["derived"] and "季度" in f["scope"]
    f = next(a for a in facts if a["value"] == 1800)
    assert len(f["ids"]) == 2 and "范围待核" in f["scope"]


def test_selected_day_count_and_reported_formula_result_are_distinct_claims():
    data = report("本项目活性炭吸附装置总填充量 m", "为2400kg，更换周期为150天，本环评取120天。",
                  "废活性炭产生量（含吸附的有机废气）为2.4×3+0.6≈7.8t/a。")
    assert {(f["field"], f["value"], f["scope"]) for f in prose(data, "eia")} == {
        ("fill_kg", 2400, "合计"), ("cycle_days", 120, "采用值"), ("waste_kg_y", 7800, "年产生量")}


def test_no_cross_page_or_cross_modality_stitch():
    data = report("活性炭装填量为", "2t。")
    data.assets[1].page = 2
    assert not prose(data, "eia")
    data.assets[1].page = 1
    data.assets[1].kind = "OCR"
    assert not prose(data, "eia")


def test_acceptance_quote_is_not_observed_operation():
    data = report("根据设计方案，按设计活性炭填充量为2000kg。")
    assert prose(data, "acceptance")[0]["role"] == "转引设计"


@pytest.mark.parametrize("line", [
    "每两年更换4次活性炭。", "活性炭每年更换3次过滤棉。", "原有项目活性炭总装填量3t。",
    "活性炭每季度更换一次喷淋水。", "废活性炭每年产生，废抹布产生量2t/a。",
    "活性炭装填量1吨至3吨。", "活性炭装填量3t/a。", "活性炭更换周期不超过90天。",
    "活性炭装填量为2t 活性炭装填量为3t", "活性炭总填充量不低于1000公斤。",
    "活性炭更换周期为90天（上限）。", "活性炭年更换4次不能满足要求。",
    "TA001与TA002活性炭装填量为2吨。", "更换活性炭，催化剂装填量为8kg。",
])
def test_no_unsupported_claims(line):
    assert not prose(report(line), "eia")


def test_parallel_process_columns_keep_identical_values_apart():
    data = report()
    for r, row in enumerate([["项目", "烘干废气", "涂胶废气"],
                             ["活性炭装填量（吨）", "0.7", "0.7"],
                             ["更换频次", "2次/年", "4次/年"]], 1):
        for c, s in enumerate(row, 1):
            cell(data, 6, "a", r, c, s)
    facts = wide(data, "eia")
    assert {(a["value"], a["scope"]) for a in facts} == {
        (700, "烘干废气"), (700, "涂胶废气"), (2, "烘干废气"), (4, "涂胶废气")}
    for a in facts:
        label, _, value = [data.get(k) for k in a["ids"]]
        assert label.col == value.col


@pytest.mark.parametrize("number,shift,table,valid", [
    ("4", .3, "p6-1", True), ("1", 0, "p6-1", False), ("4", 12, "p6-1", False),
    ("4", 0, "4-2", False)])
def test_continuation_requires_sequence_geometry_and_no_new_title(number, shift, table, valid):
    data = report()
    for c, t in enumerate(["序号", "废物名称", "产生量（吨/年）"], 1):
        cell(data, 5, "4-1", 1, c, t)
    cell(data, 5, "4-1", 4, 1, "3")
    for c, t in enumerate([number, "废活性炭", "0.28"], 1):
        cell(data, 6, table, 1, c, t, shift if c == 3 else 0)
    rows = wide(data, "acceptance")
    assert bool(rows) == valid
    if rows:
        assert rows[0]["value"] == 280 and rows[0]["page"] == 6
        assert {data.get(i).page for i in rows[0]["ids"]} == {5, 6}


def test_park_prior_works_and_mixed_columns_for_review():
    data = report("现有工程 本项目 变化量", "废活性炭 0.2t/a 0.7t/a +0.5t/a")
    f = dict(field="waste_kg_y", role="环评设计", ids=[data.assets[-1].asset_id], page=1)
    assert context_role(data, f) == ("多列口径待核", [data.assets[0].asset_id])
    data.add(Asset("caption", 2, "TBL", "原有项目固废清单", [], "2-3", row=0))
    cell(data, 2, "2-3", 1, 1, "产生量(t/a)")
    cell(data, 2, "2-3", 2, 1, "2")
    f.update(page=2, ids=[a.asset_id for a in data.assets[-2:]])
    assert context_role(data, f) == ("原有工程", ["caption"])


def test_date_is_not_an_approval_year_and_contractor_is_not_owner():
    data = report("海岚自动化有限公司", "制造车间扩建项目竣工环境保护验收意见",
                  "2025年9月1日组织本次验收。", "建设单位于2020年委托北方环境有限公司",
                  "项目于2020年取得批复。")
    info = identify(data)
    assert info["company"] == "海岚自动化有限公司"
    assert info["year"] == 2025
    assert identify(report("项目于2020年取得批复。"))["year"] is None
    assert identify(report("编制日期：二〇二四年十二月"))["year"] == 2024


def test_approval_dates_do_not_override_an_explicit_eia_title():
    data = report("星雨工业有限公司机床制造项目环境影响补充分析报告",
                  "根据本项目2016年第一阶段竣工环境保护验收监测报告，相关事项见下文。")
    info = identify(data)
    assert info["stage"] == "eia" and info["year"] is None


def test_ocr_name_and_phase_need_native_confirmation():
    data = report()
    data.add(Asset("X_P001_OCR_L001", 1, "TXT", "项目名称：白云检测园一期扩建项目", []))
    data.add(Asset("X_P001_OCR_L002", 1, "TXT", "建设单位（盖章）：白云检测股份有限公", []))
    data.add(Asset("X_P002_OCR_L001", 2, "TXT", "项目名称：白云检测园二期扩建项目", []))
    assert not identify(data)["company"]
    data.add(Asset("printed", 11, "ROW", "建设项目名称 白云检测园二期扩建项目", []))
    data.add(Asset("owner", 13, "TXT", "白云检测股份有限公司（以下简称本公司）", []))
    result = identify(data)
    assert result["phase"] == "二期" and result["company"] == "白云检测股份有限公司"
    assert {"printed", "owner"} <= set(result["identity_ids"])
    assert len(result["titles"]) == 2


def test_h_scoring_checks_coordinates_and_unit_not_just_number():
    idx = report("活性炭装填量为123kg。", "同页其他位置。")
    ref = ("fill_kg", 123, ("001_TXT_L001",))
    fact = dict(field="fill_kg", page=1, value=123, unit="kg", ids=[idx.assets[0].asset_id])
    assert grounded(idx, fact, ref)
    for errors in [dict(page=2), dict(unit="t"), dict(ids=["bad"]),
                   dict(ids=[idx.assets[-1].asset_id]), dict(field="waste_kg_y")]:
        assert not grounded(idx, {**fact, **errors}, ref)
    assert fingerprint("海陆公司", "海陆公司二期项目") == fingerprint("海陆公司", "二期项目")
    assert fingerprint("甲公司", "二期项目") != fingerprint("乙公司", "二期项目")


def statements(eia, acceptance):
    right = report(acceptance)
    right.project_code = "Y"
    return changes(report(eia), right)


def test_phase_counts_are_not_site_totals_or_room_numbers():
    left = "第三阶段验收内容为2间试车试验室。全厂设有4间试车试验室。"
    assert not statements(left, "第三阶段，验收范围为试车试验室2号。")
    assert not statements(left, "第二阶段，验收范围为试车试验室2间。")
    rows = statements(left, "第三阶段，验收范围为试车试验室2间。")
    assert [(r["before"], r["after"], r["unit"]) for r in rows] == [(2, 2, "间")]
    assert "全厂" in rows[0]["note"]


def test_written_changes_keep_direction_and_model_separate():
    left = "原环评中评价的3台空压机（型号：VR-3），上述设备本次均不再建设。较原环评新增1台空压机（型号：VR-4）。"
    right = "较环评减少3台空压机（型号：VR-3）；较环评增加1台空压机（型号：VR-4）。"
    rows = statements(left, right)
    assert [(r["before"], r["after"]) for r in rows] == [(3, 3), (1, 1)]
    assert "减少项" in rows[0]["name"] and "新增项" in rows[1]["name"]
    assert not statements(left, right.replace("VR-", "AB-"))
    assert not statements(left, right.replace("台", "套"))
    assert not statements(left, right + right)
