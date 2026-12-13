"""Synthetic checks for project-level carbon evidence and document isolation."""
import pytest

from ecoaudit.carbon_compare import compare_carbon, extract
from ecoaudit.parser.assets import Asset, AssetIndex


def doc(code, *lines, title="蓝湾器材制造项目"):
    idx = AssetIndex(code, code + ".pdf", 8, source_sha256=code[0]*64)
    idx.add(Asset(code+"title", 1, "TXT", "项目名称：" + title, []))
    for i, text in enumerate(lines):
        idx.add(Asset(code+str(i), 6, "TXT", text, []))
    return idx


def field(result, key):
    return next(r for r in result["comparisons"] if r["field"] == key)


def test_wrapped_design_and_calendar_period():
    eia = doc("E", "单个箱体活性炭初装量0.6t，活性炭填装量共计为1.8吨。", "每2年对箱体活性炭进行整体更换。")
    acc = doc("S", "根据废气设计方案，活性炭约每半年更换1", "次（视工况而定），活性炭总装填质量为2200kg。")
    output = compare_carbon(eia, acc)
    item = field(output, "fill_kg")
    assert item["basis"] == "项目层面" and item["delta"] == 400
    assert item["acceptance"]["role"] == "设计估算"
    assert field(output, "cycle_days")["delta"] == -18
    assert field(output, "cycle_days")["acceptance"]["ids"] == ["S0", "S1"]
    assert any(x["scope"] == "单箱或单级" for x in output["evidence"])


@pytest.mark.parametrize("line", ["活性炭填装量3t/a。", "活性炭装填量不低于100kg。", "年活性炭装填量2t。",
    "活性炭每年更换不少于3次。", "活性炭装填量1-2t。", "活性炭装填量2t至3t。",
    "原项目活性炭装填量200kg。", "活性炭脱附装置每2个月更换一次过滤棉。",
    "废过滤棉与活性炭处理，过滤棉填装量3t。", "活性炭吸附箱每30小时脱附一次。",
    "废活性炭产生量2吨。", "活性炭饱和吸附量约20t/a。", "活性炭更换周期为2~3个月。",
    "活性炭每十五天更换一次。", "活性炭每3—6个月更换一次。", "活性炭每3个月更换12次。",
    "废活性炭委托处置，废抹布年产生量为5吨。", "未设置活性炭，设计装填量为50kg。"])
def test_wrong_basis(line):
    assert not [r for r in extract(doc("E", line), False) if r["scope"] != "下限"]


def test_do_not_link_files_with_different_facilities_or_titles():
    eia = doc("E", "DA005活性炭装填量1t。")
    acc = doc("S", "DA006活性炭装填量1200kg。")
    assert field(compare_carbon(eia, acc), "fill_kg")["delta"] is None
    assert not compare_carbon(eia, doc("S", "活性炭装填量1200kg。", title="另一个器材制造项目"))["evidence"]
    assert not compare_carbon(eia, eia)["evidence"]


def test_no_unique_match_no_guess():
    eia = doc("E", "活性炭装填量1t。", "活性炭装填量2t。")
    acc = doc("S", "活性炭装填量1200kg。")
    assert field(compare_carbon(eia, acc), "fill_kg")["status"] == "insufficient"
    assert field(compare_carbon(doc("E", "每箱活性炭装填量1t。"), acc), "fill_kg")["delta"] is None
    assert compare_carbon(eia, acc)["conflicts"][0]["field"] == "fill_kg"


@pytest.mark.parametrize("text", ["活性炭每箱总装填量为200kg。", "活性炭装填量为200kg（每箱）。",
                                  "根据环评，活性炭装填量为200kg。", "活性炭填装量不应小于0.2t。"])
def test_per_box_minimum_and_copied_values_are_never_actuals(text):
    result = compare_carbon(doc("E", "活性炭总装填量为400kg。"), doc("S", text))
    assert field(result, "fill_kg")["delta"] is None


def test_annual_rate_is_derived_not_a_second_observation():
    acc = doc("S", "废气设施中活性炭更换1次/6个月。")
    records = extract(acc, True)
    assert next(r for r in records if r.get("derived"))["value"] == 2
    assert field(compare_carbon(doc("E", "活性炭年更换2次。"), acc), "times_per_year")["delta"] is None


def test_circled_table_note_and_annual_units():
    eia = doc("E", "每年废活性炭产生量1.235吨。")
    acc = doc("S")
    for r, cells in enumerate([["名称", "环评产生量(t/a)", "预估年产生量(t/a)"], ["废活性炭", "1.235", "1.235③"]], 1):
        for c, text in enumerate(cells, 1):
            acc.add(Asset(f"S_{r}_{c}", 6, "CELL", text, [], "3-1", row=r, col=c))
    item = field(compare_carbon(eia, acc), "waste_kg_y")
    assert item["delta"] == 0 and item["acceptance"]["value"] == 1235
    assert item["acceptance"]["role"] == "折算或脚注值"


def test_times_and_periods_have_separate_bases():
    eia = doc("E", "活性炭每年更换3次。活性炭每3个月更换1次。")
    acc = doc("S", "活性炭每年更换4次。活性炭90天更换1次。活性炭500h更换1次。")
    out = compare_carbon(eia, acc)
    assert field(out, "times_per_year")["delta"] == 1
    assert field(out, "cycle_days")["delta"] is None
    assert field(out, "cycle_hours")["acceptance"]["value"] == 500


