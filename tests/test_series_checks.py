"""Read a physical grid, recompile its graph and independently replay a decision."""

from copy import deepcopy
from hashlib import sha256

import pytest

from ecoaudit.intake import analyse
from ecoaudit.ontology.graph_store import compile_ledger
from ecoaudit.ontology.intake_graph import compile_review, review_snapshot
from ecoaudit.ontology.snapshots import SnapshotStore
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.parser.relation_reader import discover
from ecoaudit.reason import series_checks
from ecoaudit.review_gate import _arithmetic, anchors, digest, verify


def grid(*rows, end="均值", kind="GRID"):
    data = [["监测项目", "单位", "第一次", "第二次", "第三次", end], *rows]
    idx = AssetIndex("EX", "input.pdf", 1, source_sha256=sha256(str(data).encode()).hexdigest())
    for i, row in enumerate(data, 1):
        for j, text in enumerate(row, 1):
            idx.add(Asset(
                f"EX_P001_{kind}_R{i}C{j}", 1, kind, text,
                [j * 40, i * 20, j * 40 + 40, i * 20 + 20],
                table="1-1", row=i, col=j,
            ))
    doc = analyse(idx)
    discover(idx, doc)
    refs = {idx.project_code: idx}
    graph, view = compile_review([doc], refs)
    for item in view["checks"]:
        item.update(category="graph", quote_digest=digest(list(anchors(item, refs))))
    return graph, view["checks"], refs, [doc]


@pytest.mark.parametrize("unit,base", [
    ("mg/m3", 1e-6), ("mg/L", 1e-3), ("kg/h", 1), ("m3/h", 1),
    ("kg", 1), ("g", 1e-3), ("t", 1000),
])
@pytest.mark.parametrize("target,ok", [("4.23", True), ("4.24", False)])
def test_mean_is_checked_in_physical_units_and_shown_in_original_units(unit, base, target, ok):
    graph, (row,), refs, docs = grid(["读数", unit, "3.1", "4.1", "5.5", target])
    ledger = compile_ledger(graph)
    check, = ledger.checks()
    assert check["lhs"] == pytest.approx(12.7 / 3 * base, abs=1e-17)
    assert ledger.constraints[check["id"]].atol == pytest.approx(0.005 * base, abs=1e-17)
    assert row["kind"] == "series_mean"
    assert row["formula"]["result"] == pytest.approx(12.7 / 3)
    assert row["expected"] == float(target)
    assert row["status"] == ("consistent" if ok else "conflict")
    assert "第1页" in row["text"] and unit in row["text"]
    assert "超标" not in row["text"] and "达标" not in row["text"]
    verified = verify(row, refs, docs, {})
    assert verified["checks"]["calculation"] is True and verified["checks"]["scope"] is True
    assert verified["quotes"][0]["excerpt"] == target
    assert verified["legal_determination"] is None


def test_sum_repeated_values_are_distinct_and_snapshot_replay_uses_no_reader(tmp_path):
    graph, (row,), refs, docs = grid(["重量", "t", "0.1", "0.1", "0.2", "0.4"], end="合计", kind="CELL")
    assert row["kind"] == "series_sum"
    assert row["formula"] == {"expression": "e1+e2+e3", "values": [0.1, 0.1, 0.2, 0.4], "result": 0.4}
    assert verify(row, refs, docs, {})["checks"]["calculation"]
    store = SnapshotStore(tmp_path)
    version = store.save(graph, parent=None, actor="test", reason="重放")
    reloaded = review_snapshot(store.load(version))
    assert reloaded["checks"] == review_snapshot(graph)["checks"]
    assert len(compile_ledger(graph).claims) == 4
    assert not reloaded["diagnostics"]


def test_dry_rate_converts_once_and_never_cross_links_a_reused_cell():
    graph, rows, refs, docs = grid(
        ["标干流量", "m3/h", "10200", "10400", "10600", "10400"],
        ["颗粒物", "mg/m3", "20.1", "21.2", "22.3", "21.2"],
        ["颗粒物", "kg/h", "0.205", "0.220", "2.36", "0.220"],
    )
    rates = [r for r in rows if r["kind"] == "series_rate"]
    assert [r["status"] for r in rates] == ["consistent", "consistent", "conflict"]
    assert rates[-1]["formula"]["result"] == pytest.approx(0.23638)
    for r in rates:
        assert verify(r, refs, docs, {})["checks"]["calculation"]
    ledger = compile_ledger(graph)
    assert len(ledger.vars) == sum(len(r["evidence"]) for r in rows)
    assert not series_checks.without_series(ledger).vars
    assert not review_snapshot(graph)["diagnostics"]
    rates[0]["evidence"][0]["unit"] = "mg/L"
    assert not _arithmetic(rates[0])


@pytest.mark.parametrize("edit", ["status", "tolerance", "expression", "result", "unit", "site", "repeat"])
def test_tampering_rejected_even_with_updated_quote_digest(edit):
    _, (row,), refs, docs = grid(["指标", "mg/L", "4", "4", "7", "6.0"])
    assert _arithmetic(row)
    if edit == "status":
        row["status"] = "consistent"
    elif edit == "tolerance":
        row["series_tolerance"] = 2.0
    elif edit == "expression":
        row["formula"]["expression"] = "e1+e2+e3"
    elif edit == "result":
        row["formula"]["result"] = 6.0
    elif edit == "unit":
        row["evidence"][-1]["unit"] = "mg/m3"
    elif edit == "site":
        row["evidence"][-1]["scope"] = "另一组"
    else:
        row["evidence"][0]["ids"] = deepcopy(row["evidence"][1]["ids"])
    row["quote_digest"] = digest(list(anchors(row, refs)))
    assert not _arithmetic(row)
    assert verify(row, refs, docs, {})["status"] == "拒绝"


def test_gate_checks_raw_numbers_before_formula():
    _, (row,), refs, docs = grid(["指标", "mg/L", "4", "4", "7", "6.0"])
    row["evidence"][0]["value"] = 7
    row["formula"]["values"][0] = 7
    row["formula"]["result"] = 6
    row["status"] = "consistent"
    assert _arithmetic(row)
    result = verify(row, refs, docs, {})
    assert result["status"] == "拒绝" and not result["checks"]["quote"]


@pytest.mark.parametrize(
    "printed,expected",
    [("7.0", "consistent"), ("7.00", "conflict"), ("7.00×10⁺⁰", "conflict")],
)
def test_precision_is_recovered_from_the_original_cell(printed, expected):
    _, (row,), refs, docs = grid(["指标", "mg/L", "7.03", "7.03", "7.03", printed])
    assert row["status"] == expected and verify(row, refs, docs, {})["checks"]["calculation"]
    row["series_tolerance"] *= 1.01  # Does not flip status, but not the source precision.
    assert _arithmetic(row)
    assert verify(row, refs, docs, {})["status"] == "拒绝"


def test_rounded_target_tie_and_zero_readings_are_not_missing():
    _, (row,), refs, docs = grid(["指标", "mg/m3", "0", "0.15", "0", "0.0"])
    assert row["status"] == "consistent"
    assert row["formula"]["result"] == 0.05
    assert verify(row, refs, docs, {})["checks"]["calculation"]


@pytest.mark.parametrize("text", ["ND", "<0.05", "3-4", "2×10", ""])
def test_non_numeric_cell_does_not_enter_ledger(text):
    _, rows, _, _ = grid(["指标", "mg/L", "3.1", "4.1", text, "4.23"])
    assert rows == []
