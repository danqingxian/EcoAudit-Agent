"""Check a report's own exhaust conversion without changing the measured record."""

from decimal import Decimal, ROUND_HALF_UP, localcontext
import re

from ecoaudit.intake_facts import clean


# A valid reproduction must bind the hourly flow to its own hours and input
# mass, then reproduce the printed specific exhaust volume. This also guards
# against a flattened superscript (e.g. 10³ read as the integer 103).
NUM = r"\d{1,10}(?:\.\d{1,8})?"
EQUATION = re.compile(
    rf"(?P<day>\d{{1,2}}[/.-]\d{{1,2}}|\d{{1,2}}月\d{{1,2}}日)"
    rf"[^=]{{0,25}}排气量[^=]{{0,18}}=(?P<flow>{NUM})(?:[×*]10\^?(?P<power>[0-8]))?"
    rf"m3/h[×*](?P<hours>{NUM})h[/÷](?P<mass>{NUM})(?:t|吨)"
    rf"=(?P<specific>{NUM})m3/(?:t|吨)胶(?:>|≥)(?P<base>{NUM})m3/(?:t|吨)胶",
    re.I,
)
MASS = re.compile(rf"({NUM})(kg|吨|t)(?![a-zA-Z/])", re.I)


def _tonnes(m):
    return Decimal(m[1]) / (1000 if m[2].lower() == "kg" else 1)


def _components(note):
    """Only sum explicitly additive segments. Nested totals and 'each' are unsafe."""
    if "胶料" not in note or re.search("其中|分别|每|各为|小计|不含|约|另计|合并", note):
        return
    segments = re.split(r"合计|总计", note)
    if len(segments) != 2:
        return
    parts, total = (list(MASS.finditer(part)) for part in segments)
    if len(total) != 1 or not 2 <= len(parts) <= 12:
        return
    # Do not count ranges or quantities without explicit per-item labels.
    for m in parts:
        if not re.search(r"(?:为|共|量|消耗|用胶|[:=])$", segments[0][: m.start()]):
            return
    return [_tonnes(m) for m in parts], _tonnes(total[0])


def _quantity(value, printed):
    with localcontext() as ctx:
        ctx.prec = 80
        return value.quantize(Decimal(1).scaleb(printed.as_tuple().exponent), rounding=ROUND_HALF_UP)


def _replay(text, raw, reported, limit):
    m = EQUATION.search(text)
    if not m or EQUATION.search(text, m.end()):
        return
    items = _components(text[m.end() :])
    if not items:
        return
    components, total = items
    alternative = sum(components)
    mass, hours, specific, base = (Decimal(m[k]) for k in ("mass", "hours", "specific", "base"))
    flow = Decimal(m["flow"]) * 10 ** int(m["power"] or 0)
    if (
        not 0 < hours <= 24
        or min(mass, base, flow, limit, *components) <= 0
        or mass != total
        or specific <= base
        or alternative == mass
    ):
        return
    if _quantity(flow * hours / mass, specific) != specific:
        return

    def corrected(denominator):
        return raw * max(Decimal(1), flow * hours / (denominator * base))

    original = corrected(mass)
    if _quantity(original, reported) != reported:
        return
    trial = corrected(alternative)
    return dict(
        day=m["day"],
        components_t=list(map(str, components)),
        reported_t=str(total),
        sum_t=str(alternative),
        hourly_m3=str(flow),
        hours=str(hours),
        reported_m3_t=str(specific),
        base_m3_t=str(base),
        raw_mg_m3=str(raw),
        reported_mg_m3=str(reported),
        trial_mg_m3=str(_quantity(trial, reported)),
        limit_mg_m3=str(limit),
        reported_over=original > limit,
        trial_over=trial > limit,
    )


def denominator_conflicts(idx, point, anchors):
    """Read merged outlet groups with matching raw and converted period labels."""
    head, outlet, result = anchors[0], anchors[1], anchors[-1]
    if (
        not head.table
        or "浓度折算后" not in clean(head.text)
        or not all(a.row for a in (head, outlet, result))
        or not head.row < outlet.row < result.row
    ):
        return
    cells = {}
    for a in idx.page_assets(head.page):
        if (
            a.kind == "CELL"
            and a.table == head.table
            and a.row
            and a.col
            and head.row <= a.row <= result.row
        ):
            row = cells.setdefault(a.row, {})
            if a.col in row:
                return
            row[a.col] = a
    headers = cells.get(head.row, {})
    periods = cells.get(head.row + 1, {})
    data = cells.get(result.row, {})
    origins = [a for a in cells.get(outlet.row, {}).values() if clean(a.text) == point]
    if len(origins) != 1 or not any(clean(a.text) == "非甲烷总烃" for a in data.values()):
        return

    def columns(label):
        return [k for k, a in headers.items() if label in clean(a.text) and "mg/m3" in clean(a.text)]

    raw, after, cap = (columns(s) for s in ("排放浓度(", "浓度折算后", "排放浓度限值"))
    if not len(raw) == len(after) == len(cap) == 1 or not raw[0] < after[0] < cap[0]:
        return
    n = after[0] - raw[0]
    if not 1 <= n <= 8 or cap[0] - after[0] != n:
        return
    lines = [
        a
        for row in sorted(cells)
        if outlet.row <= row < result.row
        for a in cells[row].values()
        if "排气量" in a.text and "m3/" in clean(a.text)
    ]
    if len(lines) != n:
        return
    for i, a in enumerate(lines):
        r, c, bound = raw[0] + i, after[0] + i, cap[0]
        if not all(k in data and re.fullmatch(NUM, clean(data[k].text)) for k in (r, c, bound)):
            continue
        label = clean(periods[r].text) if r in periods else ""
        if c not in periods or not label or label != clean(periods[c].text):
            continue
        if label not in (f"第{'一二三四五六七八'[i]}周期", f"第{i + 1}周期"):
            continue
        values = [Decimal(clean(data[k].text)) for k in (r, c, bound)]
        replay = _replay(clean(a.text), *values)
        if replay:
            refs = [a, result, head, origins[0], periods[r], periods[c], data[r], data[c], data[bound]]
            yield dict(replay, point=point, period=label), refs


def describe_basis(page, b):
    old, trial = b["reported_over"], b["trial_over"]
    limit = f"表列限值 {b['limit_mg_m3']} mg/m³"
    if old != trial:
        effect = f"两种取值会改变是否超过{limit}的判断，请优先核实"
    elif old:
        effect = f"两种结果均高于{limit}，请优先核实"
    else:
        effect = f"两种结果均未超过{limit}"
    return (
        f"第{page}页 {b['point']} {b['period']}，{b['day']} 胶料分项 "
        f"{' + '.join(b['components_t'])} 合计 {b['sum_t']} 吨，报告按 {b['reported_t']} 吨计算。"
        f"按报告方法，非甲烷总烃折算浓度复算为 {b['reported_mg_m3']} mg/m³，"
        f"按分项和试算为 {b['trial_mg_m3']} mg/m³。{effect}。"
        "请车间核对当天分产品用胶记录，确认分项或合计哪处有误。仅核表内计算，不判断现场达标。"
    )
