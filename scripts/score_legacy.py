"""Read sealed captures only. Run from the repo root with Python 3.11+.

python scripts/score_legacy.py out/phase2-next out/p2g/old
The fixed roster and original attempt hashes come from the frozen 21-package
cohort. No product code, feedback labels or later retries are imported.
"""

import argparse
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

LOCK = "5c46541c2588a2791e4f53741c641e386b9de8d05636943028c666158a058dc3"
NEGATIVE = "westNegative"
RUNS = ("team-first", "team-after", "D")
ALLOWED = {
    "review_" + s
    for s in (
        "projects materials standards graph repair search verify changes checklist "
        "history priorities learning backscan"
    ).split()
}
ERRORS = (OSError, ArithmeticError, ValueError, TypeError, AttributeError, KeyError, IndexError, BadZipFile)


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def require(value, tag):
    if not value:
        raise ValueError(tag)


def sealed(path, expected=None):
    digest = sha(path)
    require(
        digest == path.with_suffix(".sha256").read_text("utf8").split()[0]
        and (expected is None or digest == expected),
        "seal",
    )
    return json.loads(path.read_text("utf8"))


def original(base, case, group):
    first = base / "first" / case
    archive = first / "materials.zip"
    freeze = sealed(first / "freeze.json")
    receipt = sealed(first / "result.json", group["first_sha256"])
    inputs = sorted(group["inputs"])
    require(
        freeze["bundle"]
        and not freeze["model"]
        and sorted(freeze["inputs"]) == inputs
        and sha(archive) == group["archive"]
        and receipt["received"] == [group["archive"]]
        and sorted(d["sha256"] for d in receipt["documents"]) == inputs,
        "origin",
    )
    hashes = []
    with ZipFile(archive) as z:
        for member in z.infolist():
            if not member.is_dir():
                with z.open(member) as stream:
                    hashes.append(file_digest(stream, "sha256").hexdigest())
    require(sorted(hashes) == inputs, "archive_members")
    return receipt


def snapshot(root, inputs, row, question, *, full=False):
    snap = root / "snapshot"
    state = sealed(snap / "r1.json")
    row["snapshot_question_same"] = state.get("question") == question
    docs = state["documents"]
    require(sorted(d["sha256"] for d in docs) == inputs, "snapshot_inputs")
    for d in docs:
        code = d["code"]
        require(
            re.fullmatch(r"[a-zA-Z0-9_-]+", code)
            and d["suffix"] in (".pdf", ".html")
            and sha(snap / (code + d["suffix"])) == d["sha256"]
            and sha(snap / (code + ".json")) == d["index_sha256"],
            "document_version",
        )
    row["same_documents"] = True
    row["snapshot_sha256"] = sha(snap / "r1.json")
    if full:
        # Production readers write their receipts into the sealed Studio snapshot.
        require(row["snapshot_question_same"], "snapshot_question")
        for d in docs:
            require(
                d["relations"]["sha256"] == d["sha256"]
                and d["model_calls"] >= d["relations"]["calls"] >= 0
                and d["relations"]["experience"]
                and "column_audit" in d,
                "full_reader",
            )
        row["reader_calls"] = sum(d["model_calls"] for d in docs)
        return state
    reader = sealed(root / "reader.json")
    require(reader["arm"] == "D" and reader["receipts"] == [d["relations"] for d in docs], "arm")
    row["reader_calls"] = sum(r["calls"] for r in reader["receipts"])
    return state


def evidence_calls(trace, inputs, row):
    """Rebuild links in sequence. Never credit a verification before its discovery."""
    observed, confirmed, submitted, invalid = set(), {}, set(), set()
    catalog = {}
    for call in trace["tools"]:
        name, args, data = call["name"], call["args"], call.get("data")
        require(name in ALLOWED, "unknown_tool")
        if isinstance(data, dict) and set(data) == {"result"}:
            data = data["result"]
        if not call["success"] or not isinstance(data, dict):
            require(name != "review_verify", "failed_verification")
            continue
        if name == "review_projects":
            require(
                sorted(data["sha256"]) == inputs and data["revision"] == trace["revision"], "trace_inputs"
            )
            row["trace_inputs_same"] = True
            row["same_documents"] = True
            for p in data["projects"]:
                catalog[p["key"]] = len(p["documents"])
        project = args.get("project")
        if project and data.get("key") == project:
            observed.update((project, r["id"]) for r in data.get("findings", []) if r.get("id"))
        if name == "review_priorities":
            observed.update((r["key"], r["id"]) for r in data["items"] if r.get("verification"))
        if name != "review_verify":
            continue
        key = project, args["finding"]
        submitted.add(key)
        gates = data.get("checks", {})
        if (
            key not in observed
            or key[1] != data.get("id")
            or data.get("status") in (None, "拒绝")
            or not all(gates.get(k) is True for k in ("version", "quote", "scope"))
            or False in gates.values()
            or not data.get("text", "").strip()
        ):
            invalid.add(key)
        else:
            confirmed[key] = data
    require(row["trace_inputs_same"], "no_catalog")
    row.update(observed=len(observed), submitted=len(submitted), catalog_projects=len(catalog))
    if row["case"] == NEGATIVE:
        row["catalog_split"] = sorted(catalog.values()) == [1, 1]
    require(not invalid and (not observed or submitted), "unverified")
    return confirmed


