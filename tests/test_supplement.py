"""选证复算在无 DA 编号的短文档中复现，并测试错误口径与引文被拒绝。"""
from copy import deepcopy
import os

import pytest

from ecoaudit.parser.assets import Asset, AssetIndex, build_index
from ecoaudit.supplement import supplement


@pytest.fixture
def example():
    idx = AssetIndex("EX", "test", 1)
    lines = ["项目共设12套二级活性炭设备。", "活性炭装填量为0.5t，单级填装量为250kg。",
             "废活性炭每年更换", "次数为4次。", "有机物年吸附量为0.75t/a。",
             "年废活性炭产生量为24750kg/a。", "废过滤棉产生量为0.7t/a。"]
    for i, line in enumerate(lines):
        idx.add(Asset(f"EX_P001_TXT_L{i:03d}", 1, "TXT", line, []))

    def pick(ids, quote, value, unit):
        return {"asset_ids": [idx.assets[i].asset_id for i in ids],
                "quote": quote, "value": value, "unit": unit}

    selected = dict(facility="喷涂工序活性炭组", basis="per_set", sets=12, confirmed=True,
                    confirmation="同一组设施全年各报废四批，吸附物全部进入废炭，无再生回用和库存变化。",
                    set_evidence=pick([0], "12套二级活性炭设备", "12", "套"),
                    fill=pick([1], "活性炭装填量为0.5t", "0.5", "t"),
                    cycles=pick([2, 3], "年更换次数为4次", "4", "次"),
                    removed=pick([4], "有机物年吸附量为0.75t/a", "0.75", "t/a"),
                    waste=pick([5], "年废活性炭产生量为24750kg/a", "24750", "kg/a"))
    return idx, selected


def test_recompute_group_from_quoted_original(example):
    idx, sel = example
    untouched = deepcopy(sel)
    result = supplement(idx, sel)
    assert sel == untouched
    assert result["status"] == "consistent"
    assert result["expected_kg"] == result["reported_kg"] == 24750
    assert result["delta_kg"] == 0 and len(result["evidence"]) == 5
    assert result["mode"] == "manual_evidence"


def test_group_total_and_delta(example):
    idx, sel = example
    del sel["set_evidence"]
    sel.update(basis="total", sets=1)
    idx.assets[1].text = "总装填量为6t。"
    sel["fill"].update(value="6", quote="总装填量为6t")
    idx.assets[5].text = "年废活性炭产生量为25050kg/a。"
    sel["waste"].update(value="25050", quote=idx.assets[5].text)
    result = supplement(idx, sel)
    assert result["status"] == "review" and result["delta_kg"] == 300


@pytest.mark.parametrize("missing", ["fill", "cycles", "removed", "waste", "confirmed", "sets",
                                     "facility", "basis", "confirmation", "set_evidence"])
def test_no_silent_defaults(example, missing):
    idx, sel = example
    del sel[missing]
    with pytest.raises(ValueError):
        supplement(idx, sel)


@pytest.mark.parametrize("override", [
    {"confirmed": False}, {"confirmed": "true"}, {"confirmed": 1}, {"confirmation": " "},
    {"facility": None}, {"basis": "chamber"}, {"sets": True}, {"sets": 5}, {"sets": -1}, {"sets": 0},
    {"basis": "total"}, {"unexpected": 100},
])
def test_reject_invalid_assumptions(example, override):
    idx, sel = example
    sel.update(override)
    with pytest.raises(ValueError):
        supplement(idx, sel)


@pytest.mark.parametrize(("field", "change"), [
    ("fill", {"value": "500", "unit": "kg"}),
    ("fill", {"quote": "填装量为250kg", "value": "250", "unit": "kg"}),
    ("fill", {"quote": "活性炭装填量为0.6t", "value": "0.6"}),
    ("fill", {"quote": "0.5t"}),
    ("fill", {"asset_ids": ["OTHER_P001_TXT_L001"]}),
    ("fill", {"asset_ids": ["EX_P001_TXT_L100"]}),
    ("fill", {"value": 0.5}),
    ("cycles", {"asset_ids": ["EX_P001_TXT_L003", "EX_P001_TXT_L002"]}),
    ("cycles", {"asset_ids": ["EX_P001_TXT_L000", "EX_P001_TXT_L003"]}),
    ("set_evidence", {"quote": "2套二级活性炭设备", "value": "2"}),
    ("waste", {"unit": "kg"}),
    ("waste", {"asset_ids": ["EX_P001_TXT_L006"], "quote": "废过滤棉产生量为0.7t/a",
               "value": "0.7", "unit": "t/a"}),
])
def test_reject_bad_citations(example, field, change):
    idx, sel = example
    sel[field].update(change)
    if field == "set_evidence":
        sel["sets"] = 2
    with pytest.raises(ValueError):
        supplement(idx, sel)


def test_do_not_join_different_outlets(example):
    idx, sel = example
    idx.assets[1].text = "DA001 " + idx.assets[1].text
    idx.assets[4].text = "DA002 " + idx.assets[4].text
    with pytest.raises(ValueError, match="多个设施"):
        supplement(idx, sel)


def test_do_not_multiply_total_fill_twice(example):
    idx, sel = example
    idx.assets[1].text = "总装填量为6t。"
    sel["fill"].update(value="6", quote="装填量为6t")
    with pytest.raises(ValueError, match="总装填量"):
        supplement(idx, sel)


@pytest.mark.parametrize(("code", "page", "expected"), [("A", 57, 4389), ("B", 63, 69949)])
def test_documented_examples_when_original_is_available(code, page, expected):
    import json
    import re
    from pathlib import Path

    path = os.environ.get(f"ECOAUDIT_HOLDOUT_{code}")
    if not path:
        pytest.skip("可使用 ECOAUDIT_HOLDOUT_A 或 ECOAUDIT_HOLDOUT_B 指定外部报告")
    doc = (Path(__file__).parents[1] / "docs" / "supplement.md").read_text(encoding="utf-8")
    params = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", doc, re.S)]
    selection = next(x["selection"] for x in params if x["project_code"] == code)
    result = supplement(build_index(path, code, [page]), selection)
    assert result["expected_kg"] == result["reported_kg"] == expected
    assert result["status"] == "consistent"
