"""Read a named process balance and waste-register entries independently.

Only a printed equation with independently labelled operands is eligible.
A register's waste code is not an equipment ID, even when the numbers match.
"""

import re
from collections import defaultdict
from decimal import Decimal
from itertools import groupby

from ecoaudit.intake_facts import clean, fact, mass
from ecoaudit.intake_prose import _CALENDAR, _PER_YEAR

_NUMBER = r"\d{1,10}(?:\.\d{1,10})?"
_UNIT = r"kg|千克|t|吨"
_YEAR = r"/(?:a|年)"
_PROCESS = re.compile(
    r"(?:本项目|本工程|(?<=[。；;])|^)((?:(?!本项目|本工程|废活性炭)[\u4e00-\u9fff]){2,12}?)(?:工段|工序|生产线)?"
    r"(?:产生的)?(?:有机)?废气(?:拟|将|经|采用|通过|由)[^。；;]{0,30}活性炭"
)
_TREATMENT = re.compile(
    r"(?:本?项目|本工程)废气(?:中的?)?([A-Za-z\u4e00-\u9fff]{2,12}?处理)(?:拟)?采用活性炭"
)
_FILL = re.compile(
    r"(?:(?:(?:单次|一次|每次)(?:活性炭)?|活性炭(?:单次|一次|每次))(?:装填|填充)量"
    r"|(?:吸附箱|吸附装置)(?:放置|内装填|填装)活性炭)"
    rf"(?:约为|为|约|:)?({_NUMBER})({_UNIT})(?![/a-z])",
    re.IGNORECASE,
)
_CYCLES = re.compile(r"(?:每年|一年|(?<![一二三四五六七八九十半\d])年)更换(?:活性炭)?(\d{1,5})次")
_ADSORBED = re.compile(
    r"(?:(?:活性炭(?:对[^。；;,]{1,18}的)?|有机废气|有机物|VOCs)(?:年)?吸附量"
    r"|活性炭(?:吸附装置|吸附箱)?每年吸附(?:有机)?废气)"
    rf"(?:约为|为|约|:)?({_NUMBER})({_UNIT}){_YEAR}\b",
    re.IGNORECASE,
)
_FORMULA = re.compile(
    rf"废活性炭(?:的)?(?:年)?产生量(?:约为|为|约|:|=)?(?:(?P<repeat>{_NUMBER})\()?"
    rf"(?P<fill>{_NUMBER})[×*x](?P<cycles>{_NUMBER})\+(?P<adsorbed>{_NUMBER})="
    rf"(?P<total>{_NUMBER})(?(repeat)\))(?P<unit>{_UNIT}){_YEAR}\b",
    re.IGNORECASE,
)


# This notation labels the absorbed mass inside a printed expression, while
# the load and adopted frequency appear separately in the preceding prose.
# Keep it disjoint from _FORMULA and intake_plans.labelled_equations.
_INLINE = re.compile(
    rf"废活性炭的?(?:年)?产生量(?:约为|为|约|:|=)?(?P<m>{_NUMBER})(?P<mu>{_UNIT})?"
    rf"[×*x](?P<n>\d{{1,5}})(?:次(?:{_YEAR})?)?\+(?P<r>{_NUMBER})"
    rf"(?:(?P<ru>{_UNIT})(?:{_YEAR})?)?"
    r"\((?:被(?:活性炭)?吸附的(?:有机废气|废气|有机物|污染物|VOCs)量|"
    r"(?:有机废气|有机物|VOCs|活性炭)(?:年)?吸附量)\)"
    rf"=(?P<z>{_NUMBER})(?P<zu>{_UNIT}){_YEAR}(?=[。，,；;、)]|$)",
    re.I,
)
_LOAD = re.compile(
    rf"(?:活性炭(?:吸附(?:设施|装置|系统))?的?(?:一次|单次|总)?(?:装填|填装|填充)量|"
    rf"(?:一次|单次)(?:装填|填装|填充)活性炭)(?:约为|为|约|:|=)?({_NUMBER})({_UNIT})(?![/a-z])",
    re.I,
)
_FREQUENCY = re.compile(
    r"(?:每年|一年|全年|(?<![半一二三四五六七八九十\d])年)"
    r"(?:对活性炭(?:吸附)?(?:治理)?(?:设施|装置|系统)|活性炭)?"
    r"更换(?:活性炭)?(\d{1,5})次"
)
_OTHER_SCOPE = re.compile(
    r"原有|现有|改造前|扩建前|全厂|分期|示例|举例|假设|分批|部分更换|单箱|每箱|每级|"
    r"不低于|不超过|至多|至少|上限|下限|另一(?:台|套|种|个)|(?:TA|DA|AC|FA)\d+",
    re.I,
)


