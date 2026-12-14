"""Independent checks on printed timelines and table -> prose contradictions."""

from copy import deepcopy

import pytest

from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.parser.document_consistency import arithmetic, findings

DOC = dict(code="X", project="年产百台设备建设项目", stage="acceptance")


def _lines(*items):
    idx = AssetIndex("X", "input.pdf", 1)
    for n, line in enumerate(items):
        idx.add(Asset(f"X_P001_TXT_L{n}", 1, "TXT", line, [10, 120 + n * 15, 290, 131 + n * 15]))
    return idx


@pytest.mark.parametrize(
    "lines",
    [
        ["本项目于2023年7月取得环评批复，2023年2月开工建设。"],
        ["本工程于2022年6月29日通过环评审批。", "本工程于2022年6月1日开工建设。"],
        ["项目开工时间：2024.6", "项目竣工时间：2024.05"],
        ["本项目2024年5月开始试运行。", "本项目于2024年4月通过环保验收。"],
    ],
)
def test_temporal_inversion(lines):
    (row,) = findings(DOC, _lines(*lines))
    assert row["kind"] == "timeline_order" and row["status"] == "conflict"
    assert arithmetic(row) and "第1页" in row["text"]
    assert len(row["evidence"]) == 2
    wrong = deepcopy(row)
    wrong["evidence"][0]["value"] += 1
    assert not arithmetic(wrong)


@pytest.mark.parametrize(
    "lines",
    [
        ["本项目于2023年7月取得环评批复，2023年7月1日开工建设。"],
        ["本项目于2023年7月取得环评批复，2023年8月开工建设。"],
        ["本项目于2023年7月取得环评批复。", "原工程于2022年5月开工建设。"],
        ["本项目于2023年7月取得环评批复。", "二期工程于2022年5月开工建设。"],
        ["本项目于2023年7月取得环评批复。", "本项目预计2022年5月开工建设。"],
        ["2018年2月开工建设。", "邻厂2020年5月取得环评批复。"],
        ["本项目于2024年2月30日通过环评审批，2023年1月开工建设。"],
        ["本项目于2024年2月取得环评批复，2023年1月取得施工许可证。"],
    ],
)
def test_no_cross_scope_date_or_invented_day(lines):
    assert not findings(DOC, _lines(*lines))


def _series(*prose):
    idx = _lines(*prose)
    for i, row in enumerate(
        [
            ["项目", "指标", "单位", "第1次", "第2次", "第3次", "均值"],
            ["待测组分", "排放速率", "kg/h", "1.1×10-3", "1.2×10-3", "1.3×10-3", "1.2×10-3"],
            ["待测组分", "排放速率", "kg/h", "0.0019", "0.0020", "0.0021", "0.0020"],
        ],
        1,
    ):
        for j, s in enumerate(row, 1):
            idx.add(
                Asset(
                    f"X_{i}_{j}",
                    1,
                    "GRID",
                    s,
                    [40 * j, 30 * i, 40 * j + 40, 30 * i + 30],
                    "grid1-1",
                    "表 4-2 机房出口检测结果",
                    i,
                    j,
                )
            )
    return idx


def test_decimal_prose_scientific_table_disagreement_without_industry_dictionary():
    idx = _series("由上表可知，待测组分平均排放速", "率为0.020 kg/h。")
    (row,) = findings(DOC, idx)
    assert row["kind"] == "narrative_range" and arithmetic(row)
    assert "待测组分" in row["text"] and "0.020" in row["text"]
    assert len(row["evidence"]) == 3
    assert all(idx.exists(i) for e in row["evidence"] for i in e["ids"])
    for key, new in (("unit", "kg"), ("code", "Y"), ("value", 0.0018)):
        wrong = deepcopy(row)
        wrong["evidence"][-1][key] = new
        assert not arithmetic(wrong)


@pytest.mark.parametrize(
    "claim",
    [
        "由上表可知，待测组分平均排放速率为0.0017 kg/h。",
        "由上表可知，待测组分平均排放速率为2.0×10⁻³ kg/h。",
        "由上表可知，待测组分平均排放速率为0.023 kg/a。",
        "由上表可知，待测组分最大排放速率为0.023 kg/h。",
        "由上表可知，待测组分设计排放速率为0.023 kg/h。",
        "由上表可知，另一待测组分平均排放速率为0.023 kg/h。",
        "由上表可知，进口待测组分平均排放速率为0.023 kg/h。",
        "由上表可知，排放速率为0.023 kg/h。",
        "由表4-9可知，待测组分平均排放速率为0.023 kg/h。",
        "本厂另外一处待测组分平均排放速率为0.023 kg/h。",
    ],
)
def test_no_unanchored_or_overlapping_claims(claim):
    assert not findings(DOC, _series(claim))
