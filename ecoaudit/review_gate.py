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
from ecoaudit.intake_facts import clean
from ecoaudit.review_emissions import assess, PLASTICS, PLASTIC_SOURCE, PRODUCER, RESIN_SOURCE


def digest(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()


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


def _basis_arithmetic(b):
    """Independent, rational replay of the report and the hypothetical mass."""
    parts = list(map(_number, b["components_t"]))
    total, reported, base, raw, limit, flow, hours = (
        _number(b[k])
        for k in ("sum_t", "reported_t", "base_m3_t", "raw_mg_m3", "limit_mg_m3", "hourly_m3", "hours")
    )
    if (
        len(parts) < 2
        or min(*parts, reported, base, limit, flow, hours) <= 0
        or raw < 0
        or hours > 24
        or total != sum(parts)
        or total == reported
    ):
        return False

    def matches(value, printed):
        # On a positive number, half-up is exact at the printed precision.
        scale = 10 ** max(0, -Decimal(printed).as_tuple().exponent)
        return (2 * value * scale + 1) // 2 == _number(printed) * scale

    volume = flow * hours
    if not matches(volume / reported, b["reported_m3_t"]):
        return False
    for prefix, mass in (("reported", reported), ("trial", total)):
        concentration = raw * volume / (base * mass) if volume > base * mass else raw
        if (
            not matches(concentration, b[prefix + "_mg_m3"])
            or (concentration > limit) is not b[prefix + "_over"]
        ):
            return False
    return True


def _resin_applicable(row, quotes):
    """Fail closed for unbound kg/t comparisons, including stale review snapshots.

    Use only the evidence submitted for final review. A report's own limits
    table is never proof of the site's industry or emitting process.
    """
    if row.get("unit_scope") and row.get("comparison"):
        return False
    lines = [clean(q["text"]) for q in quotes]
    if row.get("unit_scope") == "excluded_plastics":
        return (
            any(PLASTICS.search(t) for t in lines)
            and any(PLASTIC_SOURCE.search(t) for t in lines)
            and not any(PRODUCER.search(t) or RESIN_SOURCE.search(t) for t in lines)
        )
    if row.get("unit_scope") == "excluded_silicone":
        return any("有机硅树脂" in t and RESIN_SOURCE.search(t) for t in lines)
    if row.get("comparison", {}).get("unit") != "kg/t":
        return True
    if any(PLASTICS.search(t) or PLASTIC_SOURCE.search(t) for t in lines):
        return False
    return any(PRODUCER.search(t) for t in lines) and any(
        RESIN_SOURCE.search(t)
        and "有机硅" not in t
        and "非甲烷总烃" in t
        and re.search(r"(?:聚丙烯|聚乙烯|聚苯乙烯|ABS)树脂", t, re.I)
        and re.search(r"DA\d{3,5}", t, re.I)
        for t in lines
    )


def _arithmetic(row):
    if b := row.get("basis_replay"):
        return _basis_arithmetic(b)
    ev = row["evidence"]
    if row.get("kind") == "period_repeat":
        info = row["period_replay"]
        factors = {"kg": 1, "千克": 1, "公斤": 1, "吨": 1000, "t": 1000}
        masses = [_number(e["value"]) * factors[e["unit"]] for e in ev]
        return (
            len(masses) == 2
            and min(masses) >= 0
            and ev[0]["code"] == ev[1]["code"]
            and masses == list(map(_number, info["kg"]))
            and (masses[0] == masses[1]) is info["same"]
        )
    if row.get("kind") == "period_question":
        return (
            len(ev) == 3
            and [e["unit"] for e in ev] == ["kg/月", "kg/年", "kg/年"]
            and _number(ev[0]["value"]) == _number(ev[2]["value"]) > 0
            and 12 * _number(ev[0]["value"]) == _number(ev[1]["value"])
        )
    if row.get("kind") == "equipment_volume":
        info = row["volume_replay"]

        def litres(raw):
            m = re.fullmatch(r"(\d+(?:\.\d+)?)(mL|ml|毫升|L|l|公升|升|m3|立方米)", raw)
            if not m:
                raise ValueError("无效设备容积")
            value = _number(m[1])
            if m[2] in {"ml", "mL", "毫升"}:
                return value / 1000
            if m[2] in {"m3", "立方米"}:
                return value * 1000
            return value

        before, quoted, after = map(litres, info["raw"])
        return (
            before == quoted
            and before != after
            and min(before, after) > 0
            and list(map(_number, info["litres"])) == [before, after]
            and len(ev) >= 2
            and all(
                e["unit"] == "L"
                and _number(e["value"]) == (before if i == 0 or e["role"] == "批复列明规格" else after)
                for i, e in enumerate(ev)
            )
        )
    if row.get("kind") == "production_scope":
        info = row["capacity_replay"]
        before, quoted, after = (_number(info[k]) for k in ("design", "quoted", "built"))
        return (
            before == quoted
            and before != after
            and before > 0
            and after >= 0
            and len(ev) == 2
            and [_number(e["value"]) for e in ev] == [before, after]
            and all(e["unit"] == info["unit"] for e in ev)
        )
    if f := row.get("formula"):
        vals = [e["value"] for e in ev]
        if f["values"] != vals or row["expected"] != vals[-1]:
            return False
        # Input masses carry mass dimension, frequency and ratios are multipliers.
        bound = {
            f"e{i}": (_number(e["value"]), int(e["unit"].startswith("kg"))) for i, e in enumerate(ev[:-1], 1)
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
            peak == Decimal(cm["peak"]) and cap - peak == Decimal(cm["margin"]) and (peak > cap) == cm["over"]
        )
    if t := row.get("annual"):
        return (Decimal(t["value"]) > Decimal(t["limit"])) == ("超过所列" in row["text"])
    if m := re.search(r"相差 ([-\d.]+) 台", row["text"]):
        return len(ev) == 2 and Decimal(str(ev[0]["value"])) - Decimal(str(ev[1]["value"])) == Decimal(m[1])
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
                idx.project_code != k or idx.source_sha256 != by_code[k]["sha256"] for k, idx in refs.items()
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
                if key == "resin" and not _resin_applicable(row, quotes):
                    checks["standard"] = False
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
            or row.get("unit_scope") == "unconfirmed"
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
