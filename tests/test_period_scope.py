"""跨项目阶段、废物归属和干湿口径的独立回归测试。"""
import pytest

from ecoaudit.checks.cross_chapter import check_hazwaste_cross
from ecoaudit.candidates import candidates
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.reconcile import reconcile, review_balance
from ecoaudit.supplement import supplement


def _check(body, value=4.95, title="本项目危险废物汇总", table_page=10):
    idx = AssetIndex("CASE", "example", table_page)
    for i, (page, line) in enumerate(body):
        idx.add(Asset(f"CASE_P{page:03}_TXT_L{i:03}", page, "TXT", line, []))
    for i, text in enumerate(("名称 危废类别 代码 产生量（t/a）", f"1 漆渣 HW12 900-252-12 {value} 喷漆"), 1):
        idx.add(Asset(f"CASE_P{table_page:03}_TBL4-1_R{i:02}", table_page,
                      "TBL", text, [], "4-1", title, i))
    return check_hazwaste_cross(idx, "CASE", {})


@pytest.mark.parametrize("rows", [
    [(1, "漆渣产生量为0.765t/a。")],
    [(9, "原项目漆渣产生量为0.765t/a。")],
    [(8, "现有工程污染源"), (9, "漆渣产生量为0.765t/a。")],
    [(8, "本项目漆渣、废包装桶产生量为0.4t/a。")],
    [(8, "本项目干漆渣产生量约1.98t/a，预计漆渣产生量为4.95t/a。")],
    [(8, "漆渣（不含水）产生量约7t/a。")],
    [(8, "原项目废包装桶产生量为0.4t/a、漆渣产生量为0.765t/a。"),
     (9, "本项目漆渣产生量为4.95t/a。")],
    [(8, "本项目甲车间漆渣产生量为1t/a。乙车间漆渣产生量为2t/a。")],
])
def test_ambiguous_or_noncomparable_quantities(rows):
    assert not _check(rows)


def test_real_mismatch_retains_only_current_period_evidence():
    alerts = _check([(8, "迁建前漆渣产生量为0.7t/a。"), (9, "迁建后漆渣年产生量为5500kg。")])
    assert len(alerts) == 1
    assert "5.5 t/a" in alerts[0]["conclusion"] and "4.95 t/a" in alerts[0]["conclusion"]
    assert {e["page"] for e in alerts[0]["traceable_evidence"]} == {9, 10}


def test_historical_table_excluded():
    assert not _check([(9, "本项目漆渣产生量约1.98t/a。")], title="原有项目危险废物汇总")


def _carbon(first, rest, headings):
    idx = AssetIndex("YEAR", "annual.pdf", 1)

    def add(text):
        aid = f"YEAR_P001_TXT_L{len(idx.assets) + 1:03d}"
        idx.add(Asset(aid, 1, "TXT", text, []))
        return aid

    add("项目名称：青竹涂装项目")
    selection = dict(facility="DA001", basis="total", sets=1, confirmed=True,
                     confirmation="复核人已勾选同一范围。")
    ids = []
    for key, label, number, unit in [
        ("fill", "整套装填量为", "300", "kg"),
        ("cycles", "每年更换", "4", "次"),
        ("removed", "年吸附量为", "0.5274", "t/a"),
        ("waste", "废活性炭产生量为", "1.7274", "t/a"),
    ]:
        scope = first if key == "fill" else rest
        if headings and key in ("fill", "cycles"):
            add(scope)
        quote = label + number + unit
        aid = add(("" if headings else scope) + " DA001 " + quote + "。")
        ids.append(aid)
        selection[key] = dict(asset_ids=[aid], quote=quote, value=number, unit=unit)
    return idx, ids, selection


@pytest.mark.parametrize("headings", [False, True])
@pytest.mark.parametrize("first,rest", [
    ("2022年现有工程", "2025年扩建工程"),
    ("2022年", "2025年"),
    ("现有工程", "扩建工程"),
    ("一期工程", "二期工程"),
])
def test_identical_outlet_and_exact_arithmetic_cannot_override_period(first, rest, headings):
    idx, ids, sel = _carbon(first, rest, headings)
    with pytest.raises(ValueError, match="年份|建设分期"):
        supplement(idx, sel)
    with pytest.raises(ValueError, match="年份|建设分期"):
        review_balance(idx, *ids)


def test_evidence_and_candidates_keep_heading_even_when_short_quote_omits_it():
    idx, ids, sel = _carbon("2025年扩建工程", "2025年扩建工程", True)
    result = supplement(idx, sel)
    assert result["status"] == review_balance(idx, *ids)["status"] == "consistent"
    assert result["evidence"][0]["source_parts"][0]["quote"] == "2025年扩建工程"
    fill = next(r for r in candidates(idx) if r["field"] == "fill")
    assert fill["text"].startswith("2025年扩建工程\n")
    assert fill["asset_ids"] == [ids[0]]


def test_non_heading_date_does_not_move_a_measurement_to_an_earlier_year():
    idx, ids, sel = _carbon("技术资料编制于2022年。", "2025年扩建工程", True)
    assert supplement(idx, sel)["status"] == review_balance(idx, *ids)["status"] == "consistent"


def test_cross_document_headings_are_checked_before_reporting_agreement():
    idx, _, _ = _carbon("2022年现有工程", "2022年现有工程", True)
    other = AssetIndex("SPEC", "spec.pdf", 1)
    for i, text in enumerate(["项目名称：青竹涂装项目", "2025年扩建工程", "DA001 装填量为300kg。"]):
        other.add(Asset(f"SPEC_P001_TXT_L{i:03d}", 1, "TXT", text, []))
    result = reconcile([idx, other], "DA001")
    assert result["status"] == "insufficient" and "年份" in result["reason"]
