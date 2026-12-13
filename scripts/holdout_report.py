"""Publish only checksums and scalar counts. No source paths, snippets or company names."""
import argparse
from collections import Counter
from pathlib import Path
import re
import unicodedata

if __package__:
    from .holdout_equipment_gate import totals
    from .holdout_ablation import load_json, router_report, sealed
    from .holdout_freeze import MANIFEST, REPO, OUT, REV, sha, dump_once
else:
    from holdout_equipment_gate import totals
    from holdout_ablation import load_json, router_report, sealed
    from holdout_freeze import MANIFEST, REPO, OUT, REV, sha, dump_once


# Post-lock page checks by independent PDF reading, not frozen or exhaustive labels.
# Same page + same kg is counted once, irrespective of the number of outlets.
FILL_KG = {("H1A", 308): {600, 2080, 1040, 520, 2150, 3130},
           ("H6A", 65): {800, 1600}, ("H6A", 69): {60}, ("H7A", 55): {1500, 3000}}


def reference_hashes(root):
    samples = load_json(root / "docs/samples.json")
    all_hashes = {r["sha256"] for r in samples}
    zhejiang = {r["sha256"] for r in samples if r["code"] in ("A", "B", "TZ", "V1", "V2")}
    for name in ("equipment-samples", "paired-samples"):
        for item in load_json(root / f"docs/{name}.json"):
            for side in ("eia", "spec"):
                digest = item[side]["sha256"]
                all_hashes.add(digest)
                if item["code"] != "B":  # The equipment B pair is from Fujian.
                    zhejiang.add(digest)
    return all_hashes, zhejiang


def normalize(text):
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", text))


def entity_screen(archive, folder, names):
    """Exact normalized mentions in searchable text, never proof of total isolation.

    Local input JSON: {owners: [[alias1, ...], ...], authors: [legal name, ...]}.
    Only include the named *current* compiling organization, not a quoted old EIA.
    """
    import pypdfium2 as pdfium
    _, wanted = reference_hashes(archive)
    docs = [*folder.glob("pairs-*/*.pdf"), *folder.glob("independent/*.pdf"),
            *folder.glob("q*.pdf"), *folder.glob("holdout*.pdf")]
    files = {sha(f): f for f in docs}
    if wanted - files.keys():
        raise ValueError("Incomplete development reference set")
    classes = {"owners": names["owners"], "authors": [[n] for n in names["authors"]]}
    results = dict(documents=len(wanted), characters=0,
                   groups={k: len(v) for k, v in classes.items()})
    hits = {key: set() for key in classes}
    for digest in sorted(wanted):
        with pdfium.PdfDocument(files[digest]) as doc:
            text = normalize("".join(page.get_textpage().get_text_range() for page in doc))
        results["characters"] += len(text)
        for key, groups in classes.items():
            for index, aliases in enumerate(groups):
                if any(normalize(a) in text for a in aliases):
                    hits[key].add(index)
    results["matched_groups"] = {k: len(v) for k, v in hits.items()}
    return results


def spot_checks(rows):
    by_level = {}
    for name in ("native", "layout"):
        scores = {}
        for (code, page), expected in FILL_KG.items():
            observed = {v for p, field, v in rows[code][name]["distinct"]
                        if field == "fill_kg" and p == page}
            scores[f"{code}-{page}"] = dict(matched=len(observed & expected), expected=len(expected))
        by_level[name] = scores
    return by_level


def counts(row):
    """Per-layer allowlist. Never copy a raw error string or a proposed edge."""
    summary = {}
    for view in ("native", "layout"):
        summary[view] = {k: int(v) for k, v in row[view].items() if type(v) is int}
    s = row.get("semantic")
    if s is not None:
        summary["semantic"] = {k: s[k] for k in ("candidates", "routed", "pairs", "auto", "synonym_links")}
        summary["semantic"]["pending"] = s["changes"].get("pending", 0)
        summary["semantic"]["inserted"] = s["changes"].get("auto", 0)
    else:
        summary["semantic"] = None
    summary["full"] = {k: v for k, v in row["full"].items() if type(v) in (bool, int)}
    return summary


