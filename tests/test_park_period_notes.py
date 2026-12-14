"""Phase 2 regression examples use invented quantities and labels."""

from hashlib import sha256

import pytest

from ecoaudit.intake import analyse
from ecoaudit.intake_decisions import period_discrepancies
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.ontology.intake_graph import compile_review
from ecoaudit.review_gate import _arithmetic


def example():
    return AssetIndex("FRESH", "sample.pdf", 3, source_sha256=sha256(b"test").hexdigest())


@pytest.mark.parametrize(
    "ref,note,count",
    [
        ("表7-18", "注*：2022.1~2023.06的统计量", 1),
        ("表7-18", "注*：2022.01~2023.2的统计量", 0),
        ("表7-18", "注*：2022.1~2023.13的统计量", 0),
        ("表7-180", "注*：2022.1~2023.06的统计量", 0),
        ("表7-1", "注*：2022.1~2023.06的统计量", 0),
        ("表7-18", "注*：2023.6~2022.06的统计量", 0),
        ("表7-18", "注*：2022.1~2023.06的排放量", 0),
    ],
)
def test_only_the_named_table_anchors_the_conflict(ref, note, count):
    idx = example()
    for i, text in enumerate([f"固废见{ref}。固废产生量及处置量为2022年", "1月至2023年2月份的数据。"]):
        idx.add(Asset(f"FRESH_P001_TXT_L00{i+1}", 1, "TXT", text, [0, 0, 1, 1]))
    idx.add(Asset("FRESH_P002_TBL7-18_R20", 2, "TBL", note, [0, 0, 1, 1], table="7-18"))
    rows = list(period_discrepancies({"code": "FRESH"}, idx))
    assert len(rows) == count
    if count:
        assert [b["page"] for a, b in rows[0][1]] == [1, 2]
        assert "2023年2月" in rows[0][0] and "2023年6月" in rows[0][0]


@pytest.mark.parametrize(
    "component,total,status",
    [
        ("活性炭更换量为600kg及吸附的有机物0.2t/a", "800kg/年", "consistent"),
        ("新炭用量0.6吨/年和VOCs吸附量200kg/a", "0.9t/a", "conflict"),
        ("设计用量0.6t和VOCs吸附量200kg/a", "800kg/年", None),
        ("活性炭更换量为600kg及吸附的有机物200kg/月", "800kg/年", None),
        ("活性炭更换量为600kg及吸附的有机物200kg/a等", "800kg/年", None),
    ],
)
def test_explicit_mass_breakdown(component, total, status):
    idx = example()
    a = Asset("FRESH_P001_TXT_L001", 1, "TXT", f"废活性炭产生量为{total}（{component}）。", [0, 0, 1, 1])
    idx.add(a)
    doc = analyse(idx)
    doc["stage"] = "eia"
    _, rep = compile_review([doc], {"FRESH": idx})
    sums = [r for r in rep["checks"] if r["kind"] == "waste_sum"]
    if status:
        assert len(sums) == 1 and sums[0]["status"] == status and _arithmetic(sums[0])
        assert sums[0]["formula"]["result"] == 800
    else:
        assert not sums
