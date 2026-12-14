"""Synthetic integrity checks. No product imports or network access."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

from scripts import score_legacy as scoring


def seal(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), "utf8")
    path.with_suffix(".sha256").write_text(scoring.sha(path), "utf8")


def sample():
    checks = dict(version=True, quote=True, scope=True, calculation=True, standard=None)
    gate = dict(id="F1", text="有原件依据", checks=checks, status="原件已核", pages=[9])
    evidence = [dict(code="U1", ids=["U1_x"], page=9)]
    finding = dict(id="F1", text=gate["text"], evidence=evidence, kind="series_mean")
    project = dict(codes=["U1"], audit=dict(key="P1", findings=[finding]))
    doc = dict(code="U1", sha256=sha256(b"frozen").hexdigest())
    state = dict(documents=[doc], projects=[project], question="仅建档问题", revision=1)
    tools = [
        dict(
            name="review_projects",
            args={},
            success=True,
            data=dict(projects=[dict(key="P1", documents=[doc])], revision=1, sha256=[doc["sha256"]]),
        ),
        dict(
            name="review_checklist",
            args=dict(project="P1"),
            success=True,
            data=dict(key="P1", findings=[dict(id="F1")]),
        ),
        dict(name="review_verify", args=dict(project="P1", finding="F1"), success=True, data=gate),
    ]
    events = [
        dict(type="subagent_start", ref="a"),
        dict(type="subagent_end", ref="a"),
        dict(type="final_answer", text="答复"),
    ]
    trace = dict(question="原问", revision=1, seconds=2, tools=tools, events=events, status="completed")
    verified = dict(project="P1", **gate)
    result = dict(
        tools=[t["name"] for t in tools],
        answer="答复",
        verified_items=[verified],
        checks=dict(
            completed=True,
            delegated=True,
            located=True,
            read=True,
            scope=True,
            final=True,
            source_verified=1,
            five_applied_and_passed=0,
            rejected=0,
            invalid_calls=0,
            incomplete_finish=False,
            release_blocked=False,
        ),
    )
    view = dict(
        source="Nexent", answer="答复", revision=1, verified_items=[dict(evidence=evidence, **verified)]
    )
    return deepcopy(state), deepcopy(trace), deepcopy(result), deepcopy(view)


def write_capture(path, payload):
    for name, data in zip(("trace", "result", "view"), payload):
        seal(path / (name + ".json"), data)


def test_delivery_and_failed_denominator(tmp_path):
    state, *payload = sample()
    write_capture(tmp_path, payload)
    row = scoring.blank("C", "D")
    scoring.capture(tmp_path, row, state, "原问")
    assert row["evidenced"] and row["calculated"] == 1 and row["all_five"] == 0
    assert row["items"][0]["kind"] == "series_mean"
    missing = [scoring.blank(str(n), "D") for n in range(20)]
    totals = scoring.summarize([row, *missing])
    assert totals["n"] == 21 and totals["workflow"] == totals["evidenced"] == 1


@pytest.mark.parametrize(
    "change",
    [
        "prompt",
        "documents",
        "answer",
        "count",
        "anchor",
        "gate",
        "scope",
        "delayed",
        "missing",
        "failed",
        "seal",
    ],
)
def test_reject_false_credit(tmp_path, change):
    state, trace, result, view = sample()
    if change == "prompt":
        trace["question"] = "另一个问题"
    elif change == "documents":
        trace["tools"][0]["data"]["sha256"] = ["changed"]
    elif change == "answer":
        view["answer"] = "另外一份答复"
    elif change == "count":
        result["checks"]["source_verified"] = 2
    elif change == "anchor":
        view["verified_items"][0]["evidence"][0]["ids"] = ["U1_other"]
    elif change == "gate":
        trace["tools"][-1]["data"]["checks"]["quote"] = False
    elif change == "scope":
        state["projects"][0]["codes"] = ["U2"]
    elif change == "delayed":
        trace["tools"].reverse()
        result["tools"].reverse()
    elif change == "failed":
        result["checks"]["release_blocked"] = True
    write_capture(tmp_path, [trace, result] if change == "missing" else [trace, result, view])
    if change == "seal":
        (tmp_path / "view.json").write_text("{}", "utf8")
    row = scoring.blank("C", "D")
    with pytest.raises((ValueError, FileNotFoundError)):
        scoring.capture(tmp_path, row, state, "原问")
    assert not row["workflow"] and not row["evidenced"]


def test_isolation_needs_two_distinct_projects():
    state, trace, result, view = sample()
    trace["tools"][0]["data"]["projects"] = [dict(key="P1", documents=[1, 2])]
    row = scoring.blank(scoring.NEGATIVE, "D")
    scoring.evidence_calls(trace, [state["documents"][0]["sha256"]], row)
    assert row["catalog_split"] is False
    trace["tools"][0]["data"]["projects"] = [dict(key=k, documents=[1]) for k in ("P1", "P2")]
    scoring.evidence_calls(trace, [state["documents"][0]["sha256"]], row)
    assert row["catalog_split"] is True and not row["workflow"]
