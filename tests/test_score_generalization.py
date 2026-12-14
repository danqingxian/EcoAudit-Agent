"""No online calls, credentials, sealed gold, or case answers in these tests."""

from copy import deepcopy
from fractions import Fraction
import hashlib
import json

import pytest

try:
    import score_generalization as sc
except ModuleNotFoundError:
    from scripts import score_generalization as sc


def evidence():
    t = dict(
        pages=[8],
        unit="mg/m3",
        values=[Fraction(x) for x in [1, 3, 5, 3]],
        mean=Fraction(3),
        subject=("Q3", "进口", "浓度"),
        dates=["2025-10-16"],
    )
    label = "第8页 Q3 进口 浓度 mg/m³ 2025年10月16日"
    readings = [1, 3, 5, 3]
    cells = {f"C{i}": dict(kind="GRID", text=str(x), page=8) for i, x in enumerate(readings)}
    ev = [
        dict(code="DOC", ids=[aid], value=v, page=8, unit="mg/m³", field=f"series_{i}", scope=label)
        for i, (aid, v) in enumerate(zip(cells, readings))
    ]
    row = dict(
        kind="series_mean",
        status="consistent",
        evidence=ev,
        expected=3,
        series_label=label,
        text="核对算式",
        formula=dict(values=readings, result=3),
    )
    return t, row, cells


def test_exact_anchor_and_quantity_match():
    t, row, cells = evidence()
    assert sc.hit(row, t, "DOC", cells)


@pytest.mark.parametrize(
    "bad",
    [
        "unit",
        "day",
        "direction",
        "anchor",
        "number",
        "page",
        "duplicate",
        "converted",
        "mean",
        "reported",
        "status",
        "order",
        "project",
    ],
)
def test_no_partial_hits(bad):
    t, r, cells = evidence()
    if bad == "unit":
        r["evidence"][0]["unit"] = "mg/L"
    elif bad == "day":
        t["dates"] = ["2025-10-17"]
    elif bad == "direction":
        t["subject"] = ["出口"]
    elif bad == "anchor":
        cells["C0"]["text"] = "10"
    elif bad == "page":
        t["pages"] = [7]
    elif bad == "number":
        r["evidence"][0]["value"] = 9
    elif bad == "duplicate":
        r["evidence"][-1]["ids"] = ["C1"]
    elif bad == "converted":
        r["series_label"] += " 折算"
        for e in r["evidence"]:
            e["scope"] = r["series_label"]
    elif bad == "mean":
        r["formula"]["result"] = 0
    elif bad == "reported":
        r["expected"] = 5
    elif bad == "status":
        r["status"] = "conflict"
    elif bad == "order":
        r["evidence"].reverse()
    elif bad == "project":
        r["evidence"][0]["code"] = "ALT"
    assert not sc.hit(r, t, "DOC", cells)


def commitment():
    t, row, _ = evidence()
    checks = dict(version=True, quote=True, scope=True, calculation=True, standard=None)
    item = dict(id="F4", project="P", pages=t["pages"], text=row["text"], checks=checks, status="已核")
    gates = dict(
        completed=True,
        delegated=True,
        located=True,
        read=True,
        scope=True,
        final=True,
        release_blocked=False,
        rejected=0,
        incomplete_finish=False,
        source_verified=1,
    )
    trace = dict(
        status="completed",
        tools=[
            dict(
                name="review_graph",
                args=dict(project="P"),
                success=True,
                data=dict(key="P", findings=[dict(id="F4")]),
            ),
            dict(
                name="review_verify",
                args=dict(project="P", finding="F4"),
                success=True,
                data=deepcopy(item),
            ),
        ],
        events=[dict(type="final_answer", text="见核算")],
    )
    result = dict(checks=gates, verified_items=[deepcopy(item)], answer="见核算")
    view = dict(source="Nexent", verified_items=[dict(item, evidence=row["evidence"])], answer="见核算")
    return trace, result, view, {("P", "F4"): row}


