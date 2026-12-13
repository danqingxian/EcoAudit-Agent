"""Frozen H evaluation, labelled F–K regression and matched-budget sampler audit."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from types import FunctionType

if __package__:
    from .holdout_freeze import (OUT, REPO, VAULT, REV, activate, check_sources,
                                 dump_once, frozen, graph_steps, sha, attempt)
else:
    from holdout_freeze import (OUT, REPO, VAULT, REV, activate, check_sources,
                                dump_once, frozen, graph_steps, sha, attempt)


def load_json(p):
    return json.loads(p.read_text("utf8"))


def sealed(folder):
    path = folder / "holdout_first_shot.json"
    receipt = load_json(folder / "first" / "receipt.json")
    if sha(path) != receipt["sha256"] or sha(folder / "first" / "plan.json") != receipt["plan"]:
        raise ValueError("First shot drift")
    trial = load_json(path)
    if trial["plan_sha256"] != receipt["plan"] or trial["revision"] != REV:
        raise ValueError("Wrong frozen experiment")
    return trial


def control(idx):
    from ecoaudit.parser.assets import AssetIndex
    # The frozen loader appends physical cells and logical rows, then optical lines.
    # Keep exactly the native line stream, including table-caption and text anchors.
    return AssetIndex(idx.project_code, idx.source_pdf, idx.n_pages,
                      [a for a in idx.assets if a.kind in ("TXT", "TBL") and "_OCR_" not in a.asset_id],
                      idx.source_sha256)


def model_free_routes(g, indexes):
    from ecoaudit.ontology.mining import mine_candidates, _residual
    # Observe the production selector before any model dispatch. Rebuilding
    # "covered" from deduplicated candidates would miss alternate anchors.
    def select(idx, covered, budget, **kwargs):
        _, counts = _residual(idx, covered, budget, **kwargs)
        return [], counts

    f = FunctionType(mine_candidates.__code__, dict(mine_candidates.__globals__, _residual=select))
    result = f(indexes, g, llm=object(), max_chunks=6)
    if result["stats"]["llm_calls"]:
        raise RuntimeError("Unexpected model dispatch")
    return result["candidates"], result["stats"]["routing"]


def semantic_only(graph):
    from ecoaudit.ontology.phyreg_aligner import align_graph

    # Isolate identity features in a private function namespace. Skip physical
    # ledger checks and the residual scorer, without altering production code.
    def identity(identity, constraints, *, identity_min, identity_sufficient, **options):
        return dict(score=identity, identity=identity,
                    status="auto" if identity_sufficient and identity >= identity_min else "candidate")

    f = FunctionType(align_graph.__code__, dict(align_graph.__globals__, score_alignment=identity,
                                               _route_checks=lambda ledger: defaultdict(list)))
    f.__kwdefaults__ = align_graph.__kwdefaults__
    return f(graph)


def doc_index_features(idx, stage):
    from ecoaudit.equipment import _inventory
    from ecoaudit.carbon_compare import extract
    from ecoaudit.reason.lifecycle import infer_stage
    result = dict(page_coverage=len({a.page for a in idx.assets if a.text.strip()}),
                  inferred=infer_stage(idx), source=idx.source_sha256)
    attempt(result, "inventory", lambda: len(_inventory(idx, stage == "acceptance")))
    rows = attempt(result, "rows", lambda: extract(idx, stage == "acceptance")) or []
    result["distinct"] = sorted({(r["page"], r["field"], r["value"]) for r in rows if r["ids"]})
    result["carbon"] = len(rows)
    result.pop("rows", None)
    return result


def compare(docs):
    from ecoaudit.equipment import compare_equipment
    from ecoaudit.carbon_compare import compare_carbon
    e, a = docs["eia"], docs["acceptance"]
    return dict(equipment=compare_equipment(e, a), carbon=compare_carbon(e, a))


def semantic(docs):
    from ecoaudit.ontology.graph_store import build_graph
    from ecoaudit.ontology.governance import stage_candidates
    indexes = {i.project_code: i for i in docs.values()}
    g = build_graph(docs)
    candidates, signals = model_free_routes(g, indexes)
    changes = stage_candidates(g, indexes, candidates, auto_threshold=.95)
    links = semantic_only(g)
    return dict(candidates=len(candidates), by_kind=dict(Counter(c["relation"] for c in candidates)),
                routed=sum(x["selected"] for x in signals.values()), changes=changes,
                pairs=len(links), auto=sum(x["status"] == "auto" for x in links),
                synonym_links=sum(bool(x["features"]["synonym"]) for x in links))


def final(row):
    diag = row.get("diagnosis", {})
    pairs = diag.get("comparisons", [])
    links = row.get("alignment", [])
    return dict(graph="graph" in row, pairs=len(links), auto=sum(x["status"] == "auto" for x in links),
                scored=sum(bool(x["q"]) for x in links),
                claims=diag.get("preserved_claims", 0), balances=len(diag.get("checks", [])),
                comparisons=len(pairs), ranked=sum(bool(x["before"]) for x in pairs),
                reranked=sum(x["before"] != x["after"] for x in pairs),
                eligible="gate" in row, verified=bool(row.get("gate", {}).get("passed")),
                blocked_by=sorted(row.get("errors", {})))


def document_layers(idx, stage, frozen_row):
    row = dict(native=doc_index_features(control(idx), stage), layout=doc_index_features(idx, stage),
               full=final(frozen_row))
    attempt(row, "semantic", lambda: semantic({stage: idx}))
    return row


def pair_layers(docs, paths, first=None, sample=None):
    from scripts.evaluate_paired import assess
    from ecoaudit.tracer import check_finding
    from copy import deepcopy
    data = {}
    if first is None:
        first = {}
        attempt(first, "analysis", lambda: graph_steps(first, docs, paths))
    for level, view in (("native", {s: control(i) for s, i in docs.items()}), ("layout", docs)):
        prediction = compare(view)
        row = dict(equipment=len(prediction["equipment"]["rows"]), carbon=len(prediction["carbon"]["evidence"]))
        if sample:
            report = assess(sample, prediction)
            eq, c = report["equipment"], report["carbon"]
            row.update(strict=eq["strict"], comparable=eq["comparable"], alerts=eq["false_alerts"],
                       expected=c["expected"], matched=c["matched"], detected=eq["detected"],
                       differences=eq["differences"])
        data[level] = row
    attempt(data, "semantic", lambda: semantic(docs))
    data["full"] = final(first)
    if data["full"]["verified"]:
        finding = deepcopy(first["payload"]["finding"])
        finding["calculation"]["result"] += 1
        denied = check_finding(finding, indices={i.project_code: i for i in docs.values()}, originals=paths)
        data["full"]["bad_result_rejected"] = not denied["passed"] and not denied["checks"]["calculation"]
    return data


def ablate(trial, location, *, verify_indexes=False):
    from ecoaudit.parser.assets import AssetIndex
    from ecoaudit.parser.loader import index_any
    output = dict(holdout={}, blind_pairs={}, regression_pairs={})
    for group, section in sorted(trial["results"].items()):
        docs, paths = {}, {}
        for code, first in section["documents"].items():
            index_file = OUT / "first" / (code + "_assets.json")
            if sha(index_file) != first["index_sha256"]:
                raise ValueError("Original index drift")
            idx = AssetIndex.from_json(index_file)
            paths[code] = location / trial["files"][code]["file"]
            if sha(paths[code]) != idx.source_sha256:
                raise ValueError("Source drift")
            docs[first["stage"]] = idx
            output["holdout"][code] = document_layers(idx, first["stage"], first)
        if "pair" in section:
            output["blind_pairs"][group] = pair_layers(docs, paths, section["pair"])
        print(group, "evaluated", flush=True)
    samples = load_json(OUT / "frozen-81da67d" / "docs" / "paired-samples.json")
    for s in samples + [dict(code="A")]:
        prefix = s["code"]
        docs, paths = {}, {}
        for stage, side in (("eia", "eia"), ("acceptance", "spec")):
            code = prefix + side.upper()
            idx = AssetIndex.from_json(REPO / "out" / (code + "_assets.json"))
            path = (REPO.parent / "validation-only" / ("pairs-" + prefix.lower()) / s[side]["file"]
                    if side in s else REPO / "reports" / idx.source_pdf)
            if sha(path) != idx.source_sha256 or (side in s and s[side]["sha256"] != idx.source_sha256):
                raise ValueError("Benchmark hash drift")
            if verify_indexes and side in s and index_any(path, code)[0] != idx:
                raise ValueError("Paired index differs from newly parsed PDF")
            docs[stage] = idx
            paths[code] = path
        output["regression_pairs"][prefix] = pair_layers(docs, paths, sample=s if "labels" in s else None)
        print(prefix, "evaluated", flush=True)
    return output


def router_report(folder):
    summary = {}
    for prefix in "AG":
        pair = {}
        design = None
        for arm in ("random", "residual"):
            path = folder / f"{prefix}-{arm}.json"
            data = load_json(path)
            metrics = data["stats"]
            strata = (data["seed"], data["budget"], data["sources"],
                      {k: [len(c) for c in v] for k, v in data["samples"].items()})
            if design is not None and design != strata:
                raise ValueError("different source or sampling budgets")
            design = strata
            if (data["arm"] != arm or data["prefix"] != prefix or data["revision"] != REV
                    or data["completed"] != metrics["llm_calls"] or metrics["llm_errors"]
                    or len(data["logs"]) != data["completed"] or data["budget"] * 2 != data["completed"]):
                raise ValueError("incomplete or mismatched run")
            pair[arm] = dict(calls=data["completed"], assets=sum(x["n"] for x in data["logs"]),
                             chars=sum(x["chars"] for x in data["logs"]), snapshot=data["snapshot"],
                             rules=metrics["rule_only"], added=metrics["net_new"],
                             submitted=metrics["llm_returned"], rejected=metrics["llm_rejected"],
                             duplicates=metrics["duplicates"], source_sha256=sha(path),
                             per_document={k: v["net_new"] for k, v in metrics["routing"].items()})
        if any(pair["random"][field] != pair["residual"][field] for field in
               ("rules", "calls", "assets", "snapshot")):
            raise ValueError("unmatched budgets")
        summary[prefix] = pair
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, default=VAULT)
    parser.add_argument("--verify-indexes", action="store_true", help="re-parse all labelled F–K PDFs")
    parser.add_argument("--out", type=Path, default=OUT / "ablation.json")
    args = parser.parse_args()
    trial = sealed(OUT)
    root = OUT / "frozen-81da67d"
    if trial["files"] != check_sources(args.vault) or frozen(root) != trial["archive_sha256"]:
        raise ValueError("sources differ")
    activate(root)
    data = ablate(trial, args.vault, verify_indexes=args.verify_indexes)
    data["router"] = router_report(OUT / "router")
    print(dump_once(args.out, data))


if __name__ == "__main__":
    main()
