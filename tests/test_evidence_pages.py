"""Ensure human review can follow an annual amount and a controlled PDF page break."""
import pytest

from ecoaudit.parser.assets import AssetIndex, Asset
from ecoaudit.candidates import candidates
from ecoaudit.supplement import supplement


def fixture():
    idx = AssetIndex("G", "sample.pdf", 2)
    for i, (page, y, text) in enumerate([
        (1, 690, "废气治理装置最少填装量为4t。"),
        (1, 716, "更换计划为每年更换4次。"),
        (1, 750, "活性炭年吸附有机废气约为2.27t，则项目废活性炭产生量"),
        (1, 790, "1"),
        (2, 42, "示例项目环境影响报告表"),
        (2, 68, "约18.27t/a。"),
    ], 1):
        idx.add(Asset(f"G_P{page:03d}_TXT_L{i}", page, "TXT", text, [30, y, 370, y+12]))
    return idx


def test_cross_page_review_requires_both_real_lines():
    idx = fixture()
    options = candidates(idx, page=1)
    selected = {row["field"]: {k:row[k] for k in ("asset_ids","quote","value","unit")}
                for row in options if row["selectable"]}
    assert selected["waste"]["asset_ids"] == ["G_P001_TXT_L3","G_P002_TXT_L6"]
    assert selected["removed"]["unit"] == "t"
    selected.update(confirmed=True, confirmation="按整套和年整批报废试算", facility="同一组装置", sets=1, basis="total")
    result = supplement(idx, selected)
    assert result["expected_kg"] == result["reported_kg"] == 18270
    assert next(e for e in result["evidence"] if e["field"] == "waste")["pages"] == [1,2]
    idx.assets[3].text = "另一个装置"
    with pytest.raises(ValueError):
        supplement(idx, selected)


@pytest.mark.parametrize("offset,text", [(3, "另一项目"), (4,"新增工序"), (5,"需另查，约18.27t/a。"),
                                          (5,"约18.27t/月。"), (5,"约18.27t/a至22t/a。")])
def test_never_skip_substantive_content(offset, text):
    idx = fixture()
    idx.assets[offset].text = text
    assert not any(r["field"] == "waste" and r["selectable"] for r in candidates(idx))


@pytest.mark.parametrize("line", ["吸附量约为2.27t。", "活性炭月吸附量为2.27t。", "活性炭年吸附有机废气约为2.27t/月。"])
def test_year_must_be_explicit(line):
    idx = fixture()
    idx.assets[2].text = line
    assert not any(r["field"] == "removed" and r["selectable"] for r in candidates(idx))


@pytest.mark.parametrize("bottom,accepted", [(680, True), (775, False), (None, False)])
def test_cross_page_uses_physical_layout_for_late_indexed_tables(bottom, accepted):
    idx = fixture()
    box = [30, 600, 370, bottom] if bottom else []
    table = Asset("G_P001_TBL4-1_R1", 1, "ROW", "其他物料 2t/a", box)
    idx = AssetIndex("G", "sample.pdf", 2, idx.assets[:4] + [table] + idx.assets[4:])
    usable = [r for r in candidates(idx, page=1) if r["field"] == "waste" and r["selectable"]]
    assert bool(usable) == accepted
    if accepted:
        assert usable[0]["pages"] == [1, 2]
        assert usable[0]["asset_ids"] == ["G_P001_TXT_L3", "G_P002_TXT_L6"]
