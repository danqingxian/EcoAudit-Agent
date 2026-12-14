"""The upload graph consumes observations and evidence, never a registered demo code."""

from copy import deepcopy
import hashlib
import json

import pytest

from ecoaudit.intake import analyse
from ecoaudit.ontology.graph_store import compile_ledger
from ecoaudit.ontology.intake_graph import compile_review, review_snapshot
from ecoaudit.ontology.snapshots import SnapshotStore
from ecoaudit.parser.assets import Asset, AssetIndex

LINES = [
    "环境影响报告表",
    "项目名称：新企业技术改造项目",
    "建设单位：示例环保有限公司",
    "TA055 活性炭一次装填量为120kg，年更换4次。",
    "TA055 动态吸附比例为20%",
    "TA055 年削减目标为140kg/年",
    "TA055 年更换次数上限为8次",
]


def sample(lines, code="UX"):
    idx = AssetIndex(
        code,
        "anonymous.pdf",
        len(lines),
        source_sha256=hashlib.sha256("\n".join(lines).encode()).hexdigest(),
    )
    for i, s in enumerate(lines, 1):
        idx.add(Asset(f"{code}_P{i:03}_TXT_L001", i, "TXT", s, [0, 0, 1, 1]))
    return idx, analyse(idx)


def project(lines=LINES):
    idx, doc = sample(lines)
    return compile_review([doc], {idx.project_code: idx})


def at(idx, page, field, value, scope, **other):
    return (
        dict(
            page=page,
            field=field,
            value=value,
            scope=scope,
            facility="",
            role="环评设计",
            unit={
                "fill_kg": "kg",
                "waste_kg_y": "kg/年",
                "annual_kg": "kg/年",
                "times_per_year": "次/年",
            }[field],
            ids=[idx.assets[page - 1].asset_id],
        )
        | other
    )


def test_fresh_project_is_replayable_and_runs_verified_bounded_engineering(tmp_path):
    graph, r = project()
    assert {d["layer"] for _, d in graph.nodes(data=True)} == {"L1", "L2", "L3", "L4"}
    assert r["metrics"]["checks"] == 1 and r["metrics"]["conflicts"] == 1
    (check,) = r["checks"]
    assert check["formula"] == dict(expression="e1*e2*e3", result=96, values=[120, 4, 0.2, 140])
    assert [e["page"] for e in check["evidence"]] == [4, 4, 5, 6]
    assert r["diagnostics"][0]["hypotheses"]
    sandbox = r["sandbox"]
    assert sandbox["status"] == "feasible" and not sandbox["provenance_verified"]
    (plan,) = sandbox["plans"]
    assert plan["verified"] and plan["values"]["n"] == 6
    assert plan["values"]["capacity"] == 144 and plan["values"]["annual"] == 720
    assert plan["values"]["bound"] == 8 and plan["values"]["m"] == 120
    assert any(e["page"] == 4 and e["old_value"] == 4 and e["new_value"] == 6 for e in plan["edits"])
    assert sandbox["scenarios"][0]["original"]["n"] == 4
    store = SnapshotStore(tmp_path)
    version = store.save(graph, parent=None, actor="test", reason="test")
    replay = review_snapshot(store.load(version))
    # Saving adds a snapshot node and binds plan identifiers to that version.
    assert replay == review_snapshot(store.load(version))
    assert replay["checks"] == r["checks"] and replay["diagnostics"] == r["diagnostics"]
    assert replay["sandbox"]["plans"][0]["values"] == plan["values"]
    json.dumps(r, allow_nan=False)


@pytest.mark.parametrize(
    "extra",
    [
        "",
        "TA056 年更换次数上限为8次",
        "TA055 参考年更换次数上限为8次",
        "TA055 年更换次数上限为8次，TA033 年更换次数上限为10次",
    ],
)
def test_no_default_upper_bound_or_borrowed_device(extra):
    _, r = project(LINES[:-1] + [extra])
    assert r["sandbox"]["status"] == "needs_evidence"
    assert not r["sandbox"]["plans"]
    assert r["checks"][0]["status"] == "conflict"


