"""Opt-in text-only Nexent reader. Replay a local, previously sealed public batch."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))


def reader():
    from scripts.nexent_extraction import NexentExtractor
    from scripts.phase2_semantic import CellReader

    return CellReader(NexentExtractor())


def run(folder, target):
    from ecoaudit.parser.semantic_cells import enrich
    from ecoaudit.ontology.intake_graph import compile_review
    from ecoaudit.ontology.graph_store import compile_ledger
    from mcp_servers.review_mcp import _loader
    from scripts.phase2_first import seal, sha

    file = folder / "result.json"
    if sha(file) != (folder / "result.sha256").read_text("utf8"):
        raise ValueError("原有记录与封存指纹不符")
    state = json.loads(file.read_text("utf8"))
    roots = list((folder / "private-intake").glob("*/r1.json"))
    if len(roots) != 1 or not state["documents"] or state["revision"] != 1:
        raise ValueError("请选择一个独立批次的第一版")
    root = roots[0].parent
    scope, load = _loader(root, state["documents"])
    client = reader()
    target.mkdir(parents=True, exist_ok=False)
    for doc in state["documents"]:
        code = doc["code"]
        index = scope.load(code, load)

        def key(f):
            return f["page"], f["field"], f["unit"], f["value"]

        old = {key(f) for f in doc["facts"]}
        enrich(index, root / (code + doc["suffix"]), client, doc)
        selected = [f for f in doc["facts"] if f.get("provenance") == "semantic_verified"]
        graph, review = compile_review([doc], {code: index})
        observations = compile_ledger(graph).lifecycle["observations"]
        matched = [
            f
            for f in selected
            if any(
                f["ids"] == r["ids"]
                and f["value"] == r["value"]
                and f["unit"] == r["unit"]
                and f["scope"] == r["scope"]
                for r in observations
            )
        ]
        seal(
            target / (code + ".json"),
            dict(
                sha256=doc["sha256"],
                reader=doc["semantic"],
                retained=len(selected),
                in_ledger=len(matched),
                new_quantities=len({key(f) for f in matched} - old),
                calculations=review["metrics"]["checks"],
            ),
        )
        print(code, doc["semantic"]["calls"], len(selected), len(matched), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("target", type=Path)
    p.add_argument("--allow-nexent-text", action="store_true", required=True)
    args = p.parse_args()
    run(args.folder, args.target)