def details(items, draft, verified, state, new):
    require(len(items) == len(draft) == len(verified), "item_count")
    docs = {d["code"]: d["sha256"] for d in state["documents"]}
    projects = {p["audit"]["key"]: p for p in state["projects"]} if new else {}
    details, unique = [], set()
    for item, src in zip(items, draft):
        key = item["project"], item["id"]
        require((src["project"], src["id"]) == key, "draft_identity")
        require(key in verified and key not in unique, "unlinked")
        unique.add(key)
        require(
            all(item[k] == v for k, v in src.items())
            and all(item[k] == verified[key][k] for k in ("text", "status", "checks", "pages")),
            "item_mismatch",
        )
        evidence = item["evidence"]
        require(
            evidence
            and {e["page"] for e in evidence} == set(item["pages"])
            and all(
                e["code"] in docs
                and e["ids"]
                and e["page"] >= 1
                and all(a.startswith(e["code"] + "_") for a in e["ids"])
                for e in evidence
            ),
            "anchors",
        )
        source = {}
        if new:
            project = projects[key[0]]
            (source,) = [r for r in project["audit"]["findings"] if r["id"] == key[1]]
            require(
                source["evidence"] == evidence
                and source["text"] == item["text"]
                and all(e["code"] in project["codes"] for e in evidence),
                "snapshot_mismatch",
            )
        details.append(
            dict(
                project=key[0],
                id=key[1],
                pages=item["pages"],
                checks=item["checks"],
                status=item["status"],
                kind=source.get("kind"),
                outcome=source.get("status"),
                origin=source.get("series_origin"),
                anchors=len({a for e in evidence for a in e["ids"]}),
                documents=sorted({docs[e["code"]] for e in evidence}),
            )
        )
    return details


def capture(folder, row, state, question, hashes=None):
    """Count only material actually delivered, retaining diagnostics for failures."""
    hashes = hashes or {}
    row["stage"] = "trace"
    trace = sealed(folder / "trace.json", hashes.get("trace"))
    row.update(
        trace_sha256=sha(folder / "trace.json"),
        question_same=trace["question"] == question,
        invalid=sum(not t["success"] for t in trace["tools"]),
        seconds=trace["seconds"],
    )
    require(row["question_same"] and trace["revision"] == state["revision"], "question_revision")
    row["stage"] = "result"
    result = sealed(folder / "result.json", hashes.get("result"))
    c = result["checks"]
    row.update(
        result_sha256=sha(folder / "result.json"),
        runtime_verified=c["source_verified"],
        release_blocked=c["release_blocked"],
        incomplete_finish=c["incomplete_finish"],
    )
    calls = [t["name"] for t in trace["tools"] if t["success"]]
    require(calls == result["tools"] and row["invalid"] == c["invalid_calls"], "call_log")
    row["stage"] = "workflow"
    verified = evidence_calls(trace, sorted(d["sha256"] for d in state["documents"]), row)
    events = trace["events"]
    starts = [e["ref"] for e in events if e["type"] == "subagent_start"]
    ends = [e["ref"] for e in events if e["type"] == "subagent_end"]
    answers = [e["text"] for e in events if e["type"] == "final_answer"]
    require(
        trace["status"] == "completed"
        and starts
        and Counter(starts) == Counter(ends)
        and set(calls) - {"review_verify", "review_projects"}
        and all(c[k] is True for k in ("completed", "delegated", "located", "read", "scope", "final"))
        and not c["incomplete_finish"]
        and not c["release_blocked"]
        and not c["rejected"]
        and answers
        and answers[-1].strip()
        and answers[-1] == result["answer"],
        "not_deliverable",
    )
    row["stage"] = "view"
    view = sealed(folder / "view.json")
    require(
        view["source"] == "Nexent"
        and view["revision"] == trace["revision"]
        and view["answer"] == result["answer"],
        "delivery",
    )
    row["stage"] = "verified_items"
    items = details(view["verified_items"], result["verified_items"], verified, state, row["run"] == "D")
    calc = sum(i["checks"].get("calculation") is True for i in items)
    full = sum(
        i["checks"].get("calculation") is True and i["checks"].get("standard") is True for i in items
    )
    require(len(items) == c["source_verified"] and full == c["five_applied_and_passed"], "claimed")
    row.update(
        stage="delivered",
        workflow=True,
        evidenced=bool(items),
        verified=len(items),
        calculated=calc,
        all_five=full,
        items=items,
        view_sha256=sha(folder / "view.json"),
    )


