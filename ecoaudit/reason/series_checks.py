"""Bind a measured series to its own reported aggregate, with raw-unit projections."""

from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
import re

import yaml

from ecoaudit.core.units import as_float, number, quantity
from ecoaudit.parser.evidence_grid import clean, grids, numeric, scale
from ecoaudit.reason.ledger import Ledger


KINDS = {"series_mean", "series_sum", "series_rate"}


def _table_limit(grid, cells, context):
    """An adjacent limit belongs to this run only if all four table axes agree."""
    first, last = cells[0], cells[-1]
    vertical = first.col == last.col
    axis = int(vertical)
    cross = 1 - axis

    def aligned(a, b, dim):
        return all(abs(a.bbox[k] - b.bbox[k]) < 1.5 for k in (dim, dim + 2))

    def covers(a, b, dim):
        return a.bbox[dim] <= b.bbox[dim] + 1 and a.bbox[dim + 2] >= b.bbox[dim + 2] - 1

    if not all(aligned(a, first, cross) for a in cells):
        return
    adjacent = [
        a for a in grid.cells if aligned(a, last, cross) and abs(a.bbox[axis] - last.bbox[axis + 2]) < 1.5
    ]
    if len(adjacent) != 1 or (numeric(adjacent[0].text) or 0) <= 0:
        return
    limit = adjacent[0]
    labels = [
        a
        for a in grid.cells
        if aligned(a, limit, axis)
        and a.bbox[cross + 2] <= limit.bbox[cross] + 1
        and re.fullmatch(r"(?:标准|排放|执行标准|排放标准)?限值|标准值", clean(a.text))
    ]
    if len(labels) != 1 or not any(
        aligned(a, labels[0], cross) and aligned(a, last, axis) and re.search("平均|均值", clean(a.text))
        for a in context
    ):
        return
    # A merged point or pollutant must physically cover the samples AND the limit.
    # Do not carry headings down from the last row where a name happened to occur.
    scope = [
        a for a in context if covers(a, first, 1) and covers(a, limit, 1) and a.bbox[2] <= first.bbox[0] + 1
    ]
    if any(re.search("进气|入口|进口|进出口|无组织|厂界|环境空气", clean(a.text)) for a in scope):
        return
    points = [a for a in scope if re.search(r"出口|排放口|排气筒|DA\d{3,5}", clean(a.text))]
    metrics = [
        (m, h)
        for m in scope
        for h in grid.cells
        if aligned(m, h, 0)
        and h.bbox[3] <= m.bbox[1] + 1
        and re.fullmatch(r"(?:监测|检测|分析)?(?:项目|因子|指标)|污染物(?:名称)?", clean(h.text))
    ]
    units = [
        a for a in context if scale(a.text) == "mg/m3" and (aligned(a, first, 0) if vertical else a in scope)
    ]
    if len(metrics) != 1 or len(points) != 1 or len(units) != 1:
        return
    metric, heading = metrics[0]
    if metric is points[0] or re.search(
        r"[,、;和及]|折算|折合|基准|换算", clean(metric.text + units[0].text)
    ):
        return
    dates = [a for a in scope if re.fullmatch(r"(?:19|20)\d\d[.年/-]\d{1,2}[.月/-]\d{1,2}日?", clean(a.text))]
    if len(dates) > 1:
        return
    return dict(
        point=clean(points[0].text),
        metric=clean(metric.text),
        limit=str(numeric(limit.text)),
        values=[str(numeric(a.text)) for a in cells[:-1]],
        date=clean(dates[0].text) if dates else "",
        ids=[a.asset_id for a in (limit, labels[0], points[0], metric, units[0], heading, *dates)],
    )


def attach_limits(doc, idx, series):
    """Pin a report-only comparator to an accepted measurement group, never as a legal limit."""
    if doc["stage"] != "acceptance" or not series:
        return
    from ecoaudit.review_emissions import CATALOG

    groups = defaultdict(list)
    for r in series:
        if r["series_op"] == "mean" and r["unit"] == "mg/m3":
            groups[r["series_group"]].append(r)
    if not groups:
        return
    cutoff = str(yaml.safe_load(CATALOG.read_text("utf8"))["review_margin"])
    tables = {(g.page, g.name): g for g in grids(idx)}
    for parts in groups.values():
        cells = [idx.get(p["ids"][-1]) for p in parts]
        target = parts[-1]
        grid = tables.get((cells[0].page, cells[0].table))
        if not grid or not all(a in grid.cells for a in cells):
            continue
        context = [idx.get(i) for i in target["ids"][:-1] if idx.get(i) in grid.cells]
        if cap := _table_limit(grid, cells, context):
            target["report_limit"] = dict(cap, cutoff=cutoff)


def limit_finding(check, rows, evidence):
    """Use the highest individual reading, irrespective of a misprinted mean."""
    target = rows[-1]
    source = target["report_limit"]
    values = source["values"]
    if list(map(float, values)) != [r["value"] for r in rows[:-1]]:
        raise ValueError("限值筛查与账本分项不一致")
    peak, limit = max(map(Decimal, values)), Decimal(source["limit"])
    margin = limit - peak
    near = peak >= limit * Decimal(source["cutoff"])
    point, metric = source["point"], source["metric"]
    comp = dict(
        point=point,
        metric=metric,
        unit="mg/m³",
        period_kind="验收表列读数",
        date=source["date"],
        limit=str(limit),
        values=values,
        peak=str(peak),
        margin=str(margin),
        over=margin < 0,
        origin=target["series_origin"],
    )
    ref = dict(
        evidence(target), ids=source["ids"], value=float(limit), field="reported_limit", role="报告表列限值"
    )
    # Put the cap and the highest reading first in the short list of quoted cells.
    readings = [dict(evidence(r), ids=[r["ids"][-1]]) for r in rows[:-1]]
    readings.sort(key=lambda r: r["value"], reverse=True)
    comparison = "高出" if margin < 0 else ("低于" if margin > 0 else "等于")
    gap = f"，相差 {abs(margin)} mg/m³" if margin else ""
    when = f"{source['date']}，" if source["date"] else ""
    text = (
        f"验收报告第{target['page']}页，{when}{point}的{metric}这组最高读数为 {peak} mg/m³，"
        f"{comparison}表列限值 {limit} mg/m³{gap}。"
        "仅按原表初筛，请核对适用标准、统计时段和监测工况，不能据此判断当前排放。"
    )
    return dict(
        id=check["id"] + "_limit",
        kind="reported_limit",
        screen="reported_limit",
        status="needs_evidence",
        priority=0 if near else 2,
        comparison=comp,
        evidence=[readings[0], ref, *readings[1:]],
        text=text,
    )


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
