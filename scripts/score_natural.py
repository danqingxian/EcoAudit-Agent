"""Replay the predeclared natural-language study with trace-bound human-readable judgments."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from statistics import mean

from .nexent_natural_spec import BUDGET, COMMON, QUESTIONS, ROOT
from .run_natural import read, save, schedule, sha
from .nexent_natural_spec import policy, skills

CHECKS = ("version", "quote", "scope", "calculation", "standard")
SANDBOX = {"outlets": "dahua", "balance": "huainan", "repair": "demo"}
REVIEWS = {"budget": ("G1", "G-EXECUTION"), "purchase": ("M1", "M-ACCEPT")}
NATIVE = {"read_skill_md", "read_skill_config", "knowledge_base_search"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(condition, name):
    if not condition:
        raise ValueError(name)


def passed(data):
    return (isinstance(data, dict) and data.get("passed") is True
            and all((data.get("checks") or {}).get(k) is True for k in CHECKS))


def gate(case, tools):
    """Require a certificate for the requested subject, never count quoted text or a different row."""
    if case not in SANDBOX and case not in REVIEWS and case != "fill":
        return None
    for tool in tools:
        name, data = tool["name"], tool.get("data")
        if not tool["success"] or not isinstance(data, dict):
            continue
        if case in SANDBOX and name in {"v2_sandbox", "v2_checks"}:
            if data.get("case") == SANDBOX[case] and passed(data.get("gate")):
                return True
        if case in REVIEWS and name == "v2_verify_review" and passed(data):
            if ((data.get("project"), data.get("rule")) == REVIEWS[case]
                    and data.get("subject") == "total" and data.get("cross_document") is True):
                return True
        if case == "fill" and name == "verify_finding" and passed(data):
            args = tool["args"]
            evidence = args.get("evidence") or (args.get("finding") or {}).get("evidence", [])
            expected = {("AEIA", "AEIA_P034_TXT_L015"), ("ASPEC", "ASPEC_P059_TXT_L011")}
            if expected <= {(e.get("project_code"), e.get("asset_id")) for e in evidence}:
                return True
    return False


def invalid(tool):
    if not tool["success"] or tool.get("blocked"):
        return True
    name, data = tool["name"], tool["data"]
    if not isinstance(data, dict):
        return False
    if name == "v2_locate":
        return data.get("status") != "matched"  # A matched EIA has no fiscal review rows.
    if name in {"verify_finding", "v2_verify_review"}:
        return data.get("passed") is False
    if name in {"search_assets", "get_table"}:
        return data.get("result") == []
    if name == "v2_search":
        return data.get("items") == []
    if name == "v2_evidence":
        return not data.get("finding")
    return bool(data.get("error")) or data.get("status") == "error"


def terminal(trace):
    return next((e["text"].strip() for e in reversed(trace["events"])
                 if e["type"] == "final_answer" and not e.get("invocation") and e["text"].strip()), "")


def measure(trace, grade):
    tools, events, rows = trace["tools"], trace["events"], trace["ledger"]
    native = [e for e in events if e["type"] == "tool" and e["name"] in NATIVE]
    # Indices in the review file are one-based MCP calls, then native calls in event order.
    calls = tools + native
    wrong = set(grade["wrong"])
    invalid_ids = {i for i, t in enumerate(tools, 1) if invalid(t)} | set(grade.get("invalid", []))
    check((wrong | invalid_ids) <= set(range(1, len(calls)+1)), "review index out of bounds")
    observed = [r for r in rows if type(r.get("input")) is int and type(r.get("output")) is int]
    complete = bool(rows) and len(observed) == len(rows)
    seen = Counter((t["name"], t["sha256"]) for i, t in enumerate(tools, 1)
                   if i not in invalid_ids and t.get("sha256"))
    certificate = gate(trace["case"], tools)
    answer = bool(terminal(trace))
    check(type(grade["business"]) is bool and grade["reason"] and
          (not grade["business"] or (answer and trace["status"] == "completed")), "invalid grading")
    check(len(rows) <= BUDGET["model_calls"], "request budget breached")
    return dict(status=trace["status"], final=answer, business=grade["business"], gate=certificate,
                success=grade["business"] and certificate is not False, seconds=trace.get("seconds"),
                steps=len(rows), input=sum(r["input"] for r in observed) if complete else None,
                output=sum(r["output"] for r in observed) if complete else None,
                usage_missing=len(rows)-len(observed),
                known_tokens=sum(r["input"] + r["output"] for r in observed),
                calls=len(calls), wrong=len(wrong),
                invalid=len(invalid_ids), bad=len(wrong | invalid_ids), invalid_calls=sorted(invalid_ids),
                duplicate=sum(n-1 for n in seen.values()), skills=sum(e["name"].startswith("read_skill_")
                for e in native), searches=sum(e["name"] == "knowledge_base_search" for e in native),
                delegations=sum(e["type"] == "subagent_start" for e in events),
                hits=sum(bool(e.get("hits")) for e in events if e["type"] == "search_content"))


def summary(items):
    totals = {k: sum(i[k] for i in items) for k in ("business", "success", "calls", "bad", "wrong",
              "invalid", "duplicate", "steps", "skills", "searches", "delegations", "hits", "usage_missing", "known_tokens")}
    totals.update(n=len(items), gates=sum(i["gate"] is True for i in items),
                  eligible=sum(i["gate"] is not None for i in items),
                  timeouts=sum(i["status"] == "timeout" for i in items),
                  no_answer=sum(not i["final"] for i in items))
    totals["tokens_per_task_floor"] = totals["known_tokens"] / len(items)
    for k in ("steps", "seconds", "input", "output"):
        values = [i[k] for i in items if i[k] is not None]
        totals["mean_" + k] = round(mean(values), 2) if values else None
        totals[k + "_n"] = len(values)
    tokens = [i["input"] + i["output"] for i in items if i["input"] is not None]
    totals["mean_tokens"] = round(mean(tokens), 2) if tokens else None
    for k in ("bad", "wrong", "invalid"):
        totals[k + "_pct"] = round(100*totals[k]/totals["calls"], 2) if totals["calls"] else None
    return totals


def score(folder, reviews):
    protocol = read(folder / "protocol.json")
    bindings = read(folder / "bindings.json")
    check(read(folder / "verified.json") == dict(unchanged=True, binding_sha256=sha(bindings)), "binding drift")
    check(protocol["budget"] == BUDGET and protocol["questions"] == QUESTIONS and
          protocol["legacy_subset"] == list(COMMON) and protocol["baseline_digest"] == bindings["baseline_digest"]
          and protocol["scoring_sha256"] == digest(ROOT / "docs/day11-12-protocol.md"), "protocol drift")
    revision = protocol.get("revision", False)
    from .natural_revision import revised
    team, flat = revised() if revision else policy()
    check(sha([team, flat, skills()]) == protocol["policy_sha256"], "role or skill drift")
    check(protocol["jobs"] == [list(j) for j in schedule(revision)], "schedule drift")
    records, profiles = {}, {}
    for case, arm in schedule(revision):
        key = case + "-" + arm
        path = folder / (key + ".json")
        trace, grade = read(path), reviews[key]
        start = read(folder / (key + ".start.json"))
        check(digest(path) == grade["sha256"] and trace["question_sha256"] == start["question_sha256"]
              == sha(QUESTIONS[case]) and start["started"] == trace["started"]
              and (trace["case"], trace["arm"]) == (case, arm), "trace drift " + key)
        records[key] = measure(trace, grade)
        for row in trace["ledger"]:
            profiles[sha(row["profile"])] = row["profile"]
    check(set(records) == set(reviews) and len(profiles) == 1, "different runs/models")
    profile = next(iter(profiles.values()))
    check(profile["temperature"] == BUDGET["temperature"] and profile.get("max_tokens",
          profile.get("max_completion_tokens")) == BUDGET["max_output"], "different sampling")
    groups = {selection + "-" + arm: summary([records[q + "-" + arm] for q in cases])
              for selection, cases, arms in [("common", COMMON, ("legacy", "flat", "team")),
                                             ("all", QUESTIONS, ("flat", "team"))] for arm in arms if not revision or arm != "legacy"}
    return dict(protocol_sha256=digest(folder / "protocol.json"), profile=profile,
                aggregates=groups, records=records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--reviews", type=Path, default=ROOT / "docs/day11-12-judgments.json")
    parser.add_argument("--save", type=Path)
    args = parser.parse_args()
    result = score(args.folder, read(args.reviews))
    if args.save:
        save(args.save, result)
    print(json.dumps(result["aggregates"], ensure_ascii=False, indent=2))
