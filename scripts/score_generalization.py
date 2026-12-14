"""Score only sealed local captures. No model access, imports from the product, or raw text output.

python scripts/score_generalization.py out/p2g --trial trial8
A read-only inspection is possible while a run is still in progress. Missing or
incomplete cases earn zero at delivery. The score is against one preselected
question per case, not overall recall. Ratios use the original denominators.
"""

from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import re
import unicodedata

QUESTION = "这家厂刚把材料交过来，帮我看看有没有问题，哪些地方要找他们再核实一下？"
ORIGINS = ("rule", "knowledge", "model")
REGRESSION = ("N1", "N2", "S1", "S2")
HOLDOUT = ("H1", "H2")
# Annotation vocabulary for the *scorer only*. Each case has one preselected
# target. Do not put these case labels, sites, answers or locations in a runner.
SUBJECT = {
    "N1": ("焊接烟尘", "颗粒物", "实测", "浓度"),
    "N2": ("电泳", "出口", "颗粒物", "实测", "浓度"),
    "S1": ("FQ1", "进口", "非甲烷总烃", "速率"),
    "S2": ("注塑", "进口", "非甲烷总烃", "浓度"),
    "M1": ("1#", "竖窑", "出口", "颗粒物", "监测浓度"),
    "M2": ("生产工艺", "排气筒", "非甲烷总烃", "排放浓度"),
    "L1": ("DA001", "排放口", "颗粒物", "排放浓度"),
    "K1": ("DA001", "进口", "非甲烷总烃", "浓度", "第一次"),
    "J1": ("炼胶", "G1", "颗粒物", "实测", "浓度"),
    "J2": ("后处理", "排气筒", "挥发性有机物", "实测", "浓度"),
    "H1": ("DA001", "进口", "非甲烷总烃", "浓度"),
    "H2": ("DA001", "进口", "非甲烷总烃", "浓度"),
}


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def require(ok):
    if not ok:
        raise ValueError("Evidence, identity or capture mismatch")


def sealed(p, expected=None):
    h = sha(p)
    if expected is not None:
        require(h == expected)
    else:
        require(h == p.with_suffix(".sha256").read_text("utf8").strip().split()[0])
    return json.loads(p.read_text("utf8"))


def norm(s):
    return "".join(unicodedata.normalize("NFKC", s).split()).replace("−", "-")


def num(value):
    s = re.sub(r"(?:×|[xX*])10\^?([+-]\d+)", r"e\1", norm(str(value)))
    return Fraction(Decimal(s))


def gold(root, k, pdf_hash):
    g = sealed(root / "gold" / (k + ".json"))
    require(g.get("id", g.get("case")) == k and g["sha256"] == pdf_hash)
    t = g.get("primary_target", g)
    dates = t.get("dates") or re.findall(r"\d{4}-\d\d-\d\d", t["source"])
    raw = t.get("readings") or t["values"]
    target = t.get("reported", t.get("reported_mean"))
    values = [num(x) for x in raw] + [num(target)]
    mean = sum(values[:-1]) / len(raw)
    tolerance = Fraction(10) ** Decimal(str(target)).as_tuple().exponent / 2
    require(abs(mean - values[-1]) <= tolerance)  # preselected checks expect agreement
    return dict(
        case=k,
        pages=t.get("pages") or [t["pdf_page"]],
        unit=norm(t["unit"]),
        values=values,
        mean=mean,
        dates=dates,
        subject=SUBJECT[k],
        sha256=pdf_hash,
    )


def date_ok(label, dates):
    for date in dates:
        year, m, d = map(int, date.split("-"))
        pattern = rf"(?<!\d)(?:{year}[年./-])?0?{m}[月./-]0?{d}(?!\d)"
        if not re.search(pattern, label):
            return False
    return True


def hit(row, t, code, cells):
    """A concentration hit cannot come from the same numbers in a converted column."""
    if row.get("kind") != "series_mean" or row.get("status") != "consistent":
        return False
    label, ev = norm(row["series_label"]), row["evidence"]
    if (
        not all(x in label for x in t["subject"])
        or "折算" in label
        or not date_ok(row["series_label"], t["dates"])
    ):
        return False
    if [num(e["value"]) for e in ev] != t["values"]:
        return False
    if sorted({e["page"] for e in ev}) != sorted(t["pages"]):
        return False
    formula = row["formula"]
    if (
        [num(x) for x in formula["values"]] != t["values"]
        or num(row["expected"]) != t["values"][-1]
        or not math.isclose(float(t["mean"]), formula["result"], rel_tol=1e-12, abs_tol=0)
    ):
        return False
    seen = set()
    for n, e in enumerate(ev):
        aid = e["ids"][-1]
        cell = cells[aid]
        if (
            e["code"] != code
            or e["page"] != cell["page"]
            or cell["kind"] not in {"GRID", "CELL"}
            or norm(e["unit"]) != t["unit"]
            or e["field"] != f"series_{n}"
            or norm(e["scope"]) != label
            or num(cell["text"]) != t["values"][n]
            or aid in seen
        ):
            return False
        seen.add(aid)
    return True