def sampling(folder, recorded):
    measured = router_report(folder)
    if measured != recorded:
        raise ValueError("Model output drift")
    arms = {}
    for arm in ("random", "residual"):
        sums, anchors = Counter(), Counter()
        hashes = []
        for code in ("A", "G"):
            data = load_json(folder / f"{code}-{arm}.json")
            metrics = measured[code][arm]
            hashes.append(metrics["source_sha256"])
            items = [r for r in data["candidates"] if r["channel"] == "llm"]
            if len(items) != metrics["added"] or any(r["confidence"] >= .95 for r in items):
                raise ValueError("Unexpected LLM channel")
            anchors.update(i for r in items for i in r["ids"])
            sums.update({k: v for k, v in metrics.items() if type(v) is int})
        arms[arm] = dict(**sums, anchors=len(anchors), peak_anchor=max(anchors.values(), default=0),
                         sha256=hashes)
    return arms


def aggregate(folder, archive, names=None):
    trial = sealed(folder)
    rows = load_json(folder / "ablation.json")
    originals = {k: r for section in trial["results"].values() for k, r in section["documents"].items()}
    digests = {r["sha256"] for r in originals.values()}
    historical, _ = reference_hashes(archive)
    if (len(digests) != 11 or digests & historical or set(originals) != rows["holdout"].keys()
            or trial["manifest_sha256"] != MANIFEST or trial["harness"] != sha(Path(__file__).with_name("holdout_freeze.py"))):
        raise ValueError("Source overlap or provenance mismatch")
    published = dict(revision=REV, manifest_sha256=MANIFEST, archive_sha256=trial["archive_sha256"],
                     plan_sha256=trial["plan_sha256"], harness_sha256=trial["harness"],
                     first_sha256=sha(folder / "holdout_first_shot.json"),
                     ablation_sha256=sha(folder / "ablation.json"), reference_sha_count=len(historical),
                     overlapping_files=0, first={}, posthoc=spot_checks(rows["holdout"]),
                     router=sampling(folder / "router", rows["router"]))
    equipment_path = folder / "equipment-gates.json"
    equipment = load_json(equipment_path)
    if set(equipment) != set("FGHIJK") or any(
            scores["input_rows"] != rows["regression_pairs"][code]["layout"]["equipment"]
            or len(scores["results"]) != scores["attempted"]
            for code, scores in equipment.items()):
        raise ValueError("Incomplete conditional gate replay")
    published["equipment_gate_sha256"] = sha(equipment_path)
    published["equipment_gate"] = {k: totals(v) for k, v in equipment.items()}
    if names:
        published["name_screen"] = entity_screen(archive, REPO.parent / "validation-only", load_json(names))
    for code, r in sorted(originals.items()):
        file = folder / "first" / (code + "_assets.json")
        if sha(file) != r["index_sha256"]:
            raise ValueError("Index drift")
        published["first"][code] = dict(
            sha256=r["sha256"], pages=r["pages"], inferred_as_declared=r["inferred"] == r["stage"],
            readable=r["readable"], ocr_pages=len(r["ocr_pages"]), ocr_assets=r["ocr_assets"],
            assets=r["assets"], alerts=len(r["audit"][2]), index_sha256=r["index_sha256"])
    for name in ("holdout", "blind_pairs", "regression_pairs"):
        published[name] = {k: counts(v) for k, v in rows[name].items()}
    return published


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--names", type=Path, help="Reviewed local alias JSON, kept outside Git")
    parser.add_argument("--out", type=Path, default=OUT / "blindtest-summary.json")
    args = parser.parse_args()
    print(dump_once(args.out, aggregate(OUT, OUT / "frozen-81da67d", args.names)))


if __name__ == "__main__":
    main()