def _inline_balances(text, sources):
    """Verify the printed arithmetic only. Never infer a measured amount or an outlet."""
    previous = 0
    for eq in _INLINE.finditer(text):
        start = max(previous, eq.start() - 520)
        earlier = text.rfind("废活性炭", start, eq.start())
        if earlier >= 0:
            start = earlier + len("废活性炭")
        previous = eq.end()
        section = re.sub(r"建设单位:[^，,。；;:]{1,45}?公司", "", text[start : eq.start()])
        if _OTHER_SCOPE.search(section):
            continue
        loads = list(_LOAD.finditer(text, start, eq.start()))
        cycles = list(_FREQUENCY.finditer(text, start, eq.start()))
        if len(loads) != 1 or len(cycles) != 1:
            continue
        m, n = loads[0], cycles[0]
        # Do not silently choose a unit for a bare addend in a mixed-unit expression.
        unit = eq["zu"].lower()
        printed_unit = (eq["mu"] or unit).lower()
        if not eq["ru"] and mass("1", printed_unit) != mass("1", unit):
            continue
        fill, count = mass(m[1], m[2].lower()), Decimal(n[1])
        if (fill, count) != (mass(eq["m"], printed_unit), Decimal(eq["n"])) or min(fill, count) <= 0:
            continue
        evidence = sources(eq)
        if any("_OCR_" in a.asset_id for a in evidence + sources(m) + sources(n)):
            continue
        key = evidence[0].asset_id + "@inline:" + str(eq.start())
        for field, value, anchors, meaning in (
            ("fill_kg", fill, sources(m), "单次装填量"),
            ("times_per_year", count, sources(n), "年更换次数"),
            ("removal_kg_y", mass(eq["r"], (eq["ru"] or unit).lower()), evidence, "算式吸附量"),
            ("waste_kg_y", mass(eq["z"], unit), evidence, "年产生量"),
        ):
            yield fact(field, value, anchors, "环评设计", "活性炭处理工序 · " + meaning, balance=key)


# An annual total may explicitly list both components instead of a multiplication.
# No implicit year is borrowed from another paragraph or a nearby timetable.
_BREAKDOWN = re.compile(
    rf"废活性炭(?:的)?(?:年)?产生量(?:约为|为|约|:)?(?P<t>{_NUMBER})(?P<tu>{_UNIT}){_YEAR}"
    rf"\((?:其中|包括)?(?:年)?(?:活性炭更换量|新炭用量|新鲜活性炭用量)(?:为|约|:)?"
    rf"(?P<f>{_NUMBER})(?P<fu>{_UNIT})(?:{_YEAR})?(?:及|和|加上|\+|、)"
    rf"(?:吸附的(?:有机物|有机废气|VOCs?)|(?:有机物|VOCs?)吸附量)(?:为|约|:)?"
    rf"(?P<r>{_NUMBER})(?P<ru>{_UNIT}){_YEAR}\)",
    re.I,
)


def _passages(lines):
    chunks = []
    start = 0
    for asset in lines:
        part = clean(asset.text)
        if chunks and chunks[-1][3][-1:].isdigit() and part[:1].isdigit():
            part = " " + part
        chunks.append((start, start + len(part), asset, part))
        start += len(part)
    text = "".join(x[3] for x in chunks)

    def sources(match):
        return [a for i, j, a, _ in chunks if i < match.end() and j > match.start()]

    if chunks and chunks[0][2].kind == "TXT":
        yield from _inline_balances(text, sources)
        for eq in _BREAKDOWN.finditer(text):
            anchors = sources(eq)
            if len(anchors) > 3:
                continue
            group = anchors[0].asset_id + "@sum:" + str(eq.start())
            for key, field, label in (
                ("f", "annual_kg", "年更换量"),
                ("r", "removal_kg_y", "年吸附量"),
                ("t", "waste_kg_y", "废活性炭年产生量"),
            ):
                yield fact(
                    field,
                    mass(eq[key], eq[key + "u"].lower()),
                    anchors,
                    "环评设计",
                    "活性炭处理工序 · " + label,
                    balance=group,
                )
    previous = 0
    for equation in _FORMULA.finditer(text):
        # Do not borrow a process/operand from an earlier equation. Restrict
        # the window to an adjacent, uninterrupted passage on this page.
        left, right = max(previous, equation.start() - 900), equation.start()
        previous = equation.end()
        headers = list(_PROCESS.finditer(text, left, right)) + list(_TREATMENT.finditer(text, left, right))
        if not headers:
            continue
        header = max(headers, key=lambda h: h.start())
        process = header[1]
        if process in {"有机", "工业", "生产", "项目", "本项目", "全厂"} or re.search(
            "和|及|与|分别", process
        ):
            continue
        left = header.end()
        if re.search(
            r"(?:TA|DA|AC|FA)\d+|分期|原有|全厂|现有|举例|假设|部分更换|分批|(?:工序|工段)废气",
            text[left:right],
        ):
            continue
        readings = [list(p.finditer(text, left, right)) for p in (_FILL, _CYCLES, _ADSORBED)]
        readings[1].extend(_CALENDAR.finditer(text, left, right))
        if not all(len(group) == 1 for group in readings):
            continue
        m, n, r = [group[0] for group in readings]
        unit = equation["unit"].lower()
        if equation["repeat"] and Decimal(equation["repeat"]) != Decimal(equation["total"]):
            continue
        fill, removed = mass(m[1], m[2].lower()), mass(r[1], r[2].lower())
        if n.re is _CALENDAR:
            period = n["period"]
            times = 12 // int(period[0]) if period[0].isdigit() else _PER_YEAR[period]
        else:
            times = Decimal(n[1])
        printed = (
            mass(equation["fill"], unit),
            Decimal(equation["cycles"]),
            mass(equation["adsorbed"], unit),
        )
        if (fill, times, removed) != printed or min(fill, times) <= 0:
            continue
        label = process + "工序"
        key = sources(equation)[-1].asset_id + "@" + str(equation.start())
        for field, value, match, scope in (
            ("fill_kg", fill, m, "单次装填量"),
            (
                "times_per_year",
                times,
                n,
                "全年折算次数" if n.re is _CALENDAR else "采用的年更换次数",
            ),
            ("removal_kg_y", removed, r, "年吸附量"),
            ("waste_kg_y", mass(equation["total"], unit), equation, "年废活性炭产生量"),
        ):
            anchors = sources(header) + sources(match)
            if match is n and n.re is _CALENDAR:
                anchors += sources(equation)
            yield fact(
                field,
                value,
                anchors,
                "环评设计",
                label + " · " + scope,
                balance=key,
                derived=match is n and n.re is _CALENDAR,
            )


