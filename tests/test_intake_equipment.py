"""Synthetic fixtures for the intake stage. No original reports are required."""
import copy

import pytest

from ecoaudit.intake_equipment import inventory
from ecoaudit.parser.assets import Asset, AssetIndex


def _add(idx, page, table, rows, top, *, shift=0):
    for r, values in enumerate(rows, 1):
        for c, value in enumerate(values, 1):
            x, y = c * 55 + shift, top + 16 * r
            idx.add(Asset(f"{idx.project_code}_{page}_{table}_{r}_{c}", page, "CELL", str(value),
                          [x, y, x + 55, y + 16], table=table, row=r, col=c))


def _doc(code, title, headers, *values):
    d = AssetIndex(code, code + ".pdf", 9, source_sha256=code * 64)
    d.add(Asset(f"{code}_CAP", 4, "TBL", "表1-2 " + title, [], "1-2", title))
    _add(d, 4, "1-2", [headers, *values], 658)
    return d


def _eia(count=5, model="A37", caption="生产设施表"):
    return _doc("a", caption, ["生产设施", "数量", "设施参数"], ["折弯机", count, model])


def _spec(design=5, actual=2, model="A37", design_head="环评数量（台）", remark="3台尚未安装"):
    d = _doc("b", "设备清单", ["设备名称", "设备型号", design_head, "实际配备（台）", "备注"],
             ["折弯机", model, design, actual, remark])
    d.add(Asset("b_title", 1, "TXT", "机电生产项目（先行）竣工验收报告", []))
    return d


def test_explicit_quoted_eia_count_and_unit_are_traceable_without_mutation():
    eia, spec = _eia(), _spec()
    originals = copy.deepcopy((eia.assets, spec.assets))
    row, = inventory(eia, spec)
    assert (eia.assets, spec.assets) == originals
    assert set(row) == {"name", "before", "after", "unit", "left_ids", "right_ids", "note"}
    assert (row["name"], row["before"], row["after"], row["unit"]) == ("折弯机", 5, 2, "台")
    assert "先行" in row["note"] and "交叉核对" in row["note"] and "不符" not in row["note"]
    assert {"折弯机", "数量", "5", "设施参数", "A37"} <= {eia.get(a).text for a in row["left_ids"]}
    assert {"环评数量（台）", "5", "实际配备（台）", "2", "A37", "3台尚未安装"} <= {
        spec.get(a).text for a in row["right_ids"]}
    assert "b_title" in row["right_ids"]


@pytest.mark.parametrize("eia, spec", [
    (_eia(), _spec(design=8)),
    (_eia(), _spec(design="/")),
    (_eia(count="/"), _spec()),
    (_eia(), _spec(actual="/")),
    (_eia(), _spec(model="A38")),
    (_eia(), _spec(design_head="环评数量")),
    (_eia(), _spec(design_head="设计数量（台）")),
    (_eia(), _spec(design_head="环评数量（套）")),
    (_eia(), _spec(design="5套")),
    (_eia(count="5套"), _spec()),
    (_eia(count="5台", caption="生产设施表 单位：套"), _spec()),
    (_eia(caption="设备运行时间表"), _spec()),
])
def test_reject_ambiguous_rows_no_fallback_to_matching_numbers(eia, spec):
    assert inventory(eia, spec) == []


def test_preserve_remark_conflict_and_explicit_zero():
    spec = _spec(actual=0, remark="4台暂未上")
    row, = inventory(_eia(), spec)
    assert row["after"] == 0 and "4台" in row["note"] and "不符" in row["note"]
    assert any(spec.get(a).text == "4台暂未上" for a in row["right_ids"])


def test_only_use_approved_quantity_column_and_preserve_name_qualifiers():
    plan = _doc("a", "主要生产设备 单位：台",
                ["序号", "设备名称", "环评审批数量", "现有实际数量", "本项目数量", "技改后全厂数量"],
                [1, "研磨机（细磨）", 19, 2, 4, 6], [2, "研磨机（粗磨）", 18, 9, 3, 12])
    spec = _doc("b", "主要设备", ["名称", "实际设备数量（台）"], ["研磨机(细磨)", 3], ["研磨机", 2])
    row, = inventory(plan, spec)
    assert row["name"] == "研磨机（细磨）" and row["before"] == 6 and row["after"] == 3
    assert "a_CAP" in row["left_ids"] and "a_4_1-2_2_6" in row["left_ids"]
    assert "交叉核对" not in row["note"] and "先行" not in row["note"]


@pytest.mark.parametrize("serial, shift, expected", [(2, 0, 2), (1, 0, 1), (2, 9, 1)])
def test_caption_unit_continuation_requires_serial_and_layout(serial, shift, expected):
    eia = _doc("a", "生产设备 单位：台", ["序号", "设备名称", "数量"], [1, "磨床", 7])
    _add(eia, 5, "p5-1", [[serial, "铣床", 9], ["①：设备分批安装。"]], 32, shift=shift)
    spec = _doc("b", "主要设备", ["设备名称", "实际数量（台）"], ["磨床", 6], ["铣床", 5])
    rows = inventory(eia, spec)
    assert len(rows) == expected
    if expected == 2:
        assert (rows[1]["before"], rows[1]["after"]) == (9, 5)
        assert {"a_4_1-2_1_3", "a_CAP", "a_5_p5-1_1_3"} <= set(rows[1]["left_ids"])


def test_duplicate_name_and_reused_document_cannot_establish_a_match():
    eia, spec = _eia(), _spec()
    spec.source_sha256 = eia.source_sha256
    assert inventory(eia, spec) == []
    dup = _doc("a", "生产设施", ["设备名称", "数量"], ["折弯机", 5], ["折弯机", 3])
    assert inventory(dup, _spec()) == []