def test_insufficient_maximum_and_no_adjustment_are_distinct():
    _, low = project(LINES[:-1] + ["TA055 年更换次数上限为5次"])
    assert low["sandbox"]["status"] == "infeasible"
    assert not low["sandbox"]["plans"]
    _, met = project(LINES[:-2] + ["TA055 年削减目标为90kg/年"])
    assert met["sandbox"]["status"] == "capacity_met"
    assert met["sandbox"]["plans"] == []


def test_two_pages_keep_two_values_with_conditional_scope_hypothesis():
    idx, doc = sample(LINES[:3] + ["本项目活性炭填充量为3t。", "一次充填量约为0.366t。"])
    doc["facts"] = [at(idx, 4, "fill_kg", 3000, "未注明"), at(idx, 5, "fill_kg", 366, "一次装填")]
    saved = deepcopy(doc)
    g, r = compile_review([doc], {"UX": idx})
    assert doc == saved
    assert sorted(c.value for c in compile_ledger(g).claims.values()) == [366, 3000]
    assert not compile_ledger(g).constraints
    (diagnostic,) = r["diagnostics"]
    assert [h["kind"] for h in diagnostic["hypotheses"]] == [
        "ScopeBridgeAssumption",
        "ClaimError",
        "ClaimError",
    ]
    assert [e["page"] for e in diagnostic["evidence"]] == [4, 5]
    assert not r["sandbox"]["plans"] and "逐箱" in r["sandbox"]["reason"]


def test_ignore_candidates_and_preserve_single_bed_and_assembly():
    idx, doc = sample(LINES[:3] + ["单级120kg", "整套240kg", "4次/年", "年用量960kg"])
    doc["facts"] = [
        at(idx, 4, "fill_kg", 120, "单级", facility="TA110"),
        at(idx, 5, "fill_kg", 240, "整套", facility="TA110"),
        at(idx, 6, "times_per_year", 4, "年频次", facility="TA110"),
        at(idx, 7, "annual_kg", 960, "年用量", facility="TA110"),
    ]
    doc["candidates"] = [at(idx, 5, "fill_kg", 700, "整套", facility="TA110")]
    graph, r = compile_review([doc], {"UX": idx})
    assert r["metrics"]["observations"] == 4 and not r["diagnostics"]
    assert r["checks"][0]["formula"]["values"] == [240, 4, 960]
    assert not any(c.value == 700 for c in compile_ledger(graph).claims.values())


def test_cross_document_recheck_only_when_quoted_design_is_identified():
    a, da = sample(LINES[:3] + ["全厂废炭合计790 kg/年"])
    b, db = sample(["竣工环境保护验收报告", *LINES[1:3], "环评理论产量790 kg/年"], "UY")
    da["facts"] = [at(a, 4, "waste_kg_y", 790, "合计")]
    db["facts"] = [at(b, 4, "waste_kg_y", 790, "环评理论产量", role="环评转引")]
    indexes = {"UX": a, "UY": b}
    _, r = compile_review([da, db], indexes)
    (check,) = r["checks"]
    assert check["kind"] == "quote" and [e["code"] for e in check["evidence"]] == ["UX", "UY"]
    db["facts"][0]["role"] = "预计达产"
    assert not compile_review([da, db], indexes)[1]["checks"]
    db["company"] = "其他企业有限公司"
    with pytest.raises(ValueError):
        compile_review([da, db], indexes)


def test_source_hash_and_page_fail_closed():
    idx, doc = sample(LINES)
    with pytest.raises(ValueError):
        compile_review([dict(doc, sha256="e" * 64)], {"UX": idx})
    doc["facts"][0]["page"] = 200
    with pytest.raises(ValueError):
        compile_review([doc], {"UX": idx})


def test_repeated_explicit_facility_has_hard_conflict_but_different_unit_does_not():
    idx, doc = sample(LINES[:3] + ["TA155整套装填120kg", "TA155整套装填240kg"])
    doc["facts"] = [
        at(idx, 4, "fill_kg", 120, "整套", facility="TA155"),
        at(idx, 5, "fill_kg", 240, "整套", facility="TA155"),
    ]
    _, r = compile_review([doc], {"UX": idx})
    assert r["metrics"]["conflicts"] == 1
    assert [item["kind"] for item in r["diagnostics"][0]["hypotheses"]] == ["ClaimError", "ClaimError"]
    doc["facts"][0]["scope"] = "单级"
    assert not compile_review([doc], {"UX": idx})[1]["diagnostics"]
