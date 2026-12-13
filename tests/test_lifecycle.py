from pathlib import Path

import pytest

from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.reason.builders import build_ledger, build_lifecycle_ledger
from ecoaudit.reason.ledger import Ledger


def document(code, lines, title="测试有限公司年产四万吨涂料技改项目"):
    doc = AssetIndex(code, code+".pdf", 1, source_sha256=code[0].lower()*64)
    for n, text in enumerate(["项目名称：" + title, *lines], 1):
        doc.add(Asset(f"{code}_P001_TXT_L{n:03}", 1, "TXT", text, []))
    return doc


def test_multi_outlet_entry_and_conflicting_source_claims():
    doc = document("A", ["DA001 活性炭装填量为3500kg。", "DA002 活性炭装填量为3500kg。",
                         "DA001 活性炭装填量为3501kg。"])
    ledger = build_ledger(doc)
    rows = ledger.lifecycle["observations"]
    assert rows[0]["var"] == rows[2]["var"] != rows[1]["var"]
    assert len(ledger.claims) == 3
    assert ledger.diagnose()["inconsistent_clusters"] == 1
    assert [d["code"] for d in ledger.lifecycle["pending"]] == ["A"]
    assert all(v.address["project"] and v.address["outlet"] for v in ledger.vars.values())


def test_four_stages_and_distinct_versions():
    docs = [document(k, ["DA003 活性炭装填量为3500kg。"]) for k in "ABCDE"]
    stages = ["eia", "procurement", "permit", "acceptance", "eia"]
    ledger = build_lifecycle_ledger(list(zip(stages, docs)))
    assert len(ledger.vars) == 5
    assert [len(s["documents"]) for s in ledger.lifecycle["stages"]] == [2, 1, 1, 1]
    assert {v.address["stage"] for v in ledger.vars.values()} == set(stages)
    assert ledger.graph()["lifecycle"]["observations"][3]["nature"] != "实测"


def test_no_join_on_title_mismatch_duplicate_source_or_wrong_stage():
    doc = document("A", ["环境影响报告表"])
    for pair in ({"eia": doc, "permit": document("B", [], title="别的有限公司年产四万吨涂料技改项目")},
                 {"eia": doc, "acceptance": document("AA", [])},
                 {"acceptance": doc}, {"foo": doc}, {}):
        with pytest.raises(ValueError):
            build_lifecycle_ledger(pair)


def test_undefined_arithmetic_is_not_consistency_or_conflict():
    ledger = Ledger()
    ledger.var("n", "批次")
    ledger.observe("n", 0, "zero", 1, "text")
    ledger.relate("m", "每批", "1/n", ["n"], "eq", lambda v: (1 / v["n"], 1))
    assert ledger.checks()[0]["status"] == "unknown"
    assert ledger.evaluate(frozenset())[-1][0][1] is None


def _verified(prefix):
    from ecoaudit.studio.manual import _read
    docs = {}
    for stage, suffix in (("eia", "EIA"), ("acceptance", "SPEC")):
        code = prefix + suffix
        path = Path("out", code + "_assets.json")
        if not path.exists():
            pytest.skip("requires local original and asset index " + code)
        docs[stage], _ = _read(path, code, Path("reports"))
    ledger = build_lifecycle_ledger(docs)
    assert [s["status"] for s in ledger.lifecycle["stages"]] == ["available", "missing", "missing", "available"]
    assert all(docs[r["stage"]].exists(a) for r in ledger.lifecycle["observations"] for a in r["ids"])
    assert all(len({ledger.vars[v].address["stage"] for v in c.vars}) == 1 for c in ledger.constraints.values())
    return ledger


def test_same_title_cannot_override_conflicting_project_numbers():
    a = document("A", ["项目代码：2303-331082-07-02-713053"])
    b = document("B", ["项目代码：2303-331082-07-02-713054"])
    with pytest.raises(ValueError, match="项目代码"):
        build_lifecycle_ledger({"eia": a, "acceptance": b})


def test_same_outlet_across_reporting_periods_keeps_distinct_values():
    a = document("A", ["2023年度", "DA003 活性炭装填量为3500kg。",
                        "2024年度", "DA003 活性炭装填量为3600kg。"])
    ledger = build_lifecycle_ledger({"eia": a})
    first, second = ledger.lifecycle["observations"]
    assert first["var"] != second["var"]
    assert first["period"][0] == ("2023",) and second["period"][0] == ("2024",)


def test_weiqiang_design_reference_does_not_become_as_built():
    ledger = _verified("A")
    assert {e["outlet"] for e in ledger.lifecycle["links"]} == {"DA001", "DA002"}
    totals = {(r["stage"], r["nature"], r["value"]) for r in ledger.lifecycle["observations"]
              if r["field"] == "fill_kg" and r["scope"] == "合计"}
    assert totals == {("eia", "环评设计", 2700), ("acceptance", "转引设计", 4332)}
    assert all(r["outlet_or_facility"] != "DA002" for r in ledger.lifecycle["observations"])
    assert [(c["lhs"], c["rhs"]) for c in ledger.checks()] == [(2700, 2700)] * 2


def test_dahua_no_copy_of_combined_waste_or_single_box_into_outlets():
    ledger = _verified("G")
    rows = ledger.lifecycle["observations"]
    assert [(r["address"]["facility"], r["address"]["outlet"], r["value"]) for r in rows
            if r["field"] == "fill_kg" and r["stage"] == "eia"] == [
                ("TA003", "DA003", 3500), ("TA004", "DA004", 3500)]
    assert [(r["value"], r["outlet_or_facility"]) for r in rows if r["field"] == "waste_kg_y"] == [(9542, "")]
    assert any(r["nature"] == "设备规格" and r["value"] == 1000 and not r["outlet_or_facility"] for r in rows)
    assert [(c["lhs"], c["rhs"]) for c in ledger.checks()] == [(525, 521)]*2
    a, b = ledger.constraints.values()
    assert set(a.vars).isdisjoint(b.vars)
    assert all(not ledger.vars[k].address["shared"] for k in [*a.vars, *b.vars])
