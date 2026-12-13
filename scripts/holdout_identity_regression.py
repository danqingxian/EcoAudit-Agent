"""Post-exposure identity/stage regression, isolated from the sealed first run."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys

if __package__:
    from .holdout_freeze import OUT, REPO, VAULT, REV, check_sources, sha, frozen
else:
    from holdout_freeze import OUT, REPO, VAULT, REV, check_sources, sha, frozen

sys.path.insert(0, str(REPO))
REGRESSION = OUT / "regression"
FIRST_SHA = "a261e90afa890188d14ce000f700aad5910b0479c95187bfbdb0bf81bf8ba3ef"


def reindex(item):
    """Rebuild from originals under a separate root. Enforce byte-identical OCR inputs."""
    from ecoaudit.parser.loader import read_report
    from ecoaudit.parser.ocr import ocr_index
    code, source, path, before = item
    if not path.exists():
        idx, _, _ = read_report(source, code)
        if pages := before["ocr_pages"]:
            for a in ocr_index(source, code, pages=pages).assets:
                idx.add(a)
        idx.to_json(path)
    if sha(path) != before["index_sha256"]:
        raise ValueError("index drift: " + code)
    return code


def inputs(vault, first, workers):
    sources = check_sources(vault)
    if sha(first) != FIRST_SHA:
        raise ValueError("sealed first run changed")
    frozen = json.loads(first.read_text("utf-8"))
    if frozen["revision"] != REV or frozen["files"] != sources:
        raise ValueError("different originals or baseline")
    REGRESSION.mkdir(parents=True, exist_ok=True)
    items = [(k, vault / v["file"], REGRESSION / (k + "_assets.json"),
              frozen["results"][k[:2]]["documents"][k]) for k, v in sources.items()]
    with ProcessPoolExecutor(workers) as pool:
        for code in pool.map(reindex, items):
            print("identical index", code, flush=True)
    return frozen


def digest(value):
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return hashlib.sha256(blob.encode()).hexdigest()


def development_matrix():
    """Run the same matched-pair audit with either the frozen or the working imports."""
    from ecoaudit.carbon_compare import compare_carbon
    from ecoaudit.equipment import compare_equipment, paired_titles
    from ecoaudit.parser.assets import AssetIndex
    from ecoaudit.reason.lifecycle import infer_stage
    matrix = {}
    for prefix in "AFGHIJK":
        pair = []
        for code in (prefix + "EIA", prefix + "SPEC"):
            idx = AssetIndex.from_json(REPO / "out" / (code + "_assets.json"))
            path = (REPO / "reports" / idx.source_pdf).resolve()
            if (path.parent != (REPO / "reports").resolve() or idx.project_code != code
                    or sha(path) != idx.source_sha256):
                raise ValueError("development source drift: " + code)
            pair.append(idx)
        equipment = compare_equipment(*pair)
        matrix[prefix] = dict(stages=[infer_stage(i) for i in pair],
                              titles=digest(paired_titles(*pair)), counts=equipment["counts"],
                              equipment=digest(equipment), carbon=digest(compare_carbon(*pair)))
    return matrix


def old_matrix(record):
    root = OUT / "frozen-81da67d"
    if not root.is_dir() or frozen(root) != record["archive_sha256"]:
        raise ValueError("missing or changed frozen checkout")
    raw = subprocess.check_output([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()),
                                   "--baseline-matrix"], cwd=REPO)
    return json.loads(raw)


# Post-exposure manual review anchors. They are used for reporting only,
# never supplied to the identity matcher or treated as verified measurements.
REVIEW = {
    "H1A": [(1, "TXT", 1, 1), (1, "TXT", 4, 4), (4, "TXT", 4, 5), (4, "TXT", 20, 24)],
    "H1B": [(1, "TXT", 3, 4)],
    "H2A": [(1, "TXT", 8, 8), (2, "TXT", 33, 39)],
    "H2B": [(4, "OCR", 13, 13), (6, "OCR", 9, 10)],
    "H3A": [(3, "OCR", 15, 15), (4, "OCR", 3, 7)],
    "H3B": [(2, "TXT", 11, 13), (2, "TXT", 27, 28)],
    "H5A": [(1, "OCR", 6, 6), (3, "TXT", 8, 8), (11, "TXT", 2, 2), (18, "TXT", 27, 27)],
}


def audit_pair(left, right, old):
    from ecoaudit.ontology.graph_store import build_graph, compile_ledger
    from ecoaudit.ontology.phyreg_aligner import diagnose_graph
    from ecoaudit.equipment import compare_equipment
    from ecoaudit.reason.lifecycle import infer_stage
    from ecoaudit.reason.major_change import assess_major_change
    stages = [infer_stage(i) for i in (left, right)]
    result = dict(previous_error=old.get("errors", {}).get("analysis"), stages=stages)
    if stages != ["eia", "acceptance"]:
        return dict(result, joined=False, reason="not a cross-stage pair")
    try:
        graph = build_graph(dict(zip(stages, (left, right), strict=True)))
    except ValueError as exc:
        return dict(result, joined=False, reason=str(exc))
    life = compile_ledger(graph).lifecycle
    diagnosis = diagnose_graph(graph, {i.project_code: i for i in (left, right)})
    major = assess_major_change(graph)
    return dict(result, joined=True, evidence=life["project_evidence"],
                documents=[d for s in life["stages"] for d in s["documents"]],
                equipment_counts=compare_equipment(left, right)["counts"],
                observations=len(life["observations"]), links=len(life["links"]),
                comparisons=len(diagnosis["comparisons"]), gaps=major["coverage"]["gaps"],
                determination=major["legal"]["determination"])


def regression(record):
    from ecoaudit.parser.assets import AssetIndex
    from ecoaudit.reason.lifecycle import infer_stage
    from ecoaudit.equipment import _identity
    docs, stages, reviews = {}, {}, {}
    for code in sorted(record["files"]):
        before = record["results"][code[:2]]["documents"][code]
        idx = docs[code] = AssetIndex.from_json(REGRESSION / (code + "_assets.json"))
        stages[code] = dict(first=before["inferred"], after=infer_stage(idx),
                            preregistered=before["stage"], candidates=len(_identity(idx)),
                            index_sha256=before["index_sha256"])
        anchors = []
        for page, kind, a, b in REVIEW.get(code, []):
            for n in range(a, b + 1):
                aid = f"{code}_P{page:03}_{kind}_L{n:03}"
                asset = idx.get(aid)
                if not asset or asset.page != page:
                    raise ValueError("review anchor missing: " + aid)
                anchors.append(dict(asset_id=aid, text=asset.text))
        if anchors:
            reviews[code] = anchors
    pairs = {key: audit_pair(docs[key + "A"], docs[key + "B"], record["results"][key].get("pair", {}))
             for key in ("H1", "H2", "H3", "H4")}
    previous, current = old_matrix(record), development_matrix()
    return dict(protocol="post-exposure identity regression only", first_sha256=FIRST_SHA,
                stage_comparison=stages, pairs=pairs, manual_review=reviews,
                development=dict(first=previous, after=current,
                                 unchanged=[p for p in previous if previous[p] == current[p]]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, default=VAULT)
    parser.add_argument("--workers", type=int, choices=(1, 2, 3, 4), default=2)
    parser.add_argument("--baseline-matrix", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.baseline_matrix:
        root = OUT / "frozen-81da67d"
        sys.path.insert(0, str(root))
        import ecoaudit
        if not Path(ecoaudit.__file__).resolve().is_relative_to(root.resolve()):
            raise RuntimeError("wrong baseline")
        print(json.dumps(development_matrix()))
        return
    first = OUT / "holdout_first_shot.json"
    record = inputs(args.vault, first, args.workers)
    result = regression(record)
    if sha(first) != FIRST_SHA or check_sources(args.vault) != record["files"]:
        raise ValueError("first record or originals changed")
    target = REGRESSION / "identity.json"
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("regression only", sha(target), "unchanged", result["development"]["unchanged"])
    if len(result["development"]["unchanged"]) != 7:
        raise RuntimeError("development controls changed")


if __name__ == "__main__":
    main()