def draft_marker(answer, t):
    """Conservative co-mention, never a verified conclusion or an accuracy claim."""
    for passage in re.split(r"[\n。！？]", answer):
        s = norm(passage)
        if not s or not all(x in s for x in t["subject"]) or t["unit"] not in s:
            continue
        numbers = {num(x) for x in re.findall(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])", s)}
        if (
            all(re.search(rf"(?:第|P)?{p}页|P{p}(?!\d)", s) for p in t["pages"])
            and t["values"][-1] in numbers
            and re.search(r"平均|均值", s)
            and re.search("相符|吻合|一致|正确|相同", s)
            and not re.search("不符|不相符|不一致|不正确|不吻合|不相同|异常|矛盾", s)
        ):
            return True
    return False


def reviewed(trace):
    """Index successful review_verify responses in observed order."""
    seen = set()
    gates = {}
    for call in trace["tools"]:
        data = call.get("data")
        if isinstance(data, dict) and set(data) == {"result"}:
            data = data["result"]
        if not call["success"] or not isinstance(data, dict):
            continue
        project = call["args"].get("project")
        if project and data.get("key") == project:
            seen.update((project, r["id"]) for r in data.get("findings", []) if r.get("id"))
        if call["name"] == "review_priorities":
            seen.update((r.get("key"), r.get("id")) for r in data.get("items", []))
        if call["name"] == "review_verify":
            key = project, call["args"].get("finding")
            if key in seen and data.get("id") == key[1]:
                gates[key] = data
    return gates


def delivered(trace, result, view, findings):
    checks = result["checks"]
    require(trace["status"] == "completed" and view["source"] == "Nexent")
    require(
        all(checks.get(k) is True for k in ("completed", "delegated", "located", "read", "scope", "final"))
    )
    require(not checks["incomplete_finish"] and not checks["release_blocked"] and not checks["rejected"])
    require(result["answer"].strip() and result["answer"] == view["answer"])
    answers = [e["text"] for e in trace["events"] if e["type"] == "final_answer"]
    require(answers and answers[-1] == result["answer"])
    items = view["verified_items"]
    require(len(items) == len(result["verified_items"]) == checks["source_verified"])
    seen = set()
    responses = reviewed(trace)
    for draft, item in zip(result["verified_items"], items):
        key = item["project"], item["id"]
        require(key not in seen and key in responses and key in findings)
        seen.add(key)
        row, commit = findings[key], responses[key]
        require(all(item[k] == v for k, v in draft.items()))
        require(all(commit[k] == item[k] for k in ("text", "checks", "status", "pages")))
        require(item["text"] == row["text"] and item["evidence"] == row["evidence"])
        gates = item["checks"]
        require(
            item["status"] != "拒绝"
            and False not in gates.values()
            and all(gates.get(k) is True for k in ("version", "quote", "scope"))
        )
    return items


def outcome(items, findings, hits):
    """Primary rank is the displayed order. Do not skip ineligible items to improve rank."""
    valid, marked = [], []
    for i, item in enumerate(items, 1):
        key = item["project"], item["id"]
        row = findings[key]
        if item["checks"].get("calculation") is True:
            valid.append(row)
            if key in hits:
                marked.append(i)
    return dict(
        verified_items=len(items),
        substantive_items=len(valid),
        supported=bool(valid),
        verified_knowledge=sum(f.get("series_origin") == "knowledge" for f in valid),
        verified_model=sum(f.get("series_origin") == "model" for f in valid),
        anomalous=any(f.get("status") == "conflict" for f in valid),
        consistent=any(f.get("status") == "consistent" for f in valid),
        target_rank=min(marked, default=None),
        target_verified=bool(marked),
        primary=bool(marked and marked[0] <= 3),
    )


