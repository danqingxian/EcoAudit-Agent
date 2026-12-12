"""工程参数可跨行引用，但不得把一个数值的片段当成完整证据。"""

import pytest

from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.tracer import check_finding


def verify(lines, quote):
    rows = [Asset(f"CASE_P001_TXT_L{i:03}", 1, "TXT", line, [])
            for i, line in enumerate(lines, 1)]
    rows.append(Asset("CASE_P002_TXT_L001", 2, "TXT", "设备清单", []))
    idx = AssetIndex("CASE", "synthetic", 2, rows)
    return check_finding({
        "asset_ids": [rows[0].asset_id, rows[-1].asset_id],
        "quotes": {rows[0].asset_id: quote},
        "basis": "报告与设备清单核对",
    }, idx)


@pytest.mark.parametrize("source, quote", [
    ("整套装填量为 1300 kg", "300 kg"),
    ("年吸附量为 0.389 t/a", "389 t/a"),
    ("年吸附量为 0.389 t/a", "0.38"),
    ("年吸附量为 0.389 t/a", "年吸附量为……389 t/a"),
    ("差额为 -12 t/a", "12 t/a"),
    ("差额为 − 12 t/a", "12 t/a"),
    ("差额为 +12 t/a", "12 t/a"),
    ("吸附比例为 15 %", "15"),
    ("设备装填量为 1,300 kg", "300 kg"),
    ("年排放量 1.2e-3 t/a", "1.2"),
    ("参数 1 300 kg", "参数 1300 kg"),
])
def test_reject_number_fragments(source, quote):
    result = verify([source], quote)
    assert not result["passed"]
    assert any("引文与原文不符" in e for e in result["errors"])


@pytest.mark.parametrize("lines, quote", [
    (["年吸附量为 0.389 t/a"], "0.389 t/a"),
    (["年吸附量为０．３８９ t/a"], "年吸附量为0.389t/a"),
    (["差额为 − 12 t/a"], "-12 t/a"),
    (["设备装填量为 1,300 kg"], "1300 kg"),
    (["吸附比例为 15 %"], "15％"),
    (["年排放量 1.2e-3 t/a"], "1.2e-3 t/a"),
    (["年吸附量为", "0.389 t/a。"], "年吸附量为 0.389 t/a"),
    (["按本项目实际工况，年吸附量为", "0.389 t/a。"], "年吸附量为0.389 t/a"),
    (["年吸附量为 0.389", "t/a，整套装置每年更换4次。"], "年吸附量为0.389 t/a……每年更换 4 次"),
    (["一次装填量为1300 kg，另一套为300 kg。"], "300 kg"),
    (["蒸气脱附，活性碳纤维内部的有机物基本挥发出来。"], "蒸气脱附……基本挥发出来"),
])
def test_accept_complete_quantities_and_text(lines, quote):
    result = verify(lines, quote)
    assert result["passed"], result["errors"]


def test_adjacent_lines_cannot_create_a_new_quantity():
    assert not verify(["设备数量为1", "300 kg"], "设备数量为1300 kg")["passed"]
    assert not verify(["设备装填量为1300 kg", "其他设施300 kg"], "300 kg")["passed"]
    assert not verify(["kg", "其他设施300 kg"], "300 kg")["passed"]
