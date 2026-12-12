"""离线选证检索需保留备选解释，且每个可选字段都能回查原行。"""
import json
import os
from pathlib import Path
import re

import pytest

from ecoaudit.candidates import candidates
from ecoaudit.parser.assets import Asset, AssetIndex, build_index
from ecoaudit.supplement import supplement


def _index(*rows):
    idx = AssetIndex("EX", "test", 2)
    for i, row in enumerate(rows, 1):
        page, kind, text = (1, "TXT", row) if isinstance(row, str) else row
        idx.add(Asset(f"EX_P{page:03d}_{kind}_L{i:03d}", page, kind, text, []))
    return idx


def _evidence(option):
    return {key: option[key] for key in ("asset_ids", "quote", "value", "unit")}


def test_choices_can_be_used_only_after_manual_review():
    idx = _index("项目共设12套二级活性炭设备。", "每套活性炭装填量为0.500 t。",
                 "废活性炭每年更换", "次数为4次。", "有机物年吸附量为0.75t/a。",
                 "年废活性", "炭产生量为", "24750kg/a。")
    options = candidates(idx)
    assert json.loads(json.dumps(options, ensure_ascii=False)) == options
    assert [c["field"] for c in options] == ["set_evidence", "fill", "cycles", "removed", "waste"]
    assert all(c["selectable"] and not c["reason"] and c["page"] == 1 for c in options)
    assert all(not set(c).intersection({"confirmed", "sets", "basis", "selected"}) for c in options)
    assert options[1]["value"] == "0.500" and options[1]["unit"] == "t"
    assert options[1]["quote"] == "每套活性炭装填量为0.500 t"
    assert options[2]["text"] == "废活性炭每年更换\n次数为4次。"
    assert options[-1]["asset_ids"] == [a.asset_id for a in idx.assets[-3:]]
    selection = {c["field"]: _evidence(c) for c in options}
    selection.update(sets=12, facility="喷涂工序", basis="per_set", confirmed=False,
                     confirmation="仅复算报告假设，全年整批更换，吸附物均随炭报废，无再生和跨年库存。")
    with pytest.raises(ValueError, match="明确确认"):
        supplement(idx, selection)
    selection["confirmed"] = True
    result = supplement(idx, selection)
    assert result["expected_kg"] == result["reported_kg"] == 24750


def test_keep_competing_options_and_repeated_numbers_in_separate_sources():
    idx = _index("按理论值废活性炭产生量约为 2.9t/a。",
                 "按设计值废活性炭产生量约为 4.3t/a。",
                 (2, "ROW", "废活性炭产生量约为 4.3t/a。"))
    all_options = candidates(idx)
    assert [c["value"] for c in all_options] == ["2.9", "4.3", "4.3"]
    assert len({c["asset_ids"][0] for c in all_options}) == 3
    assert candidates(idx, page=1) == all_options[:2]
    assert candidates(idx, page=2) == all_options[2:]
    assert candidates(idx, page=3) == []


@pytest.mark.parametrize("start,end", [
    ("单个吸附室", "装填量为0.5t。"), ("每套", "废活性炭产生量为4t/a。"),
    ("催化剂", "装填量为12kg。"), ("每台", "有机物去除量为12kg/a。"),
    ("活性炭装填量为1", "5kg。"),
])
def test_shorter_window_cannot_drop_scope_or_join_digits(start, end):
    item, = candidates(_index(start, end))
    assert not item["selectable"] and item["reason"]
    assert item["text"] == start + "\n" + end


def test_never_join_across_pages_or_between_cells_or_nonconsecutive_lines():
    idx = _index((1, "TXT", "活性炭装填量为"), (2, "TXT", "250kg。"),
                 (2, "CELL", "每年更换"), (2, "CELL", "4次。"),
                 (2, "TXT", "VOCs去除量为"), (2, "TBL", "10kg/a。"),
                 (2, "TXT", "废活性炭产生量为"), (2, "TXT", " "), (2, "TXT", "3t/a。"))
    assert candidates(idx) == []


def test_units_boundaries_and_original_typography():
    idx = _index("活性炭装填量为1 3kg。废过滤棉产生量为3t/a。活性炭装填量为1kg/h。",
                 "VOCs 去除量为 ０．１０ t / a。", "活性炭吸附装置共设 3 套。", "更换3次/年。")
    removed, sets, cycles = candidates(idx)
    assert removed["quote"] == "VOCs 去除量为 ０．１０ t / a"
    assert removed["value"] == "0.10" and removed["unit"] == "t/a"
    assert sets["field"] == "set_evidence" and sets["value"] == "3"
    assert cycles["field"] == "cycles" and cycles["unit"] == "次/年"
    assert all(c["selectable"] for c in (removed, sets, cycles))


def test_ambiguous_and_invalid_inputs():
    idx = _index("更换3次。", "每年更换1.5次。", "装填量1t，装填量1t。")
    options = candidates(idx)
    assert options and all(not c["selectable"] and c["reason"] for c in options)
    for page in (0, -1, True, "2", 1.5):
        with pytest.raises(ValueError, match="页码"):
            candidates(idx, page)
    idx.assets.append(idx.assets[0])
    with pytest.raises(ValueError, match="编号"):
        candidates(idx)


@pytest.mark.parametrize(("code", "page", "expected"), [("A", 57, 4389), ("B", 63, 69949)])
def test_all_documented_evidence_is_available_when_original_is_supplied(code, page, expected):
    path = os.environ.get(f"ECOAUDIT_HOLDOUT_{code}")
    if not path:
        pytest.skip("可使用 ECOAUDIT_HOLDOUT_A 或 ECOAUDIT_HOLDOUT_B 指定外部报告")
    doc = (Path(__file__).parents[1] / "docs" / "supplement.md").read_text(encoding="utf-8")
    params = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", doc, re.S)]
    selection = next(x["selection"] for x in params if x["project_code"] == code)
    idx = build_index(path, code, [page])
    options = candidates(idx, page)
    for field in ("fill", "cycles", "removed", "waste", "set_evidence"):
        if field in selection:
            found, = [c for c in options if c["field"] == field and c["selectable"]
                      and _evidence(c) == selection[field]]
            selection[field] = _evidence(found)
    if code == "A":
        assert {"2.982", "4.389"} <= {c["value"] for c in options if c["field"] == "waste"}
    else:
        assert any(not c["selectable"] and c["value"] == "0.5" for c in options if c["field"] == "fill")
    result = supplement(idx, selection)
    assert result["expected_kg"] == result["reported_kg"] == expected
