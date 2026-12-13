"""Synthetic cross-page schedules, including shifted PDF cell indices."""
import pytest

from ecoaudit.equipment_pages import paged_inventory
from ecoaudit.parser.assets import Asset, AssetIndex


def _row(idx, page, y, table, r, values, shift=0):
    for c, value in enumerate(values, 1):
        if value is None:
            continue
        idx.add(Asset(f"{table}_{r}_{c}", page, "CELL", str(value),
                      [100*c, y, 100*c+100, y+20], table=table, row=r, col=c+shift))


def _acceptance():
    idx = AssetIndex("B", "b.pdf", 12)
    idx.add(Asset("B_CAP", 7, "TBL", "表1-8 项目主要设备清单", [100, 648, 420, 668], table="B"))
    _row(idx, 7, 670, "B", 1, ["序号", "设备名称", "规格型号", "设计数量（台）", "实建数量（台）"])
    _row(idx, 7, 690, "B", 2, [1, "烘箱", "TB", 4, 0])
    _row(idx, 8, 75, "p8-9", 1, [2, "冲床", "/", 1, 4], shift=2)
    _row(idx, 8, 95, "p8-9", 2, [3, "烘干机", "Z", 5, 5], shift=2)
    return idx


def _eia():
    idx = AssetIndex("A", "a.pdf", 12)
    idx.add(Asset("A_CAP", 3, "TBL", "表1-9 主要生产设备表 单位：台",
                  [150, 590, 450, 610], table="A"))
    _row(idx, 3, 612, "A", 1, ["设备名称", "型号", "原项目", "技改后", "增减量"])
    _row(idx, 4, 90, "p4", 1, ["烘箱", "U", 3, 2, -1])
    idx.add(Asset("total", 5, "TXT", "技改后全厂设备清单汇总", [200, 640, 410, 660]))
    idx.add(Asset("line1", 5, "TXT", "1 烘箱 Z、 4 6 +2", [80, 670, 590, 680]))
    _row(idx, 5, 665, "p5", 1, ["烘箱", "Z、", 4, 6, "+2"])
    _row(idx, 6, 72, "p6", 1, [None, "T", None, None, None], shift=1)
    idx.add(Asset("line2", 6, "TXT", "2 冲床 / 3 0 -3", [80, 98, 590, 108]))
    _row(idx, 6, 92, "p6", 2, ["冲床", "/", 3, 0, -3], shift=1)
    return idx


def test_as_built_keeps_zeros_design_and_original_ids():
    idx = _acceptance()
    rows = paged_inventory(idx, True)
    assert [(r["name"], r["value"], r["design"]) for r in rows] == [
        ("烘箱", 0, 4), ("冲床", 4, 1), ("烘干机", 5, 5)]
    assert rows[1]["quantity_id"] == "p8-9_1_5"
    assert rows[1]["table"] == "B" and rows[1]["source_table"] == "p8-9"
    assert all(idx.exists(i) for row in rows for i in row["ids"])
    assert not paged_inventory(idx, False)


def test_total_section_excludes_prior_subtotals_and_retains_wrapped_model():
    idx = _eia()
    first, second = paged_inventory(idx, False)
    assert first["value"] == 6 and first["model"] == "Z、T"
    assert {"total", "line1", "p6_1_2", "A_1_4"} <= set(first["ids"])
    assert first["scope"]["existing"] == 4 and first["scope"]["increment"] == 2
    assert second["value"] == 0 and second["quantity_id"] == "p6_2_4"
    assert second["scope"]["increment_id"] == "p6_2_5"
    assert not paged_inventory(idx, True)


@pytest.mark.parametrize("aid,text", [
    ("B_1_5", "环评数量（台）"), ("B_1_4", "设计数量（套）"),
    ("p8-9_1_1", "1"), ("p8-9_2_1", "5"), ("p8-9_2_5", "若干"),
    ("p8-9_1_5", "3套"), ("B_CAP", "表1-8 监测设备清单"),
])
def test_invalid_continuation_does_not_return_first_page_only(aid, text):
    idx = _acceptance()
    idx.get(aid).text = text
    assert paged_inventory(idx, True) == []


@pytest.mark.parametrize("aid,text", [
    ("total", "扩建后全厂设备清单汇总"), ("total", "车间设备清单汇总"),
    ("line2", "7 冲床 / 3 0 -3"), ("p6_2_5", "+3"),
    ("A_CAP", "主要设备表"), ("p5_1_2", "Z"),
])
def test_invalid_phase_serial_delta_unit_or_model(aid, text):
    idx = _eia()
    idx.get(aid).text = text
    assert paged_inventory(idx, False) == []


def test_misaligned_columns_and_intervening_captions_break_the_chain():
    idx = _acceptance()
    idx.get("p8-9_1_5").bbox[0] += 15
    assert not paged_inventory(idx, True)
    idx = _eia()
    idx.add(Asset("other_CAP", 4, "TBL", "表5-8 原辅材料", [120, 130, 500, 150]))
    assert not paged_inventory(idx, False)
