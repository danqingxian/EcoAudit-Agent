"""Regression of risk-first selection and the scope of transposed stack tables."""
from copy import deepcopy

import pytest

from ecoaudit.park_review import assessment, review_plan
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.review_emissions import assess
from ecoaudit.review_gate import _arithmetic, anchors, digest, verify


def report(code, stage, rows):
    idx = AssetIndex(code, "test.pdf", 5, source_sha256=("a" if stage == "eia" else "b") * 64)
    for n, text in enumerate(rows, 1):
        idx.add(Asset(f"{code}-{n}", 3, "ROW", text, [], table="A", row=n))
    doc = dict(code=code, stage=stage, company="厂甲", project="建设项目", numbers=[], phase="",
               sha256=idx.source_sha256)
    return doc, idx


def paired(predicted="9.67", observed="8.30", point="DA709"):
    docs, indexes = [], {}
    for code, stage, value, outlet in [
        ("X", "eia", predicted, "DA709"), ("Y", "acceptance", observed, point)
    ]:
        doc, idx = report(code, stage, [
            "GB 27632-2011", "工序 浓度折算后 mg/m3 标准限值",
            f"{outlet} 硫化排气筒 非甲烷总烃 1 2 3 {value} 10 达标",
        ])
        docs.append(doc)
        indexes[code] = idx
    items, catalog, _ = assess(docs, indexes)
    for n, r in enumerate(items):
        r.update(id=f"F{n}", category="standards", quote_digest=digest(list(anchors(r, indexes))))
    return items, docs, indexes, catalog


def test_first_card_combines_history_and_reference_before_ordinary_arithmetic():
    items, docs, indexes, catalog = paired()
    ordinary = dict(id="mean", kind="series_mean", status="consistent", category="graph",
                    text="验收均值复算相符", evidence=[dict(code="Y", page=4, unit="mg/m3")])
    equipment = dict(id="gear", kind="equipment_volume", status="conflict", category="materials",
                     text="容积变化", evidence=[dict(code="X", page=2), dict(code="Y", page=3)])
    project = {"audit": {"findings": [ordinary, equipment, *items]}}
    pair = next(r for r in items if r["screen"] == "periods")
    plan = review_plan(project, docs, "这包材料有啥隐患？")
    assert [r["id"] for r in plan["findings"]] == [pair["id"], "gear"]
    assert "0.33 mg/m³" in pair["text"] and "1.70 mg/m³" in pair["text"]
    check = verify(pair, indexes, docs, catalog)
    assert all(check["checks"].values()) and check["legal_determination"] is None
    asked = review_plan(project, docs, "废气离排放限值还有多远？")
    assert [r["id"] for r in asked["findings"]] == [pair["id"]]
    for i in range(2):
        changed = deepcopy(pair)
        changed["period_comparisons"][i]["margin"] = "0.01"
        assert not _arithmetic(changed)
        assert verify(changed, indexes, docs, catalog)["status"] == "拒绝"


def test_single_period_alert_needs_no_history_and_cannot_merge_different_points():
    rows, docs, *_ = paired(point="DA708")
    assert not any(r["screen"] == "periods" for r in rows)
    first = review_plan({"audit": {"findings": rows}}, docs)["findings"][0]
    assert "DA709" in first["text"] and "预测" in first["text"]
    assert assessment(next(r for r in rows if r["id"] == first["id"]))[0] == 1
    high, *_ = paired(observed="10.2")
    assert assessment(next(r for r in high if r["screen"] == "periods"))[0] == 0


def test_cannot_answer_emission_question_with_equipment_or_waste():
    row = dict(category="graph", kind="spent", id="F1", status="conflict", text="用炭量",
               evidence=[dict(code="X", page=1)])
    plan = review_plan({"audit": {"findings": [row]}}, [{}], "现在废气达标了吗")
    assert not plan["findings"] and "排口" in plan["next_step"]


def outlet(*, unit="mg/m³", point="A出口", bottom=50, right=40, stage="acceptance",
           label="折算浓度", title="排放限值", value="19.7"):
    doc, idx = report("test", stage, [])
    cells = [
        (1, 1, "采样点位", 0, 0, 20, 10), (1, 3, "A进口", 20, 0, 30, 10),
        (1, 4, point, 30, 0, 40, 10), (2, 1, f"颗粒物（{unit}）", 0, 10, 10, bottom),
        (2, 2, "均值", 10, 10, 20, 20), (2, 4, "3", 30, 10, 40, 20),
        (3, 2, label, 10, 20, 20, 30), (3, 3, "90", 20, 20, 30, 30),
        (3, 4, value, 30, 20, 40, 30), (4, 2, title, 10, 30, 20, 40),
        (4, 3, "20", 20, 30, right, 40),
    ]
    for r, c, text, *box in cells:
        idx.add(Asset(f"cell{r}_{c}", 5, "GRID", text, box, table="T", row=r, col=c))
    refs = {"test": idx}
    items, _, _ = assess([doc], refs)
    return items, [doc], refs


def test_corrected_outlet_not_unadjusted_mean_or_inlet():
    (item,), docs, refs = outlet()
    assert item["comparison"]["values"] == ["19.7"]
    assert item["comparison"]["margin"] == "0.3" and item["priority"] == 0
    item.update(id="F1", category="standards", quote_digest=digest(list(anchors(item, refs))))
    check = verify(item, refs, docs, {})
    assert check["checks"]["calculation"] and check["checks"]["standard"] is None
    assert check["legal_determination"] is None
    item["comparison"]["limit"] = "200"
    assert verify(item, refs, docs, {})["status"] == "拒绝"


@pytest.mark.parametrize("bad", [
    dict(point="A入口"), dict(point="进出口"), dict(unit="kg/h"), dict(bottom=30),
    dict(right=30), dict(stage="eia"), dict(label="均值"), dict(value="<0.1"), dict(title="检出限"),
])
def test_do_not_fill_across_wrong_scope_or_units(bad):
    assert outlet(**bad)[0] == []
