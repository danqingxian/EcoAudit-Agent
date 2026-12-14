"""Reopen only the pinned documents. Confirm findings, never sign a project opinion."""

from decimal import Decimal
from hashlib import sha256
from itertools import combinations
import json
import math
import re

from ecoaudit.calculation_check import _compute, _number
from ecoaudit.intake import reason, review
from ecoaudit.ontology.intake_graph import compile_review
from ecoaudit.review_emissions import assess


def digest(obj):
    return sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def anchors(row, indexes):
    seen = set()
    for e in row["evidence"]:
        idx = indexes[e["code"]]
        if not e["ids"] or not any(idx.get(i) and idx.get(i).page == e["page"] for i in e["ids"]):
            raise ValueError("原页不匹配")
        for aid in e["ids"]:
            a = idx.get(aid)
            if not a or a.asset_id != aid or not a.text.strip():
                raise ValueError("原文不完整")
            if aid not in seen:
                yield dict(code=e["code"], id=aid, page=a.page, text=a.text)
                seen.add(aid)


def _arithmetic(row):
    ev = row["evidence"]
    if f := row.get("formula"):
        vals = [e["value"] for e in ev]
        if f["values"] != vals or row["expected"] != vals[-1]:
            return False
        # Input masses carry mass dimension, frequency and ratios are multipliers.
        bound = {
            f"e{i}": (_number(e["value"]), int(e["unit"].startswith("kg")))
            for i, e in enumerate(ev[:-1], 1)
        }
        if f["expression"] == "e1" and len(bound) == 1:
            return ev[0]["unit"] == ev[-1]["unit"] and vals[0] == f["result"]
        result, power, used = _compute(f["expression"], bound)
        return (
            used == set(bound)
            and power == 1
            and math.isclose(float(result), f["result"], abs_tol=1e-8, rel_tol=1e-10)
        )
    if cm := row.get("comparison"):
        peak = max(map(Decimal, cm["values"]))
        cap = Decimal(cm["limit"])
        return (
            peak == Decimal(cm["peak"])
            and cap - peak == Decimal(cm["margin"])
            and (peak > cap) == cm["over"]
        )
    if t := row.get("annual"):
        return (Decimal(t["value"]) > Decimal(t["limit"])) == ("超过所列" in row["text"])
    if m := re.search(r"相差 ([-\d.]+) 台", row["text"]):
        return len(ev) == 2 and Decimal(str(ev[0]["value"])) - Decimal(str(ev[1]["value"])) == Decimal(
            m[1]
        )
    if "的差为" in row["text"] or "相差" in row["text"] and "kg/年" in row["text"]:
        m = re.search(r"(?:的差为|相差) ([-0-9.e+]+) kg", row["text"])
        if not m or len(ev) != 2 or ev[0]["unit"] != ev[1]["unit"]:
            return False
        return math.isclose(ev[1]["value"] - ev[0]["value"], float(m[1]), abs_tol=1e-8, rel_tol=1e-6)
    return None


def verify(row, refs, docs, standards):
    checks = dict(version=False, quote=False, scope=False, calculation=None, standard=None)
    result = dict(id=row["id"], status="拒绝", checks=checks, legal_determination=None)
    try:
        by_code = {d["code"]: d for d in docs}
        subset = [by_code[c] for c in by_code if c in refs]
        if (
            not refs
            or not {e["code"] for e in row["evidence"]} <= set(refs)
            or any(
                idx.project_code != k or idx.source_sha256 != by_code[k]["sha256"]
                for k, idx in refs.items()
            )
        ):
            return result
        checks["version"] = True
        quotes = list(anchors(row, refs))
        if not quotes or digest(quotes) != row["quote_digest"]:
            return result
        checks["quote"] = True
        if any(reason(a, b) for a, b in combinations(subset, 2)):
            return result
        if row["category"] == "standards":
            items, catalog, _ = assess(subset, refs)
            if key := row.get("standard"):
                checks["standard"] = key in catalog and catalog[key] == standards.get(key)
        elif row["category"] == "graph":
            _, v = compile_review(subset, refs)
            items = v["checks"] + v["diagnostics"]
        else:
            groups, _ = review(subset, refs.__getitem__)
            items = groups[0]["checks"]
        checks["calculation"] = _arithmetic(row)
        # IDs are local presentation handles. Compare every other field to a
        # fresh derivation, including expression, operands, scopes and text.
        expected = {k: v for k, v in row.items() if k not in {"id", "category", "quote_digest"}}
        if not any(expected == {k: v for k, v in x.items() if k != "id"} for x in items):
            return result
        checks["scope"] = True
        if False in checks.values():
            return result
        limited = (
            row.get("kind") in {"scope_review", "ledger"}
            or row.get("screen") in {"version", "route", "periods"}
            or row["category"] == "materials"
            or row.get("status") == "unknown"
        )
        status = "原文已核，判断待补证" if limited else "仅本项原文与比较已核"
        if any("_OCR_" in q["id"] for q in quotes):
            status = "扫描转写已对应，仍需核对原图"
        result.update(
            status=status,
            text=row["text"],
            boundary="核验仅限所列事实或参考筛查，不确认实际达标或违法。空项表示未执行该项核验。",
            pages=sorted({q["page"] for q in quotes}),
            quotes=[dict(page=q["page"], id=q["id"], excerpt=q["text"][:160]) for q in quotes[:5]],
        )
    except (KeyError, ValueError, TypeError, ArithmeticError, IndexError, SyntaxError):
        pass
    return result
