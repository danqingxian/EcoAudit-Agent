"""Portable, reviewable schema examples, never table values or company strings."""

from __future__ import annotations
import re
from collections import defaultdict
from ecoaudit.core.domain_registry import digest
from .evidence_grid import clean
from .relation_reader import _BLOCK, _PERIOD, _sequence, candidates

POLICY = "bounded-observation-groups/1"


def _schema(item, index):
    # Learn the relation between a measure and its peers in a grouped header.
    # Count cycles from the receiving table. The source period is never carried over.
    if item["op"] != "mean" or item["mode"] == "cross_table":
        return
    if item["unit"] not in ("mg/m3", "mg/L", "kg/h", "m3/h"):
        return
    body = [index.get(ref) for ref in item["context"]]
    n = len(item["ids"]) - 1
    heads = body[:n]
    if len(heads) != n or not all(_sequence(a) for a in heads):
        return
    nums = [_sequence(a) for a in heads]
    runs = nums.count(1)
    if not runs or n % runs or n // runs < 2 or nums != list(range(1, n // runs + 1)) * runs:
        return
    meta = body[n + 1 :]
    text = "".join(clean(a.text) for a in meta)
    if _BLOCK.search(text) or re.search("不同|折合|基准|折标|估计|计划|参考值|加权|中位|方差", text):
        return
    periods = {clean(a.text) for a in meta if _PERIOD.fullmatch(clean(a.text))}
    if runs > 1 and (len(periods) != runs or re.search("日均|分组|每批|各自", body[n].text)):
        return
    if "折算" in text and "实测" in text:
        return
    if "浓度" in text:
        role = "converted" if "折算" in text else "measured" if "实测" in text else "unqualified"
    elif "速率" in text:
        role = "rate"
    elif "流量" in text or "风量" in text:
        role = "flow"
    else:
        return
    return dict(measure=role, unit=item["unit"], statistic=item["op"], cycle_size=n // runs)


def _families(index, items):
    grouped = defaultdict(list)
    for r in items:
        key = tuple(r["context"][: len(r["ids"]) - 1])
        if signature := _schema(r, index):
            grouped[key].append((r["key"], signature))
    result = {}
    for group in grouped.values():
        roles = sorted({s["measure"] for _, s in group})
        for key, s in group:
            result[key] = dict(**s, peers=roles)
    return result


def learn(doc, index, keys, *, reviewer):
    """Explicit local review. Does not grant approval, publish, or train on the recipient."""
    if not doc.get("company") or not reviewer or not keys or index.source_sha256 != doc["sha256"]:
        raise ValueError("缺少来源、复核者或经核对的关系")
    cases = candidates(index)
    families = _families(index, [x for x in cases if x["key"] in keys])
    if set(families) != set(keys):
        raise ValueError("样例需有实测口径及完整分组依据")
    patterns = {digest(x): x for x in families.values()}
    record = dict(
        policy=POLICY,
        status="trial",
        source=doc["sha256"],
        company_hash=digest(clean(doc["company"])),
        reviewer_hash=digest(reviewer),
        examples=sorted(keys),
        patterns=[patterns[k] for k in sorted(patterns)],
    )
    return dict(record, version=digest(record))


def validate(profile, doc=None, *, expected=None):
    record = {k: v for k, v in profile.items() if k != "version"}
    if (
        (set(record) - {"layouts"})
        != {"policy", "source", "company_hash", "reviewer_hash", "examples", "patterns", "status"}
        or record["policy"] != POLICY
        or record["status"] not in ("trial", "approved")
        or not (record["patterns"] or record.get("layouts"))
        or digest(record) != profile.get("version")
        or (expected is not None and profile["version"] != expected)
        or not all(
            re.fullmatch("[0-9a-f]{64}", record[k]) for k in ("source", "company_hash", "reviewer_hash")
        )
        or any(not re.fullmatch("[0-9a-f]{20}", k) for k in record["examples"])
    ):
        raise ValueError("试用经验版本不符")
    layouts = record.get("layouts", {})
    if not isinstance(layouts, dict) or len(layouts) > 32:
        raise ValueError("无效的试用表头")
    for k, plan in layouts.items():
        if (
            not re.fullmatch("[0-9a-f]{64}", k)
            or not isinstance(plan, dict)
            or set(plan) != {"readings", "summary", "op"}
            or type(plan["summary"]) is not int
            or not 3 <= plan["summary"] <= 13
            or plan["op"] not in ("mean", "sum")
            or not isinstance(plan["readings"], list)
            or any(type(n) is not int for n in plan["readings"])
            or plan["readings"] != list(range(1, plan["summary"]))
        ):
            raise ValueError("无效的试用表头")
    for pattern in record["patterns"]:
        if (
            set(pattern) != {"measure", "unit", "statistic", "cycle_size", "peers"}
            or pattern["statistic"] != "mean"
            or pattern["unit"] not in {"mg/m3", "mg/L", "kg/h", "m3/h"}
            or not 2 <= pattern["cycle_size"] <= 12
            or pattern["measure"] not in pattern["peers"]
            or set(pattern["peers"]) - {"measured", "unqualified", "converted", "flow", "rate"}
        ):
            raise ValueError("无效分组经验")
    if doc is not None and (
        record["source"] == doc["sha256"]
        or not doc.get("company")
        or digest(clean(doc["company"])) == record["company_hash"]
    ):
        return False
    return True


def matches(profile, items, index):
    """An example can clarify basis within a group, not join tables or alter numbers."""
    accepted = set()
    for key, schema in _families(index, items).items():
        for pattern in profile["patterns"]:
            if all(schema[k] == v for k, v in pattern.items() if k != "peers") and set(
                pattern["peers"]
            ) <= set(schema["peers"]):
                accepted.add(key)
    return accepted
