"""Opt-in local Nexent residual evaluation. Raw proposals stay under ignored out/."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from ecoaudit.ontology.graph_store import workspace
from ecoaudit.ontology.governance import stage_candidates
from ecoaudit.ontology.mining import mine_candidates
from scripts.validate_verigraph import originals, OUTPUT


def run(prefix, chunks=8, *, publish=False):
    from scripts.nexent_extraction import NexentExtractor
    documents = originals(prefix)
    indexes = {d.project_code:d for d in documents.values()}
    store = workspace(ROOT/"out",documents)
    graph = store.load()
    v = graph.graph["snapshot_version"]
    model = NexentExtractor()
    data = mine_candidates(indexes,graph,llm=model,max_chunks=chunks)
    stats = data["stats"]
    rules = mine_candidates(indexes,graph)
    assert stats["rule_only"] == len(rules["candidates"])
    assert stats["candidates"] == stats["rule_only"] + stats["net_new"]
    assert stats["net_new"] == sum(r["channel"]=="llm" for r in data["candidates"])
    assert all(not r["channel"]=="llm" or r["confidence"] < .95 for r in data["candidates"])
    data.update(previous=v, model_completed=model.completed, chunks_per_document=chunks)
    changes = stage_candidates(graph,indexes,data["candidates"])
    data.update(changes=changes)
    if publish and stats["llm_errors"] == 0:
        data["version"] = store.save(graph,parent=v,actor="PhyReg-Onto",reason="盲区定向抽取，模型补充项仅待审")
    OUTPUT.mkdir(exist_ok=True,parents=True)
    (OUTPUT/f"residual-{prefix}.json").write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    print(prefix,stats,changes,flush=True)


if __name__=="__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks",type=int,choices=range(6,11),default=8)
    ap.add_argument("--publish",action="store_true")
    ap.add_argument("--use-nexent",action="store_true",required=True)
    args = ap.parse_args()
    for p in "AG":
        run(p,args.chunks,publish=args.publish)
