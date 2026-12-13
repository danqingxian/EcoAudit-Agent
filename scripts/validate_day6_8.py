"""Replay local public fixtures. No outbound model calls and no automatic human approvals."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from ecoaudit.core.operations import review_page,run_demo
from ecoaudit.ontology.graph_store import workspace
from ecoaudit.ontology.operations import ProjectSession
from ecoaudit.reason.major_change import pin_major_change
from ecoaudit.reason.sandbox_cases import CASES,prepare_case,load_case
from scripts.validate_verigraph import originals,OUTPUT

OUT, REPORTS = ROOT/"out",ROOT/"reports"


def review_changes(prefix,prepare):
    docs = originals(prefix)
    store = workspace(OUT,docs)
    version = store.head()
    session = ProjectSession(store,{i.project_code:i for i in docs.values()})
    if prepare:
        if version:
            session.inspect(version)
            g = store.load(version)
        else:
            from ecoaudit.ontology.graph_store import build_graph
            g = build_graph(docs)
        pin_major_change(g,docs)
        version = store.save(g,parent=version,actor="VeriGraph",reason="冻结三层变动核查依据")
    result = session.major_change(version)
    assert not result["coverage"]["complete"] and result["legal"]["determination"] is None
    assert result["legal"]["elements"]
    if prefix=="A":
        row, = [f for f in result["facts"] if f["subject"]=="冲床"]
        assert (row["before"]["value"],row["after"]["value"])==(20,12)
        assert any(f["category"]=="fill_kg" and f["after"]["nature"]=="转引设计" for f in result["facts"])
    else:
        assert sum(f["category"]=="fill_kg" and not f["comparable"] for f in result["facts"])==2
    print(prefix,version[:12],len(result["facts"]),dict(Counter(r["status"] for r in result["screening"])),
          dict(Counter(r["status"] for r in result["legal"]["elements"])),flush=True)
    return result


def check_live(result):
    q = "/sandbox?case={case}&mode={mode}&version={snapshot_version}".format(**result)
    with urlopen("http://127.0.0.1:8900/api"+q,timeout=50) as response:
        remote = json.load(response)
    assert remote==json.loads(json.dumps(result,allow_nan=False))
    with urlopen("http://127.0.0.1:8900"+q,timeout=50) as response:
        html = response.read().decode("utf8")
    assert remote["snapshot_version"] in html and "五重门禁" in html
    assert html.count("<section data-plan=")==max(1,len(result["pareto"]))
    assert all(r["asset_id"] in html for r in result["references"])


def residual_totals():
    data = [json.loads((OUTPUT/f"residual-{p}.json").read_text(encoding="utf8")) for p in "AG"]
    rows = [r for d in data for r in d["candidates"]]
    def distinct(model):
        return {(r["relation"],r["source"],r["target"]) for r in rows if (r["channel"]=="llm")==model}
    baseline, extra = distinct(False),distinct(True)
    totals = {k:sum(d["stats"][k] for d in data) for k in
              ("rule_only","net_new","candidates","llm_calls","llm_errors","llm_rejected","duplicates","llm_returned")}
    assert totals["llm_returned"]==totals["net_new"]+totals["llm_rejected"]+totals["duplicates"]
    assert all(d["model_completed"]==d["stats"]["llm_calls"] for d in data)
    totals.update(distinct_rule=len(baseline),distinct_new=len(extra-baseline),distinct_total=len(baseline|extra))
    print("residual",totals)
    return totals


def run(prepare=False,live=False,with_reports=False):
    OUTPUT.mkdir(exist_ok=True,parents=True)
    data = dict(sandbox={},major_change={})
    for case in CASES:
        v = prepare_case(OUT,REPORTS,case) if prepare else None
        for mode in (["base","upgrade"] if case=="demo" else ["base"]):
            r = load_case(OUT,REPORTS,case,mode,v)
            assert r["gate"]["passed"] and all(r["gate"]["checks"].values())
            assert all(p["verified"] for p in r["pareto"]+r["corrections"])
            if case=="demo":
                assert not r["corrections"][0]["physical_effect"]
                assert r["physical"]["values"]["W"]==1380
                assert r["repair"]["values"]["W"]==4127.4
                assert len(r["pareto"])==(2 if mode=="upgrade" else 1)
            elif case=="huainan":
                assert r["status"]=="infeasible" and not r["repair"] and not r["corrections"]
            else:
                assert all(r["physical"]["values"]["cap"+k]==525 for k in ("DA003","DA004"))
            if live:
                check_live(r)
            print(case,mode,r["status"],r["search"]["evaluated"],len(r["pareto"]),r["snapshot_version"][:12],flush=True)
            data["sandbox"][case+"_"+mode] = r
    for p in "AG":
        data["major_change"][p] = review_changes(p,prepare)
    for domain in ("mfg_bom_audit","gov_budget_audit"):
        assert all(r["passed"] and r["status"]==r["expected"] for r in run_demo(domain))
    if with_reports:
        data["residual"] = residual_totals()
        report = json.loads((OUT/"real_domains/validation.json").read_text(encoding="utf8"))
        assert report["summary"]["total"]==report["summary"]["gate_passed"]==129
        assert all(review_page(report,p)["rows"][0]["passed"] for p in report["projects"])
        data["public"] = report["summary"]
    (OUTPUT/"day6-8.json").write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--prepare",action="store_true",help="Create local case snapshots if needed")
    parser.add_argument("--live",action="store_true",help="Also check local HTTP interface on port 8900")
    parser.add_argument("--with-reports",action="store_true",help="Validate previous real OCR and Nexent runs")
    run(**vars(parser.parse_args()))
