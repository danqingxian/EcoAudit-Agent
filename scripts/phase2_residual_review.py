"""Opt-in Nexent ablation for the two previously cleared public reports only.

The reference figures come from already-opened pages. This is a regression
run. It compares newly evidenced columns separately from new quantities.
"""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ecoaudit.intake import analyse
from ecoaudit.ontology.intake_graph import compile_review
from ecoaudit.ontology.graph_store import compile_ledger
from ecoaudit.parser import semantic_cells, table_recovery
from ecoaudit.parser.loader import fingerprint, read_report
from scripts.phase2_semantic import CellReader, PUBLIC, PAGE_BUDGET
from scripts.nexent_extraction import NexentExtractor


def evaluate(directory):
    files = {key: directory / (key + ".pdf") for key in PUBLIC}
    if any(fingerprint(f) != PUBLIC[k] for k, f in files.items()):
        raise ValueError("公开样本不一致")
    model = NexentExtractor()
    transcript = dict(
        reader_sha256=fingerprint(Path(semantic_cells.__file__)),
        recovery_sha256=fingerprint(Path(table_recovery.__file__)),
        page_budget=PAGE_BUDGET,
        mode="residual, text only, previously opened",
        samples={},
    )

    def amount(x):
        return (x["page"], x["field"], x["value"], x["unit"])

    for key, path in files.items():
        idx, _, _ = read_report(path, "U" + PUBLIC[key][:15])
        if idx.source_sha256 != PUBLIC[key]:
            raise ValueError("原件发生变化")
        doc = analyse(idx)
        before = {amount(x) for x in doc["facts"]}
        completed = model.completed
        semantic_cells.enrich(idx, path, CellReader(model), doc, max_pages=PAGE_BUDGET)
        released = [x for x in doc["facts"] if x.get("provenance") == "semantic_verified"]
        graph, review = compile_review([doc], {idx.project_code: idx})
        graph_rows = compile_ledger(graph).lifecycle["observations"]
        matched = sum(
            any(
                (amount(r), r["scope"], r["ids"]) == (amount(x), x["scope"], x["ids"]) for r in graph_rows
            )
            for x in released
        )
        if matched != len(released):
            raise RuntimeError("验证通过的事实未保留在编译后的项目账本")
        transcript["samples"][key] = dict(
            same_scope_and_anchors_in_ledger=matched,
            checks=review["metrics"]["checks"],
            sha256=PUBLIC[key],
            completed=model.completed - completed,
            audit=doc["semantic"],
            distinct_new_page_quantities=len({amount(x) for x in released} - before),
            verified=[
                dict(
                    page=x["page"],
                    field=x["field"],
                    value=x["value"],
                    unit=x["unit"],
                    whole_plant="全厂" in x["scope"],
                    anchors=len(x["ids"]),
                )
                for x in released
            ],
        )
    return transcript


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--use-nexent", action="store_true", required=True)
    parser.add_argument("--pdf-dir", type=Path, default=ROOT / "out/phase2/incoming/singles")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("请换用新文件，保留原始测试结果")
    result = evaluate(args.pdf_dir)
    with args.output.open("x", encoding="utf8", newline="\n") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write("\n")
    for key, item in result["samples"].items():
        print(key, item["audit"], item["verified"])
    if any(
        r["audit"]["errors"] or r["completed"] != r["audit"]["calls"] for r in result["samples"].values()
    ):
        raise SystemExit("请求未全部成功，失败项已记录")
