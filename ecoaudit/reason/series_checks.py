"""Bind a measured series to its own reported aggregate, with raw-unit projections."""

from collections import defaultdict
from fractions import Fraction

from ecoaudit.core.units import as_float, number, quantity
from ecoaudit.reason.ledger import Ledger


KINDS = {"series_mean", "series_sum", "series_rate"}


def _expression(op, variables):
    if op == "rate":
        return "*".join(variables)
    total = "+".join(variables)
    return f"({total})/{len(variables)}" if op == "mean" else total


def bindings(rows, rule):
    groups = defaultdict(list)
    for row in rows:
        if "series_group" in row:
            groups[row["document"], row["series_group"]].append(row)
    for (_, group), parts in groups.items():
        parts.sort(key=lambda r: r["series_index"])
        target = parts[-1]
        op = target["series_op"]
        units = [r["unit"] for r in parts]
        # Restrict this operator to the reader's bounded, homogeneous groups.
        # In particular, do not treat two equivalent dimensions as one basis.
        if (
            not group
            or not 3 <= len(parts) <= 13
            or f"series_{op}" not in KINDS
            or any(
                type(r["series_index"]) is not int or r["series_index"] != i for i, r in enumerate(parts)
            )
            or len({r["ids"][-1] for r in parts}) != len(parts)
            or any(
                r[k] != target[k]
                for r in parts
                for k in ("series_op", "series_label", "series_origin", "series_tolerance", "scope")
            )
            or target["scope"] != target["series_label"]
            or target["series_origin"] not in {"rule", "model", "knowledge"}
            or any(number(r["value"]) < 0 for r in parts)
            or number(target["series_tolerance"]) < 0
            or (units != ["mg/m3", "m3/h", "kg/h"] if op == "rate" else len(set(units)) != 1)
        ):
            raise ValueError("参与复算的序列不完整、重复或口径不符")
        samples = {f"x{i}": row for i, row in enumerate(parts[:-1])}
        cid, spec, aliases = rule(
            "series_" + op,
            target["series_label"],
            _expression(op, samples),
            dict(samples, target=target),
        )
        # The DSL computes in kg, m³ and h. A reported 0.01 mg/m³ is 1e-8 kg/m³.
        spec["atol"] = as_float(quantity(target["series_tolerance"], units[-1]).value)
        yield cid, spec, aliases


def finding(check, rows, evidence):
    """Display the actual reported units, never the DSL's normalized magnitudes."""
    target = rows[-1]
    op, unit = target["series_op"], target["unit"]
    values = [r["value"] for r in rows]
    result = dict(
        id=check["id"],
        kind="series_" + op,
        status=check["status"],
        op="eq",
        series_label=target["series_label"],
        series_origin=target["series_origin"],
        series_group=target["series_group"],
        series_tolerance=target["series_tolerance"],
        evidence=[evidence(r) for r in rows],
        expected=target["value"],
    )
    if check["status"] == "unknown":
        result["text"] = f"{check['label']}，该组原始数据有歧义，请核对原表。"
        return result
    lhs = as_float(Fraction(str(check["lhs"])) / quantity(1, unit).value)
    names = [f"e{i}" for i in range(1, len(rows))]
    expr = _expression(op, names) + ("/1000000" if op == "rate" else "")
    result["formula"] = dict(expression=expr, result=lhs, values=values)
    if op == "rate":
        calc = f"浓度 {values[0]:.12g} mg/m³ × 标干流量 {values[1]:.12g} m³/h ÷ 1000000，复算速率"
        action = "请核对同次采样的浓度、标干流量和速率换算。"
    else:
        display = "、".join(f"{v:.12g}" for v in values[:-1])
        statistic = "平均值" if op == "mean" else "合计"
        calc = f"原表分项 {display}，复算{statistic}"
        action = "请核对舍入前的原始记录、统计范围与汇总口径。"
    note = "按原表精度相符。" if check["status"] == "consistent" else "按表列读数复算不一致。" + action
    if op == "mean" and check["status"] == "conflict":
        # Keep the printed-value discrepancy. Indicate when ordinary input
        # rounding alone could explain it; never silently change the result.
        step = [Fraction(str(r.get("series_half_step", 0))) for r in rows]
        mean = sum(Fraction(str(v)) for v in values[:-1]) / (len(values) - 1)
        gap = abs(mean - Fraction(str(values[-1])))
        if gap <= step[-1] + sum(step[:-1]) / (len(step) - 1):
            result["rounding_possible"] = True
            note = "按展示数字有差异，分项和均值分别取整或舍入可能解释。请核对保留全精度的底表。"
        elif not min(values[:-1]) <= values[-1] <= max(values[:-1]):
            result["outside_range"] = True
            note = "所列均值超出本组读数范围，请先查原始底表是否错列或单位有误。"
    result["text"] = (
        f"{check['label']}，{calc}约为 {lhs:.10g} {unit}，原表写 {values[-1]:.12g} {unit}，{note}"
    )
    return result


def without_series(ledger):
    """Limit fault-tree construction to physically linked engineering constraints."""
    ids = {k for k, v in ledger.vars.items() if "series_group" not in (v.address or {})}
    if len(ids) == len(ledger.vars):
        return ledger
    view = Ledger(ledger.code)
    view.vars = {k: v for k, v in ledger.vars.items() if k in ids}
    view.claims = {k: v for k, v in ledger.claims.items() if v.var in ids}
    view.constraints = {k: v for k, v in ledger.constraints.items() if ids.issuperset(v.vars)}
    return view