def _register(caption, cells):
    title = clean(caption.text)
    if re.search("暂存|贮存|转移|原有|现有|全厂|分期|技改前|扩建前", title):
        return
    kind = (
        "危废表"
        if re.search("危险废物|危废", title)
        else "固废表" if re.search("固体废物|固废", title) else ""
    )
    if not kind:
        return
    rows = defaultdict(dict)
    for a in cells:
        if a.col in rows[a.row]:
            return
        rows[a.row][a.col] = a
    if not rows:
        return
    header = rows[min(rows)]
    cols = []
    for pattern in (
        "(?:固体|危险)?废物名称|固废名称|危废名称",
        "(?:危险)?废物代码|危废代码",
        rf"(?:年)?产生量(?:\((?:{_UNIT}){_YEAR}\))?",
    ):
        found = [k for k, a in header.items() if re.fullmatch(pattern, clean(a.text), re.IGNORECASE)]
        if len(found) != 1:
            return
        cols.append(found[0])
    for row in rows.values():
        if not all(k in row for k in cols):
            continue
        name, code, amount = [row[k] for k in cols]
        if not re.fullmatch(r"(?:S\d+[-、]?)?废活性炭", clean(name.text), re.IGNORECASE):
            continue
        key = clean(code.text)
        if not re.fullmatch(r"\d{3}-\d{3}-\d{2}", key):
            continue
        quantity = re.fullmatch(rf"({_NUMBER})(?:(?:{_UNIT}){_YEAR})?", clean(amount.text), re.IGNORECASE)
        units = re.findall(
            rf"({_UNIT}){_YEAR}",
            title + clean(header[amount.col].text) + clean(amount.text),
            re.IGNORECASE,
        )
        factors = {mass("1", u.lower()) for u in units}
        if not quantity or len(factors) != 1:
            continue
        anchors = [caption, *[header[k] for k in cols], name, code, amount]
        yield fact(
            "waste_kg_y",
            Decimal(quantity[1]) * factors.pop(),
            anchors,
            "环评设计",
            kind + " · " + key + " 年产生量",
            register=kind,
            waste_code=key,
            table=caption.table,
        )


def carbon_balances(idx, facts):
    """Enrich matching unassigned operands in a copy, leaving the source intact."""
    out = list(facts)
    for (page, kind), lines in groupby(idx.assets, key=lambda a: (a.page, a.kind)):
        if kind not in {"TXT", "OCR"}:
            continue
        for obs in _passages(lines):
            for i, r in enumerate(out):
                if (
                    not r.get("balance")
                    and not r.get("facility")
                    and not r.get("outlet")
                    and r.get("scope") in ("未注明", "单次", "一次装填")
                    and r["ids"][-1] == obs["ids"][-1]
                    and all(r[k] == obs[k] for k in ("field", "value", "unit", "role"))
                ):
                    out[i] = {**r, **obs, "ids": list(dict.fromkeys(obs["ids"][:-1] + r["ids"]))}
                    break
            else:
                out.append(obs)
    tables = defaultdict(list)
    for a in idx.assets:
        if a.table and a.kind == "CELL" and a.row is not None and a.col is not None:
            tables[a.page, a.table].append(a)
    for a in idx.assets:
        if a.kind == "TBL" and a.table and a.asset_id.endswith("_CAP"):
            out.extend(_register(a, tables.get((a.page, a.table), [])))
    return out
