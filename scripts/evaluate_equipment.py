"""Score full-document equipment predictions against locked, project-level examples."""
from __future__ import annotations

import argparse
from collections import defaultdict
from itertools import permutations
import json
from pathlib import Path
import sys
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.equipment import compare_equipment  # noqa: E402
from ecoaudit.equipment_view import render_html  # noqa: E402
from ecoaudit.parser.loader import fingerprint, index_any  # noqa: E402


def key(name):
    return "".join(unicodedata.normalize("NFKC", name).split()).replace("×", "*").casefold()


def exact(row, label):
    if row["status"] != label["expected"]:
        return False
    if label["expected"] == "insufficient":
        return True  # a named abstention, not a successful extraction
    for side in ("eia", "spec"):
        source = row.get(side)
        if not source or not source.get("ids") or key(source["name"]) != key(label["name"]):
            return False
        unit = source["unit"]
        if not unit and source["value"] == 0:
            unit = (row.get("spec" if side == "eia" else "eia") or {}).get("unit")
        if [source["value"], unit, source["page"]] != label[side]:
            return False
    return True


def score(labels, result):
    by_name = defaultdict(list)
    for row in result["rows"]:
        by_name[key(row["name"])].append(row)
    if len({key(item["name"]) for item in labels}) != len(labels):
        raise ValueError("Ambiguous reference names")
    stats = dict(comparable=0, covered=0, strict=0, differences=0, detected=0,
                 insufficient=0, correctly_deferred=0, false_alerts=0, not_matched=[],
                 ambiguous=[], extra=[], document_reason=result.get("reason"))
    for label in labels:
        name, expected = label["name"], label["expected"]
        candidates = by_name.pop(key(name), [])
        if len(candidates) > 1:
            stats["ambiguous"].append(name)
        row = candidates[0] if len(candidates) == 1 else None
        match = bool(row and exact(row, label))
        stats["false_alerts"] += sum(r["status"] == "different" for r in candidates) - int(
            expected == "different" and match)
        if not match:
            stats["not_matched"].append(name)
        if expected == "insufficient":
            stats["insufficient"] += 1
            stats["correctly_deferred"] += int(match)
        else:
            stats["comparable"] += 1
            stats["covered"] += int(bool(row and row["status"] in {"consistent", "different"}))
            stats["strict"] += int(match)
            stats["differences"] += int(expected == "different")
            stats["detected"] += int(expected == "different" and match)
    for group in by_name.values():
        for row in group:
            stats["extra"].append(row["name"])
            stats["false_alerts"] += int(row["status"] == "different")
    return stats


def run(folder, output):
    samples = json.loads((ROOT / "docs/equipment-samples.json").read_text("utf8"))
    output.mkdir(parents=True, exist_ok=True)
    pairs, scores = {}, {}
    for sample in samples:
        code = sample["code"]
        pair = []
        for side in ("eia", "spec"):
            source = sample[side]
            path = folder / ("pairs-" + code.lower()) / source["file"]
            if fingerprint(path) != source["sha256"]:
                raise ValueError(f"Original file changed: {path}")
            idx, _ = index_any(path, code + side.upper())
            if idx.source_sha256 != source["sha256"]:
                raise ValueError(f"Index does not match input: {path}")
            pair.append(idx)
        pairs[code] = pair
        result = compare_equipment(*pair)
        scores[code] = score(sample["labels"], result)
        html = render_html(result, [sample[s]["url"] for s in ("eia", "spec")])
        (output / f"Equipment-{code}.html").write_text(html, encoding="utf8", newline="\n")
        (output / f"{code}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf8", newline="\n")
        print(code, scores[code], flush=True)
    controls = {}
    for left, right in permutations(pairs, 2):
        result = compare_equipment(pairs[left][0], pairs[right][1])
        controls[left + "/" + right] = bool(result["status"] == "insufficient" and not result["rows"]
                                             and "项目名" in result.get("reason", ""))
    report = {"regression": scores, "mismatched_projects_rejected": controls}
    (output / "scores.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf8", newline="\n")
    print("Rejected unrelated pairs:", sum(controls.values()), "/", len(controls))
    return all(controls.values()) and all(not any(s[k] for k in ("not_matched", "extra", "ambiguous",
                                                                  "false_alerts")) for s in scores.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Root containing pairs-dev, pairs-a through pairs-e")
    parser.add_argument("--out", type=Path, default=ROOT / "out/equipment")
    args = parser.parse_args()
    sys.exit(0 if run(args.folder, args.out) else 1)
