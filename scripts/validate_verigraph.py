"""Replay registered originals. --publish writes local semantic snapshots, never human decisions."""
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
    from ecoaudit.ontology.mining import mine_candidates
    flow_pairs = [r for r in mine_candidates({"NJ": idx}, graph)["candidates"] if r["channel"] == "flow"]
    assert any("喷漆" in r["source"] and "水帘" in r["target"] and r["figure_ids"] for r in flow_pairs)
    print("Nanjing", report["nodes"], report["flow_edges"], report["status"])
    review = resolve_standard(dict(region="浙江省", industry="金属家具制造", process="工业涂装",
                                   as_of="2024-11-30", medium="废气", mode="有组织", monitor="排气筒",
                                   pollutant="非甲烷总烃", special_area=False, provincial_sector_standard=False))
    assert len(review["candidates"]) == 7 and all(len(c["steps"]) == 6 for c in review["candidates"])
    return dict(nanjing=report, flow_candidates=flow_pairs, standards_fixture=review)


def semi_automatic(docs, *, use_nexent=False, publish=False):
    from ecoaudit.ontology.graph_store import workspace, compile_ledger, summary
    from ecoaudit.ontology.operations import ProjectSession
    from ecoaudit.ontology.governance import proposal_rows
    from ecoaudit.ontology.snapshots import SnapshotStore, export_jsonld, export_cypher
    from ecoaudit.studio.lifecycle import render_timeline
    from ecoaudit.ontology.phyreg_aligner import diagnose_graph
    indexes = {d.project_code:d for d in docs.values()}
    prefix = docs["eia"].project_code[0]
    live = workspace(ROOT/"out",docs)
    store = live
    if not publish:
        from tempfile import TemporaryDirectory
        temp = TemporaryDirectory()
        store = SnapshotStore(Path(temp.name))
        source = live.load()
        source.graph.pop("snapshot_version")
        store.save(source,reason="隔离验证")
    client = None
    if use_nexent:
        from scripts.nexent_extraction import NexentExtractor
        client = NexentExtractor()
    session = ProjectSession(store,indexes,llm=client)
    version = store.head()
    reference = session.mine(version,max_chunks=0,limit=1)["stats"]
    expanded = session.expand(version,max_chunks=2 if use_nexent else 0)
    current = expanded["version"]
    graph = store.load(current)
    ledger = compile_ledger(graph)
    for suffix, export in (("jsonld", export_jsonld), ("cypher.json", export_cypher)):
        (OUTPUT / (prefix+"-"+current[:12]+"."+suffix)).write_text(
            json.dumps(export(graph), ensure_ascii=False, allow_nan=False), encoding="utf8")
    assert len(ledger.lifecycle["semantic"]) == expanded["review"]["status_counts"].get("auto",0) + expanded["review"]["status_counts"].get("approved",0)
    ranked = session.align(current)
    trace = diagnose_graph(graph,indexes)
    assert trace["preserved_claims"] == len(ledger.claims)
    assert set(trace["preserved_ids"]) == {k for r in ledger.lifecycle["observations"] for k in r["ids"]}
    if prefix == "A":
        check = next(c for c in trace["comparisons"] if c["supplementary_ids"])
        def order(side):
            return next(r["rank"] for r in check[side] if r["kind"]=="ScopeBridgeAssumption")
        assert order("before") > order("after")
        assert any(item["kind"]=="ClaimError" for item in check["after"])
    if prefix == "G":
        assert len(trace["comparisons"])>=2 and all(x["status"]=="incomparable" for x in trace["comparisons"])
    proposals = proposal_rows(graph, include_auto=True)
    assert all(r["status"]!="auto" for r in proposals if r["channel"]=="llm")
    preview = render_timeline(ledger.graph())
    assert current in preview and preview.count("待补证")==2
    (OUTPUT/(prefix+"-day5.html")).write_text(preview,encoding="utf8")
    print(prefix,"rules",reference["candidates"],"expansion",expanded["stats"],expanded["review"],flush=True)
    if not publish:
        temp.cleanup()
    return dict(reference=reference, expansion=expanded, snapshot=summary(graph), alignment=ranked, trace=trace,
                llm_completed=client.completed if client else 0,
                proposals=[{k:r[k] for k in ("id","status","ids","relation","channel","source","target")}
                           for r in proposals])


def broader_checks():
    from ecoaudit.reason.builders import build_ledger
    from ecoaudit.ontology.graph_store import build_graph, compile_ledger
    from ecoaudit.ontology.phyreg_aligner import diagnose_ledger, align_graph
    from ecoaudit.ontology.mining import mine_candidates
    from ecoaudit.ontology.governance import stage_candidates
    h,_ = _read(ROOT/"out"/"HN266_assets.json","HN266",ROOT/"reports")
    monthly = diagnose_ledger(build_ledger(h),h)
    mist = next(r for r in monthly["conflicts"] if r["id"]=="F_mist")
    assert (mist["lhs"],mist["rhs"]) == (170.948,159)
    hg = build_graph({"eia":h})
    hn = mine_candidates({"HN266":h},hg)
    hn["distribution"] = stage_candidates(hg,{"HN266":h},hn.pop("candidates"))
    print("HN266",hn["distribution"],"F_mist",mist["lhs"],mist["rhs"])
    cases = {}
    for p in "FHIJK":
        docs = originals(p)
        single = [len(compile_ledger(build_graph({s:d})).claims) for s,d in docs.items()]
        try:
            g = build_graph(docs)
        except ValueError as exc:
            if p!="K" or "项目代码不同" not in str(exc):
                raise
            cases[p] = dict(individual=single, status="unmerged",reason=str(exc))
        else:
            ledger = compile_ledger(g)
            assert len(ledger.claims)==sum(single)
            cases[p] = dict(individual=single,status="joined",claims=len(ledger.claims),
                            checks=len(ledger.checks()),candidates=len(align_graph(g)))
    return dict(extra_pairs=cases, huainan=monthly, huainan_mining=hn)


def run(day, *, use_nexent=False, publish=False):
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
        if day >= 5:
            row["phyreg"] = semi_automatic(docs,use_nexent=use_nexent,publish=publish)
        print(prefix, row["observations"], [(c["lhs"], c["rhs"]) for c in checks])
    for domain_id in ("mfg_bom_audit", "gov_budget_audit"):
        data = report["synthetic"][domain_id] = run_demo(domain_id)
        assert all(r["status"] == r["expected"] and r["passed"] and all(r["checks"].values()) for r in data)
        print(domain_id, [r["status"] for r in data])
    if day >= 4:
        report.update(verify_flow_and_standards())
    if day >= 5:
        report.update(broader_checks())
        report["published"] = publish
    output = OUTPUT / f"day{day}.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    print(output.name, digest(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--day", type=int, choices=[3, 4, 5], default=3)
    parser.add_argument("--use-nexent",action="store_true", help="Call the local model on public excerpts")
    parser.add_argument("--publish",action="store_true", help="Save proposals locally for human review")
    run(**vars(parser.parse_args()))
