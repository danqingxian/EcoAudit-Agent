"""Read-only checks on the registered local originals. Samples never count as blind holdouts."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.core.domain_registry import digest, load_domain
from ecoaudit.core.operations import run_demo
from ecoaudit.reason.lifecycle import build_lifecycle_ledger
from ecoaudit.studio.manual import _read
from ecoaudit.tracer import check_finding

OUTPUT = ROOT / "out" / "verigraph"


def originals(prefix):
    result = {}
    for stage, suffix in (("eia", "EIA"), ("acceptance", "SPEC")):
        code = prefix + suffix
        idx, revision = _read(ROOT / "out" / (code+"_assets.json"), code, ROOT / "reports")
        result[stage] = idx
    return result


def original_gate(docs):
    indexes = {d.project_code: d for d in docs.values()}
    paths = {code: ROOT / "reports" / doc.source_pdf for code, doc in indexes.items()}
    rows = [dict(project_code=code, sha256=indexes[code].source_sha256, asset_id=code+aid,
                 quote=text, value=value, field="fill_kg", unit="kg")
            for code, aid, text, value in (
                ("AEIA", "_P034_TXT_L015", "项目吸附箱活性炭填装量共计为 2.7 吨", 2700),
                ("ASPEC", "_P059_TXT_L011", "活性炭总装填质量为4332kg", 4332))]
    finding = dict(domain_id="eco_eia", evidence=rows, comparison_scope="project",
                   standard_reference="环办环评函〔2020〕688号 第8条",
                   standard_context=dict(region="浙江省", industry="金属家具制造", as_of="2024-11-30",
                                         medium="废气", sector_list=False),
                   calculation=dict(expression="e1 - e0", result=1632, unit="kg"))
    result = check_finding(finding, indices=indexes, originals=paths)
    assert result["passed"] and all(result["checks"].values()), result
    return result


def snapshot(docs, prefix, day):
    from ecoaudit.ontology.flow import extract_flow
    from ecoaudit.ontology.graph_store import build_graph, summary, replay, workspace, resolve_snapshot
    from ecoaudit.ontology.snapshots import export_jsonld, export_cypher
    flows = [extract_flow(d, ROOT / "reports" / d.source_pdf) for d in docs.values()]
    graph = build_graph(docs, flows=flows)
    store = workspace(ROOT / "out", docs)
    # A validation pass cannot discard reviewed semantic edits.
    version = store.head()
    if version is None:
        version = store.save(graph, reason="经原件核验的四层图谱")
    pinned = store.load(version)
    assert resolve_snapshot(pinned, {})["seed_hash"] == pinned.graph["standards_version"]
    ledger = replay(docs, store, version)
    assert ledger.checks() == build_lifecycle_ledger(docs).checks()
    assert set(summary(pinned)["layers"]) == {"L1","L2","L3","L4"}
    for suffix, export in (("jsonld",export_jsonld), ("cypher.json",export_cypher)):
        (OUTPUT / (prefix+"-"+version[:12]+"."+suffix)).write_text(
            json.dumps(export(pinned), ensure_ascii=False, allow_nan=False), encoding="utf8")
    info = summary(pinned)
    print(prefix, version[:12], info["layers"], [v["status"] for v in info["flow_checks"].values()])
    return info


def verify_flow_and_standards():
    import os
    from ecoaudit.ontology.flow import extract_flow
    from ecoaudit.ontology.graph_store import build_graph
    from ecoaudit.ontology.standard_resolver import resolve_standard
    from ecoaudit.parser.loader import index_any
    path = Path(os.environ.get("NJ_PDF", ROOT.parent/"code"/"ecoaudit"/"reports"/"南京_转向器项目报告表.pdf"))
    idx, _ = index_any(path, "NJ")
    raw = extract_flow(idx, path)
    graph = build_graph({"eia":idx},flows=[raw])
    report = graph.graph["flows"]["NJ"]
    assert report["flow_edges"] > 0
    print("Nanjing", report["nodes"], report["flow_edges"], report["status"])
    review = resolve_standard(dict(region="浙江省", industry="金属家具制造", process="工业涂装",
                                   as_of="2024-11-30", medium="废气", mode="有组织", monitor="排气筒",
                                   pollutant="非甲烷总烃", special_area=False, provincial_sector_standard=False))
    assert len(review["candidates"]) == 7 and all(len(c["steps"]) == 6 for c in review["candidates"])
    return dict(nanjing=report, standards_fixture=review)


def run(day):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    report = {"day": day, "originals": {}, "synthetic": {}}
    for prefix in "AG":
        docs = originals(prefix)
        ledger = build_lifecycle_ledger(docs)
        checks = ledger.checks()
        assert len(checks) == 2 and all(c["status"] == "consistent" for c in checks)
        assert all(c.spec for c in ledger.constraints.values())
        assert [(c["lhs"], c["rhs"]) for c in checks] == [(2700,2700) if prefix=="A" else (525,521)]*2
        row = report["originals"][prefix] = dict(checks=checks, observations=len(ledger.lifecycle["observations"]),
                                                  version=ledger.lifecycle["domain_version"],
                                                  documents={k: d.source_sha256 for k,d in docs.items()})
        if prefix == "A":
            row["gate"] = original_gate(docs)
        if day >= 4:
            row["snapshot"] = snapshot(docs, prefix, day)
        print(prefix, row["observations"], [(c["lhs"], c["rhs"]) for c in checks])
    for domain_id in ("mfg_bom_audit", "gov_budget_audit"):
        data = report["synthetic"][domain_id] = run_demo(domain_id)
        assert all(r["status"] == r["expected"] and r["passed"] and all(r["checks"].values()) for r in data)
        print(domain_id, [r["status"] for r in data])
    if day >= 4:
        report.update(verify_flow_and_standards())
    output = OUTPUT / f"day{day}.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    print(output.name, digest(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--day", type=int, choices=[3, 4], default=3)
    run(**vars(parser.parse_args()))
