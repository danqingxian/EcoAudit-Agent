"""Count pinned graph observations, reproducible findings and distinct scope limitations."""

from collections import Counter
from decimal import Decimal
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from phase2_first import seal
from phase2_score import specs, UNITS
from ecoaudit.ontology.graph_store import compile_ledger
from ecoaudit.ontology.snapshots import SnapshotStore
from ecoaudit.review_gate import verify
from mcp_servers.review_mcp import _loader


def count(label, idx, observations):
    gold = [x for x in specs() if x[0] == label]
    hits = 0
    for _, page, field, value, tag in gold:
        metric = "removed_kg_y" if field == "removal_kg_y" else field
        if any(
            f["field"] == metric
            and f["document"] == idx.project_code
            and f["page"] == page
            and f["unit"] == UNITS[field]
            and Decimal(str(f["value"])) == Decimal(str(value))
            and (not tag or tag == f.get("facility") or tag in f["scope"])
            and not (tag == "合计" and f["facility"])
            and f["ids"]
            and all(idx.exists(i) for i in f["ids"])
            and any(idx.get(i).page == page for i in f["ids"])
            for f in observations
        ):
            hits += 1
    return dict(selected=len(gold), anchored=hits)


def score(path):
    keys = {
        d["sha256"]: Path(d["file"]).stem
        for d in json.loads((ROOT / "docs/phase2-samples.json").read_text("utf8"))
    }
    data = json.loads(path.read_text("utf8"))
    scope, load = _loader(path.parent, data["documents"])
    idx = scope.indexes(load)
    output = []
    for p in data["projects"]:
        a = p["audit"]
        graph = SnapshotStore(path.parent / "graphs" / a["graph"]).load(a["snapshot"])
        obs = compile_ledger(graph).lifecycle["observations"]
        docs = [d for d in data["documents"] if d["code"] in p["codes"]]
        refs = {d["code"]: idx[d["code"]] for d in docs}
        anchored = {d["sha256"]: count(keys.get(d["sha256"]), refs[d["code"]], obs) for d in docs}
        gates = []
        for f in a["findings"]:
            result = verify(f, refs, docs, a["references"])
            gates.append(
                dict(id=f["id"], category=f["category"], status=result["status"], checks=result["checks"])
            )
        output.append(
            dict(
                anchors=anchored,
                metrics=a["metrics"],
                screens=Counter(r["screen"] for r in a["findings"] if r.get("screen")),
                plans=len(a["sandbox"]["plans"]),
                gates=gates,
            )
        )
    return output


if __name__ == "__main__":
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("snapshot", type=Path)
    cmd.add_argument("output", type=Path)
    args = cmd.parse_args()
    result = score(args.snapshot)
    seal(args.output, result)
    for item in result:
        print(
            list(item["anchors"].values()),
            item["metrics"]["checks"],
            item["screens"],
            Counter(r["status"] for r in item["gates"]),
            [r["id"] for r in item["gates"] if r["status"] == "拒绝"],
        )