def test_waste_generation_is_not_replacement_or_independent_measurement():
    acc = doc("S", "废活性炭统计期内未产生，年产生量参照环评量。")
    for r, cells in enumerate([["危险废物名称", "环评产生量(t/a)", "满负荷年产生量(t/a)", "产废周期"],
                               ["废活性炭", "1.5", "1.5", "2个月/次"]], 1):
        for c, text in enumerate(cells, 1):
            acc.add(Asset(f"S_{r}_{c}", 6, "CELL", text, [], "4-2", row=r, col=c))
    out = compare_carbon(doc("E", "废活性炭产生量1.5t/a。活性炭每2个月更换一次。"), acc)
    assert field(out, "waste_kg_y")["delta"] is None
    assert field(out, "cycle_days")["delta"] is None
    assert any(r["role"] == "环评转引" and "S0" in r["ids"] for r in out["evidence"])


def test_mcp_pagination_keeps_comparisons(monkeypatch):
    from mcp_servers import ecoaudit_mcp as tools
    docs = {"E": doc("E", "活性炭总装填量为2吨。"), "S": doc("S", "活性炭总装填量为1500kg。")}
    monkeypatch.setattr(tools, "_index", docs.__getitem__)
    first = tools.t_compare_carbon("E", "S", limit=1)
    second = tools.t_compare_carbon("E", "S", offset=first["next_offset"], limit=1)
    assert second["next_offset"] is None and second["evidence_total"] == 2
    assert first["comparisons"] == second["comparisons"] and field(first, "fill_kg")["delta"] == -500
    assert first["evidence"] != second["evidence"]


def test_distinct_calendar_and_observed_count_evidence():
    acc = doc("S", "活性炭每3个月更换一次。另有活性炭每90天更换一次。活性炭年更换4次。")
    result = compare_carbon(doc("E", "活性炭每3个月更换一次。活性炭年更换4次。"), acc)
    assert field(result, "cycle_days")["delta"] is None
    assert field(result, "times_per_year")["delta"] == 0
    assert not field(result, "times_per_year")["acceptance"].get("derived")


def test_only_count_one_change_per_period_and_distinguish_replacement_mass():
    acc = doc("S", "活性炭更换周期为4个月1次，每次更换量为0.2t。")
    result = compare_carbon(doc("E", "活性炭装填量1吨。活性炭每半年更换一次。"), acc)
    assert field(result, "fill_kg")["delta"] is None
    assert field(result, "cycle_days")["delta"] == -2
    assert any(r["value"] == 3 and r.get("derived") for r in result["evidence"])
    assert not extract(doc("S", "活性炭更换周期为4个月2次。"), True)


def test_reference_priority_separate_material_and_multiple_quantities():
    eia = doc("E", "活性炭装填量1吨。废活性炭年产生量为1t。")
    for text in ["根据环评估算，活性炭装填量200kg。", "活性炭装填量200kg与400kg。"]:
        assert field(compare_carbon(eia, doc("S", text)), "fill_kg")["delta"] is None
    acc = doc("S", "废活性炭年产生量为1t。废滤棉年产生量参照环评量。")
    assert field(compare_carbon(eia, acc), "waste_kg_y")["delta"] == 0


def _waste_table(idx, rows, key="2-1"):
    for r, row in enumerate(rows, 1):
        for c, text in enumerate(row, 1):
            if text:
                idx.add(Asset(f"{idx.project_code}_TBL{key}_{r}_{c}", 6, "CELL", text, [], key, row=r, col=c))


def test_register_requires_solid_waste_note_and_correct_column():
    for notes, value in [(("废水排放量——万吨/年。",), None), (("工业固体废物排", "放量——万吨/年。"), 570)]:
        acc = doc("S", *notes)
        _waste_table(acc, [["登记表"], ["污染物", "本期工程产生量(4)", "本期工程实际排放量(6)"],
                           ["废活性炭", "0.000057", "0"]])
        records = extract(acc, True)
        if value is None:
            assert not records
        else:
            assert records[0]["value"] == value and {"S0", "S1"} <= set(records[0]["ids"])


def test_projection_and_register_disagree_do_not_choose():
    acc = doc("S")
    _waste_table(acc, [["名称", "环评", "实际"], [None, "年产生量(t/a)", "试车期产生量(t)", "预计达产时产生量(t/a)"],
                       ["废活性炭", "1", "0", "0.75"]])
    _waste_table(acc, [["名称", "产生量(万吨/年)"], ["废活性炭", "0.000055"]], "2-2")
    eia = doc("E")
    _waste_table(eia, [["名称", "产生量(t/a)", "产废周期"], ["废活性炭", "1", "半年"]])
    result = compare_carbon(eia, acc)
    assert field(result, "waste_kg_y")["delta"] is None
    assert {e["value"] for e in result["conflicts"][0]["evidence"]} == {750, 550}
    assert field(result, "cycle_days")["eia"] is None
    assert any(r.get("months") == 6 and r["scope"] == "产废周期" for r in result["evidence"])
