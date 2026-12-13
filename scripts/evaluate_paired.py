"""Re-index held-out PDFs and score equipment and carbon evidence independently."""
from __future__ import annotations

import argparse
from itertools import permutations
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.carbon_compare import compare_carbon  # noqa: E402
from ecoaudit.carbon_view import render_html as render_carbon  # noqa: E402
from ecoaudit.equipment import compare_equipment  # noqa: E402
from ecoaudit.equipment_view import render_html as render_equipment  # noqa: E402
from ecoaudit.parser.loader import fingerprint, index_any  # noqa: E402
from scripts.evaluate_equipment import score  # noqa: E402


def score_carbon(labels, evidence, codes):
    """Recall of distinct (side, field, normalized amount, page) observations only."""
    def identity(side, r):
        return side, r["field"], round(r["value"], 6), r["page"]

    expected = {identity(r["side"], r) for r in labels}
    actual = {identity(codes[r["document"]], r) for r in evidence if r.get("ids")}
    outlets = {(identity(r["side"], r), r["outlet"]) for r in labels if r.get("outlet")}
    bound = {(identity(codes[r["document"]], r), r["facility"]) for r in evidence if r.get("ids") and r.get("facility")}
    return dict(expected=len(expected), matched=len(expected & actual), missing=sorted(expected-actual),
                additional=sorted(actual-expected), outlet_expected=len(outlets), outlet_matched=len(outlets & bound))


def assess(sample, pair):
    codes = [r["code"] for r in pair["carbon"]["documents"]]
    hashes = [sample[side]["sha256"] for side in ("eia", "spec")]
    for prediction in pair.values():
        if [r["sha256"] for r in prediction["documents"]] != hashes:
            raise ValueError("Predictions do not belong to this pair")
    return dict(equipment=score(sample["labels"], pair["equipment"]),
                carbon=score_carbon(sample["carbon"], pair["carbon"]["evidence"], dict(zip(codes, ("eia", "spec")))))


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf8", newline="\n")


def run(folder, output):
    samples = json.loads((ROOT / "docs/paired-samples.json").read_text("utf8"))
    output.mkdir(exist_ok=True, parents=True)
    pairs, results = {}, {}
    for s in samples:
        code = s["code"]
        pair = []
        for side in ("eia", "spec"):
            doc = s[side]
            path = folder / ("pairs-" + code.lower()) / doc["file"]
            if fingerprint(path) != doc["sha256"]:
                raise ValueError(f"Unexpected PDF version: {path}")
            idx, _ = index_any(path, code+side.upper())
            pair.append(idx)
        pairs[code] = pair
        data = dict(equipment=compare_equipment(*pair), carbon=compare_carbon(*pair))
        # Labels enter scoring only after predictions have been computed.
        results[code] = assess(s, data)
        for r in data["carbon"]["evidence"]:
            idx = next(doc for doc in pair if doc.project_code == r["document"])
            if not r["ids"] or not all(idx.exists(a) for a in r["ids"]):
                raise ValueError("Missing original evidence")
        save(output/f"{code}.json", data)
        urls = [s[k]["url"] for k in ("eia", "spec")]
        for name, render in [("equipment", render_equipment), ("carbon", render_carbon)]:
            html = render(data[name], urls)
            (output/f"{name.title()}-{code}.html").write_text(html, encoding="utf8", newline="\n")
        print(code, results[code]["equipment"]["strict"], results[code]["carbon"]["matched"], flush=True)
    controls = {}
    for a, b in permutations(pairs, 2):
        eia, acceptance = pairs[a][0], pairs[b][1]
        eq, carbon = compare_equipment(eia, acceptance), compare_carbon(eia, acceptance)
        controls[a + "/" + b] = (not eq["rows"] and not carbon["evidence"] and
                                  "项目名" in eq.get("reason", "") and "项目名" in carbon.get("reason", ""))
    report = dict(regression=results, mismatched_projects_rejected=controls)
    save(output / "scores.json", report)
    print("Rejected unrelated pairs", sum(controls.values()), "/", len(controls))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT/"out/paired")
    parser.add_argument("--check", action="store_true", help="Compare all metrics with the published regression")
    args = parser.parse_args()
    report = run(args.folder, args.out)
    if args.check:
        recorded = json.loads((ROOT/"docs/paired-regression.json").read_text("utf8"))
        if json.loads(json.dumps(report)) != recorded:
            raise SystemExit("Regression metrics changed. Check scores.json")
    if not all(report["mismatched_projects_rejected"].values()):
        raise SystemExit("Unrelated files joined")
