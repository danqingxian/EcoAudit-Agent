import json
from pathlib import Path

import pytest
import networkx as nx

from ecoaudit.ontology.graph_store import build_graph, compile_ledger
from ecoaudit.ontology.phyreg_aligner import align_graph, diagnose_graph, diagnose_ledger, score_alignment
from ecoaudit.reason.builders import build_ledger
from ecoaudit.reason.ledger import Ledger, ScopeBridgeAssumption
from ecoaudit.studio.manual import _read


def test_one_fit_cannot_hide_two_violations():
    observations = [dict(lhs=5, rhs=5), dict(lhs=7, rhs=5), dict(lhs=3, rhs=6, op="ge")]
    result = score_alignment(.95, observations)
    assert result["status"] == "candidate" and result["score"] < .95
    assert result["robust_loss"] == pytest.approx((0 + 1.5 + 2.5) / 3, abs=1e-6)
    assert [r["residual"] for r in result["residuals"]] == [0, 2, 3]
    assert score_alignment(.95, [dict(lhs=7, rhs=5, op="ge")])["status"] == "auto"


def test_incomplete_coverage_or_weak_identity_cannot_auto_confirm():
    missing = dict(lhs=4, rhs=None, weight=3)
    item = dict(lhs=5, rhs=5)
    assert score_alignment(1, [item, missing])["q"] == .25
    assert score_alignment(1, [item, missing])["status"] == "candidate"
    assert score_alignment(1, [missing])["robust_loss"] is None
    assert score_alignment(1, [])["status"] == "candidate"
    assert score_alignment(.5, [item])["status"] == "candidate"
    with pytest.raises(ValueError):
        score_alignment(.8, [dict(lhs=0, rhs=1, tolerance=0)])


def test_true_arithmetic_conflict_cannot_be_waived_by_scope():
    ledger = Ledger("T")
    for key, value in (("a", 1), ("b", 2), ("total", 9)):
        ledger.var(key, key, "kg")
        ledger.vars[key].address = dict(document="DOC", stage="eia", metric="mass", scope="合计", project="T")
        ledger.observe(key, value, key, 1, "text")
    ledger.relate("physical", "合计", "a+b=total", ["a", "b", "total"], "eq",
                  lambda v: (v["a"]+v["b"], v["total"]))
    with pytest.raises(ValueError):
        ledger.relate_scope("excuse", "a", "b", ScopeBridgeAssumption(("a", "b"), "无口径差异", .2))
    result = diagnose_ledger(ledger)
    assert result["conflicts"][0]["status"] == "conflict"
    assert {r["kind"] for r in result["rankings"]} == {"ClaimError"}
    assert {c.value for c in ledger.claims.values()} == {1, 2, 9}


def test_only_applied_synonyms_support_process_identity():
    g = nx.MultiDiGraph(project="T", domain_id="eco_eia", domain_version="1", kg_version="KG_test")
    for process, code, stage in [("注塑", "X", "eia"), ("注射成型", "Y", "acceptance")]:
        g.add_node("route:"+code, kind="Route", layer="L2", status="observed", document=code,
                   stage=stage, process=process, facility="", outlet="DA007", ids=[code])
    for key, name in (("a", "注塑"), ("b", "注射成型")):
        g.add_node(key, kind="Process", layer="L2", document="X", label=name)
    g.add_edge("a", "b", relation="SYNONYM", decision="pending", ids=["X_alias"])
    assert not align_graph(g)
    g.edges["a", "b", 0]["decision"] = "approved"
    result, = align_graph(g)
    assert result["features"]["synonym"] and "X_alias" in result["ids"]
    assert result["status"] == "candidate" and result["q"] == 0


def _original(code):
    path = Path("out", code + "_assets.json")
    if not path.exists():
        pytest.skip("requires local original and asset index " + code)
    return _read(path, code, Path("reports"))[0]


@pytest.mark.parametrize("prefix", ["A", "G"])
def test_cross_stage_review_preserves_raw_sources_and_order(prefix):
    docs = {"eia": _original(prefix+"EIA"), "acceptance": _original(prefix+"SPEC")}
    g = build_graph(docs)
    ranked = [r for r in align_graph(g) if r["rank"] == 1]
    assert len(ranked) == (2 if prefix == "A" else 4)
    assert all(r["outlet"] == r["target_outlet"] and r["status"] == "candidate" for r in ranked)
    assert any(r["residuals"] and r["q"] > 0 for r in ranked)
    untouched = compile_ledger(g).graph()
    result = diagnose_graph(g, {d.project_code: d for d in docs.values()})
    json.dumps(result, allow_nan=False)
    assert untouched == compile_ledger(g).graph()
    if prefix == "A":
        item, = result["comparisons"]
        assert item["status"] == "review"
        assert (item["left"]["value"], item["right"]["value"]) == (2700, 4332)
        assert item["supplementary_ids"] == ["ASPEC_P059_TXT_L010"]
        assert item["before"][2]["kind"] == item["after"][0]["kind"] == "ScopeBridgeAssumption"
        assert item["before"][0]["kind"] == item["after"][1]["kind"] == "ClaimError"
        assert diagnose_graph(g, {})["comparisons"][0]["after"] == item["before"]
        assert item["after"][0]["cost"] < item["before"][2]["cost"]
        assert not any("ASPEC_P059_TXT_L010" in m["ids"] for d in item["before"] for m in d["members"])
    else:
        assert len(result["comparisons"]) == 2
        for item in result["comparisons"]:
            assert item["status"] == "incomparable" and not item["before"] and not item["after"]
            assert (item["left"]["value"], item["right"]["value"]) == (3500, 1000)


def test_huainan_mist_arithmetic_uses_existing_anchors():
    idx = _original("HN266")
    report = diagnose_ledger(build_ledger(idx), idx)
    conflict = next(c for c in report["conflicts"] if c["id"] == "F_mist")
    assert (conflict["lhs"], conflict["rhs"]) == (170.948, 159)
    assert [c["asset_id"] for c in conflict["citations"]] == [
        "HN266_P107_TBL2.3-3_ROW09", "HN266_P136_TXT_L001"]
    assert all(idx.exists(c["asset_id"]) for c in conflict["citations"])
    assert all(row["kind"] != "ScopeBridgeAssumption" for row in report["rankings"])