def blank(case, run):
    return dict(
        case=case,
        run=run,
        stage="origin",
        workflow=False,
        evidenced=False,
        verified=0,
        calculated=0,
        all_five=0,
        items=[],
        question_same=False,
        trace_inputs_same=False,
        same_documents=False,
    )


def summarize(rows):
    return dict(
        n=len(rows),
        workflow=sum(r["workflow"] for r in rows),
        evidenced=sum(r["evidenced"] for r in rows),
        verified_items=sum(r["verified"] for r in rows),
        calculated_packages=sum(r["calculated"] > 0 for r in rows),
        five_packages=sum(r["all_five"] > 0 for r in rows),
        question_same=sum(r["question_same"] for r in rows),
        inputs_same=sum(r["trace_inputs_same"] for r in rows),
        invalid=sum(r.get("invalid", 0) for r in rows),
        stages=dict(Counter(r["stage"] for r in rows)),
    )


def report(base, root, *, full=False):
    manifest = sealed(base / "counts.json", LOCK)
    question = sealed(base / "protocol.json", manifest["protocol"])["questions"][0]
    groups = manifest["groups"]
    require(len(groups) == 21 and NEGATIVE in groups, "cohort")
    locks = {(a["run"], a["case"]): a for a in manifest["attempts"]}
    rows = []
    for case, group in sorted(groups.items()):
        try:
            receipt = original(base, case, group)
        except ERRORS:
            receipt = None
        for run in RUNS:
            r = blank(case, run)
            rows.append(r)
            if receipt is None:
                continue
            try:
                if run == "D":
                    r["stage"] = "snapshot"
                    target = root / case / run
                    state = snapshot(target, sorted(group["inputs"]), r, question, full=full)
                    if case == NEGATIVE:
                        codes = [p["codes"] for p in state["projects"]]
                        r["snapshot_split"] = sorted(map(len, codes)) == [1, 1] and sorted(
                            p[0] for p in codes
                        ) == sorted(d["code"] for d in state["documents"])
                    capture(target / "run", r, state, question)
                else:
                    capture(base / run / case, r, receipt, question, locks[run, case])
            except ERRORS as e:
                r["error"] = type(e).__name__
                if isinstance(e, ValueError) and re.fullmatch("[a-z_]+", str(e)):
                    r["reason"] = str(e)
    totals = {run: summarize([r for r in rows if r["run"] == run]) for run in RUNS}
    ordinary = {
        run: summarize([r for r in rows if r["run"] == run and r["case"] != NEGATIVE]) for run in RUNS
    }
    return dict(
        protocol=manifest["protocol"],
        question=question,
        comparison=totals,
        ordinary=ordinary,
        isolation=[r for r in rows if r["case"] == NEGATIVE],
        rows=rows,
        notes=[
            "Fixed denominator. Missing, blocked or inconsistent captures score zero.",
            "The trace is the actual question. Snapshot text is ingest metadata only.",
            "The legacy score means at least one displayed verified item, not overall recall.",
            "A split catalogue alone does not constitute a delivered review.",
            "Only new deliveries have independently matched snapshot finding metadata.",
        ],
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("base", type=Path, nargs="?", default=Path("out/phase2-next"))
    cli.add_argument("root", type=Path, nargs="?", default=Path("out/p2g/old"))
    cli.add_argument(
        "--full",
        action="store_true",
        help="Check the complete Studio reader receipts on the sealed documents",
    )
    args = cli.parse_args()
    print(
        json.dumps(
            report(args.base, args.root, full=args.full), ensure_ascii=False, indent=2, allow_nan=False
        )
    )