def parse_run(root, trial, case, arm, t, record, first_keys):
    first = arm == "first"
    base = root / ("first" if first else trial) / (case if first else case + arm)
    if not base.is_dir():
        return
    record["state"] = "partial"
    if first:
        snaps = list(base.glob("upload/private-intake/*/r1.json"))
        if len(snaps) != 1:
            return
        snap = snaps[0]
        state = sealed(snap, first_keys[snap.relative_to(root).as_posix()])
    else:
        snap = base / "snapshot/r1.json"
        if not snap.exists() or not (base / "reader.json").exists():
            return
        state = sealed(snap)
    (doc,) = state["documents"]
    code = doc["code"]
    require(re.fullmatch(r"[A-Za-z0-9_-]+", code) and doc["sha256"] == t["sha256"])
    require(sha(snap.parent / (code + ".pdf")) == t["sha256"])
    index = sealed(snap.parent / (code + ".json"), doc["index_sha256"])
    require(index["project_code"] == code and index["source_sha256"] == t["sha256"])
    cells = {a["asset_id"]: a for a in index["assets"]}
    findings = {(p["audit"]["key"], f["id"]): f for p in state["projects"] for f in p["audit"]["findings"]}
    hits = {key for key, f in findings.items() if hit(f, t, code, cells)}
    require(len(hits) <= 1)
    origin = findings[next(iter(hits))]["series_origin"] if hits else None
    require(origin is None or origin in ORIGINS)
    if first:
        record.update(
            reader_calls=doc["model_calls"],
            reader_errors=len(doc["semantic"]["errors"]) + len(doc["column_audit"]["errors"]),
            ingest_s=sealed(base / "upload/summary.json")["seconds"],
        )
    else:
        info = sealed(base / "reader.json")
        (receipt,) = info["receipts"]
        grid = (
            root
            / ("grids8" if trial in ("trial9", "trial10", "trial11") else "grids" + trial[len("trial") :])
            / case
            / "r1.json"
        )
        require(
            info["arm"] == arm
            and receipt == doc["relations"]
            and info["source"] == sha(grid)
            and receipt["sha256"] == t["sha256"]
        )
        require(state["question"] == QUESTION and 0 <= receipt["errors"] <= receipt["calls"] <= 4)
        votes = receipt["decisions"]
        require(
            set(votes.values()) <= set(ORIGINS)
            and re.fullmatch("[a-f0-9]{64}", receipt["candidate_digest"])
            and receipt["available"] - len(votes) == receipt["unresolved"] >= 0
        )
        if arm in ("A", "B"):
            require(not receipt["calls"] and "model" not in votes.values())
        if arm in ("A", "C"):
            require(not receipt["experience"] and "knowledge" not in votes.values())
        else:
            profile = root / ("experience" + trial[len("trial") :] + ".json")
            if case in ("K1", "L1"):
                profile = root / ("transfer10.json" if trial in ("trial10", "trial11") else "transfer.json")
            if not profile.exists():
                profile = root / "experience.json"
            require(receipt["experience"] == sealed(profile)["version"])
        for f in findings.values():
            if "series_group" in f:
                require(votes[f["series_group"]] == f["series_origin"])
        counts = Counter(votes.values())
        record.update(
            header_rows=receipt.get("header_rows", 0),
            reader_calls=receipt["calls"],
            reader_errors=receipt["errors"],
            ingest_s=info["seconds"],
            candidate_count=receipt["available"],
            candidates_sha256=receipt["candidate_digest"],
            unresolved=receipt["unresolved"],
            knowledge_rows=counts["knowledge"],
            knowledge_used=bool(counts["knowledge"]),
            model_rows=counts["model"],
            rule_rows=counts["rule"],
        )
    record.update(
        parsed=bool(hits),
        parser_complete=True,
        target_origin=origin,
        knowledge_target=origin == "knowledge",
        model_target=origin == "model",
    )
    run = base / "run"
    trace_path = run / "trace.json"
    if not trace_path.exists():
        record["state"] = "no_trace"
        return
    trace = sealed(trace_path)
    require(trace["question"] == QUESTION and trace["revision"] == state["revision"])
    usage = trace.get("usage") or []
    record.update(
        traced=True,
        runtime_s=trace["seconds"],
        runtime_requests=len(usage),
        combined_s=round(trace["seconds"] + record["ingest_s"], 3),
    )
    if usage and all(type(v.get(k)) is int for v in usage for k in ("input", "output")):
        record.update(
            input_tokens=sum(v["input"] for v in usage), output_tokens=sum(v["output"] for v in usage)
        )
    if not (run / "result.json").exists():
        record["state"] = "no_result"
        return
    result = sealed(run / "result.json")
    checks = result["checks"]
    record.update(
        submitted=checks["submitted"],
        rejected=checks["rejected"],
        release_blocked=checks["release_blocked"],
        invalid_calls=checks["invalid_calls"],
        incomplete_finish=checks["incomplete_finish"],
        runtime_verified=len(result["verified_items"]),
        free_text=bool(result["answer"].strip()),
        draft_target_mention=draft_marker(result["answer"], t),
    )
    if not (run / "view.json").exists():
        record["state"] = "no_view"
        return
    view = sealed(run / "view.json")
    require(view["revision"] == state["revision"])
    items = delivered(trace, result, view, findings)
    record.update(state="delivered", draft_warning=view["draft_warning"], **outcome(items, findings, hits))


