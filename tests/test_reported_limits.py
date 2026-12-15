"""A report's own limit is a screen, never an applicable statutory determination."""

from hashlib import sha256

import pytest

from ecoaudit.intake import analyse
from ecoaudit.ontology.intake_graph import compile_review, review_snapshot
from ecoaudit.ontology.snapshots import SnapshotStore
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.parser.relation_reader import discover
from ecoaudit.review_gate import anchors, digest, verify


def sample(
    *,
    point="排气筒出口",
    label="标准限值",
    cap="10",
    unit="mg/m³",
    stage="acceptance",
    vertical=False,
    clipped=False,
):
    if vertical:
        rows = [
            ["监测点位", "监测项目", "监测日期", "频次", f"监测浓度（{unit}）"],
            [point, "颗粒物", "2025.04.01", "第一次", "6.0"],
            ["", "", "", "第二次", "9.5"],
            ["", "", "", "第三次", "7.0"],
            ["", "", "", "平均值", "6.0"],
            ["", "", "", label, cap],
        ]
    else:
        rows = [
            ["监测点位", "监测项目", "单位", "第一次", "第二次", "第三次", "均值", label],
            [point, "颗粒物", unit, "6.0", "9.5", "7.0", "6.0", cap],
        ]
    idx = AssetIndex("EX", "report.pdf", 1, source_sha256=sha256(str(rows).encode()).hexdigest())
    for i, row in enumerate(rows, 1):
        for j, text in enumerate(row, 1):
            if not text:
                continue
            end = 7 if vertical and i == 2 and j <= 3 else i + 1
            if clipped and j == 1 and i == 2:
                end = 6
            idx.add(
                Asset(
                    f"EX_P001_GRID_R{i}C{j}",
                    1,
                    "GRID",
                    text,
                    [j * 40, i * 20, j * 40 + 40, end * 20],
                    table="A",
                    row=i,
                    col=j,
                )
            )
    doc = analyse(idx)
    doc["stage"] = stage
    discover(idx, doc)
    refs = {idx.project_code: idx}
    graph, view = compile_review([doc], refs)
    limits = [r for r in view["checks"] if r["kind"] == "reported_limit"]
    for item in limits:
        item.update(category="graph", quote_digest=digest(list(anchors(item, refs))))
    return graph, limits, refs, [doc]


@pytest.mark.parametrize("vertical", [True, False])
@pytest.mark.parametrize("cap,margin,priority", [("9", "-0.5", 0), ("10", "0.5", 0), ("20", "10.5", 2)])
def test_limit_uses_peak_and_not_a_wrong_mean(tmp_path, vertical, cap, margin, priority):
    graph, (row,), refs, docs = sample(vertical=vertical, cap=cap)
    assert row["comparison"]["peak"] == "9.5" and row["comparison"]["margin"] == margin
    assert row["priority"] == priority
    assert row["comparison"]["date"] == ("2025.04.01" if vertical else "")
    assert any(
        r["kind"] == "series_mean" and r["status"] == "conflict" for r in review_snapshot(graph)["checks"]
    )
    store = SnapshotStore(tmp_path)
    version = store.save(graph, parent=None, actor="test", reason="重放")
    assert review_snapshot(store.load(version))["checks"] == review_snapshot(graph)["checks"]
    result = verify(row, refs, docs, {})
    assert result["checks"] == dict(version=True, quote=True, scope=True, calculation=True, standard=None)
    assert [q["excerpt"] for q in result["quotes"][:2]] == ["9.5", cap]
    assert result["legal_determination"] is None
    row["comparison"].update(limit="21", margin="11.5", over=False)
    assert verify(row, refs, docs, {})["status"] == "拒绝"


@pytest.mark.parametrize(
    "change",
    [
        dict(point="进口"),
        dict(point="进口和出口"),
        dict(point="厂界外"),
        dict(label="检出限"),
        dict(label="限值（kg/h）"),
        dict(cap="/"),
        dict(cap="0"),
        dict(unit="kg/h"),
        dict(stage="eia"),
        dict(vertical=True, clipped=True),
    ],
)
def test_limit_cannot_jump_a_missing_or_incompatible_header(change):
    _, rows, _, _ = sample(**change)
    assert not rows