def test_delivery_requires_three_records():
    t, r, v, rows = commitment()
    assert sc.delivered(t, r, v, rows) == v["verified_items"]


@pytest.mark.parametrize("bad", ["blocked", "missing", "different", "stale", "skipped", "uncited"])
def test_no_unlinked_release(bad):
    t, r, v, rows = commitment()
    if bad == "blocked":
        r["checks"]["release_blocked"] = True
    elif bad == "missing":
        t["tools"].pop()
    elif bad == "different":
        t["tools"][1]["data"]["text"] += "x"
    elif bad == "stale":
        v["verified_items"][0]["project"] = "PX"
    elif bad == "skipped":
        t["tools"].reverse()
    elif bad == "uncited":
        v["verified_items"][0]["evidence"] = []
    with pytest.raises(ValueError):
        sc.delivered(t, r, v, rows)


def test_rank_before_filtering_and_quote_only_not_a_calculation():
    items = [dict(id=f"F{i}", project="P", checks=dict(calculation=i == 4)) for i in range(1, 5)]
    findings = {("P", item["id"]): dict(status="consistent") for item in items}
    hits = {("P", "F4")}
    assert not sc.outcome(items[:3], findings, hits)["supported"]
    rank = sc.outcome(items, findings, hits)
    assert rank["target_rank"] == 4 and rank["target_verified"] and not rank["primary"]
    assert sc.outcome(items[1:], findings, hits)["primary"]


def test_missing_experiment_not_a_hit_or_pair(tmp_path):
    rows = [sc.score(tmp_path, "trial8", "N1", a, {}, {}) for a in "AB"]
    assert all(not r["primary"] and not r["parsed"] and r["state"] == "not_run" for r in rows)
    m = sc.paired(rows, "A", "B")
    assert m["runtime_pairs"] == 0 and m["primary_delta"] is None
    assert sc.summarize(rows)["denominator"] == 2


def test_reader_only_result_does_not_enter_runtime_effect():
    rows = [
        dict(
            case="T",
            arm=a,
            candidates_sha256="fixed",
            parsed=a == "C",
            reader_calls=i,
            primary=False,
            parser_complete=True,
            traced=False,
        )
        for i, a in enumerate("AC")
    ]
    out = sc.paired(rows, "A", "C")
    assert out["parsed_delta"] == 1 and out["calls_delta"] == 1
    assert out["primary_delta"] is None
    rows[-1]["candidates_sha256"] = "drift"
    with pytest.raises(ValueError):
        sc.paired(rows, "A", "C")


def test_prose_is_separate_and_negation_does_not_pass():
    t, _, _ = evidence()
    statement = "第8页Q3进口浓度均值3 mg/m³，复算相符"
    assert sc.draft_marker(statement, t)
    assert not sc.draft_marker(statement.replace("相符", "不一致"), t)


def test_changed_payload_not_accepted(tmp_path):
    path = tmp_path / "data.json"
    path.write_text(json.dumps({"x": 1}), encoding="utf8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    path.with_suffix(".sha256").write_text(digest + "  data.json\n", encoding="utf8")
    assert sc.sealed(path) == {"x": 1}
    path.write_text("{}", encoding="utf8")
    with pytest.raises(ValueError):
        sc.sealed(path)

def test_final_holdout_rejects_unrelated_cohorts(tmp_path):
    with pytest.raises(ValueError):
        sc.transfer_report(tmp_path, "../trial12")


@pytest.mark.parametrize("field,change", [("reserve", ["wrong"]), ("question", "wrong"), ("profile", "wrong")])
def test_final_holdout_requires_frozen_question_profile_and_roster(monkeypatch, tmp_path, field, change):
    config = dict(question=sc.QUESTION, reserve=["M1", "M2"], profile="original")
    config[field] = change
    audited = {
        "experiment12.json": config,
        "experience12.json": dict(version="original"),
        "transfer-lock.json": dict(profile="original"),
    }
    monkeypatch.setattr(sc, "sealed", lambda p: audited[p.name])
    with pytest.raises(ValueError):
        sc.final_holdout(tmp_path)