def score(root, trial, case, arm, t, first_keys):
    row = dict(
        case=case,
        arm=arm,
        state="not_run",
        parser_complete=False,
        parsed=False,
        traced=False,
        knowledge_used=False,
        knowledge_target=False,
        model_target=False,
        free_text=False,
        draft_target_mention=False,
        **outcome([], {}, set()),
    )
    try:
        parse_run(root, trial, case, arm, t, row, first_keys)
    except (OSError, ArithmeticError, ValueError, TypeError, IndexError, KeyError, AttributeError):
        row["state"] = "invalid_capture"
    return row


def summarize(rows):
    counts = Counter(r["state"] for r in rows)
    ratios = (
        "parser_complete",
        "traced",
        "parsed",
        "knowledge_used",
        "knowledge_target",
        "model_target",
        "free_text",
        "draft_target_mention",
        "verified_items",
        "supported",
        "target_verified",
        "primary",
        "consistent",
        "anomalous",
        "incomplete_finish",
        "release_blocked",
        "rejected",
        "submitted",
        "draft_warning",
        "invalid_calls",
        "header_rows",
        "knowledge_rows",
        "model_rows",
        "reader_calls",
        "reader_errors",
        "verified_knowledge",
        "verified_model",
    )
    metrics = {k: sum(int(r.get(k, 0)) for r in rows) for k in ratios}
    timed = [r["runtime_s"] for r in rows if r.get("runtime_s") is not None]
    return dict(
        denominator=len(rows),
        states=dict(counts),
        **metrics,
        empty_deliveries=sum(r["state"] == "delivered" and not r["supported"] for r in rows),
        reader_measured_n=sum("reader_calls" in r for r in rows),
        elapsed_n=len(timed),
        mean_runtime_s=round(sum(timed) / len(timed), 2) if timed else None,
    )


def paired(rows, a, b):
    """Report b-a for matched inputs only. Failures remain zero, missing cells are not pairs."""
    by = {(r["case"], r["arm"]): r for r in rows}
    pairs = []
    for k in sorted({r["case"] for r in rows}):
        u, v = by[k, a], by[k, b]
        if not (u["parser_complete"] and v["parser_complete"]):
            continue
        require(u["candidates_sha256"] == v["candidates_sha256"])
        pairs.append((u, v))
    traced = [(u, v) for u, v in pairs if u["traced"] and v["traced"]]
    return dict(
        parser_pairs=len(pairs),
        runtime_pairs=len(traced),
        parsed_delta=sum(v["parsed"] - u["parsed"] for u, v in pairs) if pairs else None,
        calls_delta=sum(v["reader_calls"] - u["reader_calls"] for u, v in pairs) if pairs else None,
        primary_delta=sum(v["primary"] - u["primary"] for u, v in traced) if traced else None,
    )


