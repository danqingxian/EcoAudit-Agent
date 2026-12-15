"""Check the frozen V11 evidence bundle locally. Export only the selected public case summaries."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.phase2_nexent import evidence


# Locked prompts are in the original traces. Only these named exercises may enter the public report.
CASES = {
    "bai11": ("review_standards", "gb_27632.txt"),
    "fresh11": ("review_standards", "gb_27632.txt"),
    "m1-final": ("review_standards", "gb_16297.txt"),
    "resin11": ("review_standards", "gb_31572.txt"),
    "history11": ("review_history", None),
    "priority11": ("review_priorities", None),
    "repair11": ("review_repair", None),
    "learning11": ("review_learning", None),
    "scan11": ("review_backscan", None),
    "live-repair11": ("review_repair", None),
    "live-scan11": ("review_backscan", None),
}


def require(ok, context):
    if not ok:
        raise ValueError(context)


def load(path):
    blob = path.read_bytes()
    sha = hashlib.sha256(blob).hexdigest()
    require(path.with_suffix(".sha256").read_text("ascii").strip() == sha, path.name)
    return json.loads(blob), sha


def verify(folder, name):
    expected, standard = CASES[name]
    source = folder / "runs" / name
    trace, track_digest = load(source / "trace.json")
    result, result_digest = load(source / "result.json")
    view, view_digest = load(source / "view.json")
    checks = result["checks"]
    require(set(trace["runtime_refs"]) == {f"agent:{n}:v11" for n in range(12, 17)}, name)
    require(result == evidence(trace) and view["source"] == "Nexent", name)
    require(
        expected in result["tools"]
        and all(checks[k] for k in ("completed", "delegated", "located", "read", "scope", "final")),
        name,
    )
    require(
        not any(checks[k] for k in ("release_blocked", "incomplete_finish", "invalid_calls", "rejected")),
        name,
    )
    require(len(view["verified_items"]) == checks["source_verified"], name)
    require(view["native_references"] == result["native_references"], name)
    if expected not in ("review_learning", "review_backscan"):
        require(checks["source_verified"] > 0, name)
    if standard:
        require(
            checks["knowledge_hits"] > 0 and any(i["file"] == standard for i in result["native_references"]),
            name,
        )
    row = dict(
        case=name,
        question=trace["question"],
        seconds=trace["seconds"],
        revision=trace["revision"],
        tools=result["tools"],
        delegated=[i["ref"] for i in trace["events"] if i["type"] == "subagent_start"],
        postcheck=sum(t.get("origin") == "priority_postcheck" for t in trace["tools"]),
        verified=checks["source_verified"],
        five_applicable=checks["five_applied_and_passed"],
        knowledge_hits=checks["knowledge_hits"],
        references=[
            {k: i[k] for k in ("file", "rank", "digest", "matched_findings")}
            for i in result["native_references"]
        ],
        draft_warning=view["draft_warning"],
        sha256=dict(trace=track_digest, result=result_digest, view=view_digest),
        findings=[
            dict(id=r["id"], checks=r["checks"], pages=sorted({e["page"] for e in r["evidence"]}))
            for r in view["verified_items"]
        ],
    )
    panels = {r["name"]: r["data"] for r in view["sections"]}
    if expected == "review_priorities":
        (tool,) = [t["data"] for t in trace["tools"] if t["name"] == expected]
        d = tool.get("result", tool)
        require(len(view["park_items"]) == 6 and d["companies"] == 8 and not d["unprocessed"], name)
        row["levels"] = d["levels"]
    if expected == "review_repair":
        decision = panels[expected]["decision"]
        require(
            decision["sizing_only"]
            and len(decision["options"]) == 2
            and decision["replay"]["verified"]
            and decision["finding"] in {r["id"] for r in view["verified_items"]},
            name,
        )
        row["simulation"] = {k: v for k, v in decision["replay"].items() if k != "id"}
    if expected == "review_learning":
        d = panels[expected]
        (used,) = d["used_in_this_revision"]
        require(used["version"] == d["published"]["version"] and used["groups"] > 0, name)
        row["layout"] = dict(version=used["version"], groups=used["groups"])
    if expected == "review_backscan":
        d = panels[expected]
        c = d["coverage"]
        require(
            d["mode"] == "approved"
            and d["version"] == "KG_v0.2"
            and c["not_scanned"] == 0
            and c["scanned_documents"] == c["authorized_documents"] == 13
            and c["scanned_companies"] == c["authorized_companies"] == 8,
            name,
        )
        row["scan"] = dict(
            version=d["version"],
            coverage=c,
            counts=d["counts"],
            pages=[r["pages"] for r in d["company_review"] if r["status"] == "recheck"],
        )
    return row


def report(folder):
    rows = [verify(folder, k) for k in CASES]
    for slug, field in [("repair11", "simulation"), ("scan11", "scan")]:
        by_case = {row["case"]: row for row in rows}
        require(by_case[slug][field] == by_case["live-" + slug][field], field)
    page, digest = load(folder / "http.json")
    refs = page["view"]["native_references"]
    require(page["view"]["source"] == "Nexent" and any(i["file"] == "gb_27632.txt" for i in refs), "http")
    return dict(
        team="Nexent 2.8.5 V11",
        runs=rows,
        http=dict(
            sha256=digest,
            upload_seconds=page["upload_seconds"],
            ask_seconds=page["ask_seconds"],
            references=[r["file"] for r in refs],
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT / "out/phase34")
    parser.add_argument("--write", action="store_true", help="Write an initial, non-overwriting summary.")
    args = parser.parse_args()
    target = ROOT / "docs/phase34-evidence.json"
    stats = report(args.folder)
    if args.write:
        with target.open("x", encoding="utf8", newline="\n") as stream:
            json.dump(stats, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    require(json.loads(target.read_text("utf8")) == stats, "published summary mismatch")
    print(len(stats["runs"]), "verified traces and Studio upload")