def report(root, trial="trial"):
    require(re.fullmatch(r"trial\d*", trial))
    lock = sealed(root / "locked.json")
    first_keys = {k.replace("\\", "/"): v for k, v in sealed(root / "first-lock.json").items()}
    for key, expected in first_keys.items():
        require(
            key.startswith(("first/", "gold/"))
            and ".." not in Path(key).parts
            and sha(root / key) == expected
        )
    pdf_hashes = lock["first"] | lock["holdout"]
    new_cases = ()
    if trial in ("trial8", "trial9") and (root / "fresh-lock.json").exists():
        new = sealed(root / "fresh-lock.json")
        require(new["experiment"] == sha(root / "experiment8.json"))
        require(new["protocol"] == sha(root / "continuation.md"))
        new_cases = ("J1", "J2")
        for k in new_cases:
            require(new["gold"][k] == sha(root / "gold" / (k + ".json")))
            pdf_hashes[k] = new["pdf"][k]
    keys = {c: gold(root, c, pdf_hashes[c]) for c in REGRESSION + HOLDOUT + new_cases}
    first = [score(root, trial, k, "first", keys[k], first_keys) for k in REGRESSION]
    rows = [score(root, trial, k, a, keys[k], first_keys) for k in keys for a in "ABCD"]
    groups = {}
    populations = [
        ("known_regression", REGRESSION),
        ("held_out" if not new_cases else "reserved_regression", HOLDOUT),
        ("original_six", REGRESSION + HOLDOUT),
    ]
    if new_cases:
        populations.append(("fresh" if trial == "trial8" else "fresh_regression", new_cases))
    for label, cases in populations + [("all", tuple(keys))]:
        batch = [r for r in rows if r["case"] in cases]
        groups[label] = dict(
            arms={a: summarize([r for r in batch if r["arm"] == a]) for a in "ABCD"},
            deltas={b + "-" + a: paired(batch, a, b) for a, b in ("AB", "CD", "AC", "BD")},
        )
    return dict(
        schema=1,
        trial=trial,
        first=summarize(first),
        groups=groups,
        rows=first + rows,
        notes=[
            "Primary counts packages, not rows. It requires the selected verified result in slots 1-3.",
            "Free-text co-mentions are not scored. Unlabelled findings are not counted as errors.",
            "Runtime seconds exclude upload. Reader times exclude shared grid recovery.",
            "Prices unavailable. Runtime tokens do not include the separate table reader.",
            "Paired effects are counts, not percentage points. Untraced pairs are not compared.",
        ],
    )


def final_holdout(root):
    """Score the final two pre-annotated enterprises separately from any reruns."""
    cfg = sealed(root / "experiment12.json")
    require(cfg["question"] == QUESTION and cfg["reserve"] == ["M1", "M2"])
    profile = sealed(root / "experience12.json")
    require(cfg["profile"] == profile["version"] == sealed(root / "transfer-lock.json")["profile"])
    result = {}
    seen = {profile["source"]}
    for case in cfg["reserve"]:
        lock = sealed(root / (case + "-lock.json"))
        require(lock["freeze"] == sha(root / "experiment12.json") and lock["pdf"] not in seen)
        require(lock["gold"] == sha(root / "gold" / (case + ".json")))
        seen.add(lock["pdf"])
        key = gold(root, case, lock["pdf"])
        rows = [score(root, "trial12", case, a, key, {}) for a in "ABCD"]
        result[case] = dict(
            rows=rows, deltas={b + "-" + a: paired(rows, a, b) for a, b in ("AB", "CD", "AC", "BD")}
        )
    return result


def transfer_report(root, trial):
    """K1 and L1 are sequential stress tests. M1/M2 are a separate frozen cohort."""
    require(trial in ("trial9", "trial10", "trial11", "trial12"))
    if trial == "trial12":
        return final_holdout(root)
    cfg = sealed(root / "experiment9.json")
    stress = sealed(root / "stress-lock.json")
    require(
        stress["freeze"] == sha(root / "experiment9.json")
        and stress["profile"] == sealed(root / "transfer.json")["version"]
    )
    require(sha(root / "gold/K1.json") == cfg["answer"])
    targets = {"K1": gold(root, "K1", cfg["reserve"])}
    if trial in ("trial10", "trial11"):
        f = sealed(root / "experiment10.json")
        seal = sealed(root / "transfer-lock.json")
        require(
            seal["freeze"] == sha(root / "experiment10.json")
            and seal["profile"] == sealed(root / "transfer10.json")["version"]
        )
        require(sha(root / "gold/L1.json") == f["answer"])
        targets["L1"] = gold(root, "L1", f["reserve"])
    result = {}
    for k, t in targets.items():
        rows = [score(root, trial, k, a, t, {}) for a in "ABCD"]
        result[k] = dict(
            rows=rows, deltas={b + "-" + a: paired(rows, a, b) for a, b in ("AB", "CD", "AC", "BD")}
        )
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("--trial", default="trial")
    p.add_argument("--out", type=Path)
    p.add_argument("--transfer", action="store_true")
    opts = p.parse_args()
    result = transfer_report(opts.root, opts.trial) if opts.transfer else report(opts.root, opts.trial)
    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if opts.out:
        with opts.out.open("x", encoding="utf8") as f:
            f.write(text + "\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
