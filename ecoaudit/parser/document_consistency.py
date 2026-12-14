"""Bound two within-document questions to visible text, without legal conclusions."""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal
from fractions import Fraction
import re

from .evidence_grid import clean, grids, numeric, scale
from .relation_reader import candidates


_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})[年./-](\d{1,2})(?:[月./-](\d{1,2})日?|月)?(?!\d)")
_STAGES = {
    "环评批复": r"(?:环评|环境影响(?:评价|报告[书表]))(?:文件)?(?:的)?(?:审批|批复)",
    "开工": r"(?:开始|开工)建设|动工|开工(?:日期|时间)?",
    "竣工": r"竣工(?!环|验收)|建设完成|建成(?!后)",
    "试运行": r"试运行|试生产|开始调试",
    "验收监测": r"验收(?:现场)?(?:监测|检测)(?!报告|方案)",
    "验收": r"通过(?:竣工)?(?:环境保护|环保)?验收|验收(?:日期|时间|会议)",
}
_EVENT = re.compile("|".join(f"(?P<e{i}>{pat})" for i, pat in enumerate(_STAGES.values())))
_OUTSIDE = re.compile(
    r"前期|原有|另建|邻近|拟建|意向|拟定|已撤销|前一|其它|未获得|未通过|之前|试点|延期|目标|原计划|既有|原项目|原工程|已建工程|现有工程|其他|另外|另一个|邻厂|[一二三四五六七八九十\d]期|分期|分批|阶段性|重新|补办|补充|预计|计划|拟于|尚未|未开工|未取得|预定|预期|暂定|此前|改扩建前"
)
_OWN = re.compile(r"本(?:次)?(?:项目|工程)|本次建设|^项目(?:开工|竣工|试运行|环评|验收)")
_UNITS = {"kg/h": "速率", "mg/m3": "浓度", "mg/L": "浓度"}
_NUM = r"\d+(?:\.\d+)?(?:(?:[eE]|[×xX*]10\^?)[+-]\d{1,2})?"
_POINT = re.compile(r"(?i)(?:DA|TA)\d+|\d+[#号](?:排气筒|排口)")
_SIDE = re.compile("进口|出口|进气|出气|入口|进水|出水")
_MEAN = r"(?:平均值?|均值|均数)"
_BANNED = re.compile(
    r"最大|最高|最低|最小|估计|预计|折算|允许|限值|加权|设计|总量|全厂|去除|入口处限|预测|标准值|本底|范围|年均|参照"
)


def _evidence(idx, assets, field, value, unit, role, scope):
    return dict(
        code=idx.project_code,
        ids=list(dict.fromkeys(a.asset_id for a in assets)),
        page=assets[0].page,
        field=field,
        value=value,
        unit=unit,
        role=role,
        scope=scope,
        facility="",
        outlet="",
    )


def _date_span(raw):
    # Do not impute a missing day. Only disjoint intervals establish inversion.
    m = _DATE.fullmatch(raw)
    if not m:
        return
    year, month = int(m[1]), int(m[2])
    try:
        lo = date(year, month, int(m[3] or 1))
        hi = lo if m[3] else date(year, month, calendar.monthrange(year, month)[1])
        return lo, hi
    except ValueError:
        return


def _events(idx, doc):
    for a in idx.assets:
        if a.kind not in ("TXT", "TBL", "ROW") or "OCR" in a.asset_id:
            continue
        s = clean(a.text)
        if not _DATE.search(s) or _OUTSIDE.search(s) or len(s) > 280:
            continue
        project = clean(doc.get("project") or "")
        own = False
        for clause in re.split(r"([,;。])", s):
            if clause in ("。", ";"):
                own = False
                continue
            if _OWN.search(clause) or (len(project) >= 6 and project in clause):
                own = True
            elif re.search("工程|项目|公司|工厂|车间|阶段|园区", clause):
                own = False
            if not own:
                continue
            events = list(_EVENT.finditer(clause))
            dates = list(_DATE.finditer(clause))
            if len({e.lastgroup for e in events}) != 1 or len(dates) != 1:
                continue
            e, t = events[0], dates[0]
            if max(e.start() - t.end(), t.start() - e.end()) > 22:
                continue
            interval = _date_span(t[0])
            if not interval:
                continue
            role = list(_STAGES)[int(e.lastgroup[1:])]
            yield "本项目", role, interval, t[0], [a]


_PHASE = re.compile(r"第?[一二三四五六七八九十\d]+(?:期|阶段)")


def _form_events(idx, doc):
    # Bind each date to its immediately adjacent label within one form.
    # A single explicit project name establishes the table's scope.
    for grid in grids(idx):
        pairs = []
        for cells in grid.axes(False).values():
            line = list(cells.values())
            pairs.extend(zip(line, line[1:]))
        names = [
            (a, b)
            for a, b in pairs
            if clean(a.text).rstrip(":") in ("项目名称", "建设项目名称", "工程名称")
        ]
        if len(names) != 1:
            continue
        label, name = names[0]
        scope = clean(name.text)
        project = clean(doc.get("project") or "")
        if len(scope) < 5 or _OUTSIDE.search(_PHASE.sub("", scope)):
            continue
        for_project = clean(doc.get("company") or "")
        if project:
            base = project.removeprefix(for_project)
            target = scope.removeprefix(for_project)
            if base != target and not re.fullmatch(
                re.escape(base) + r"\(?" + _PHASE.pattern + r"\)?", target
            ):
                continue
        phases = set(_PHASE.findall(scope))
        if len(phases) > 1:
            continue
        for key, value in pairs:
            s = clean(key.text)
            if _OUTSIDE.search(_PHASE.sub("", s)) or not set(_PHASE.findall(s)) <= phases:
                continue
            if not re.search("时间|日期|时期|年月", s):
                continue
            if len(s) > 26 or re.search("预计|计划|单位|部门|文号", s):
                continue
            raw = clean(value.text)
            interval = _date_span(raw)
            matches = list(_EVENT.finditer(s))
            if not interval or len(matches) != 1:
                continue
            role = list(_STAGES)[int(matches[0].lastgroup[1:])]
            yield (grid.page, grid.name), role, interval, raw, [key, value, label, name]


def _timeline(doc, idx):
    grouped = defaultdict(lambda: defaultdict(dict))
    for scope, role, interval, raw, anchors in [*_form_events(idx, doc), *_events(idx, doc)]:
        grouped[scope][role].setdefault(interval, (raw, anchors))
    seen = set()
    for dated in grouped.values():
        single = [k for k in _STAGES if len(dated[k]) == 1]
        for earlier, later in zip(single, single[1:]):
            ((a_span, (a_raw, a)),) = dated[earlier].items()
            ((b_span, (b_raw, b)),) = dated[later].items()
            key = earlier, later, a_span, b_span
            if key in seen or a_span[0] <= b_span[1] or abs(a[0].page - b[0].page) > 1:
                continue
            seen.add(key)

            def point(anchors, stage, raw):
                return _evidence(
                    idx,
                    anchors,
                    "event_date",
                    int(re.sub(r"\D", "", raw)),
                    "年月日" if _DATE.fullmatch(raw)[3] else "年月",
                    stage,
                    "本项目建设历程",
                )

            yield dict(
                kind="timeline_order",
                status="conflict",
                text=f"报告第{a[0].page}页记载{earlier}为{a_raw}，第{b[0].page}页记载{later}为{b_raw}。"
                f"{later}早于{earlier}，请对照批复原件和施工、调试及验收记录，核清日期和工程范围，暂不据此认定违法。",
                evidence=[point(a, earlier, a_raw), point(b, later, b_raw)],
                replay=dict(stages=[earlier, later], dates=[a_raw, b_raw]),
            )


def _paragraph(items, bottom, title):
    """Do not follow a reference across a new table, page or paragraph."""
    lines = sorted(
        (
            a
            for a in items
            if a.kind in ("TXT", "TBL")
            and "OCR" not in a.asset_id
            and len(a.bbox) == 4
            and a.bbox[1] >= bottom - 1
        ),
        key=lambda a: a.bbox[1],
    )
    end = bottom
    refs = []
    text = ""
    for a in lines:
        s = clean(a.text)
        if a.bbox[1] - end > 35 or len(text) > 380 or re.match(r"(?:续?表|图)\d", s):
            break
        refs.append(a)
        text += s
        end = a.bbox[3]
        if "。" in s:
            break
    if not refs:
        return
    head = re.match(r"(?:由|根据|从|据)?(?:上述?表|上表|表中|表(?P<n>\d+(?:[.\-]\d+)*))", text)
    if not head:
        return
    if head["n"] and not re.search(r"表" + re.escape(head["n"]) + r"(?![.\-\d])", clean(title)):
        return
    return refs, text.split("。")[0]


def _subject(ctx):
    parts = []
    for a in ctx:
        s = clean(a.text)
        if scale(s) or re.search(
            r"第?.{1,2}(?:次|时段|小时)|平均|均值|日期|日$|^\d|[浓速]度|速率|监测|检测|排气筒|限值|折算",
            s,
        ):
            continue
        if _SIDE.search(s) or _POINT.search(s):
            continue
        if re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9]{2,18}", s):
            parts.append(s)
    return parts[0] if len(parts) == 1 else None


def _claim(s, subject, unit):
    # A qualified measurement may inherit "average" only within the same
    # explicitly named pollutant's concentration/rate pair.
    metric = _UNITS[unit]
    prefix = r"(?:^|[,;:、]|排放的|排放口|排气筒|出口|进口|为|中)"
    inherited = rf"(?:{_MEAN}(?:排放)?浓度(?:为)?{_NUM}mg/m3,)?" if metric == "速率" else ""
    pattern = (
        prefix
        + re.escape(subject)
        + inherited
        + rf"(?:{_MEAN})?(?:排放|实测)?{metric}(?:{_MEAN})?(?:为|是|:)?(?P<n>{_NUM})"
        + re.escape(unit)
        + r"(?![A-Za-z\d/])"
    )
    matches = list(re.finditer(pattern, s))
    if len(matches) == 1 and re.search(_MEAN, matches[0][0]):
        return matches[0]["n"], matches[0].end()


def _disjoint(values):
    def uncertainty(x):
        return Decimal(5).scaleb(x.as_tuple().exponent - 1)

    entries = values[:-1]
    stated = values[-1]
    return stated - uncertainty(stated) > max(
        x + uncertainty(x) for x in entries
    ) or stated + uncertainty(stated) < min(x - uncertainty(x) for x in entries)


def _complete(cells, group, subject, unit):
    # An unparsed or censored group cannot silently disappear from a range.
    # Locate potential aggregate cells on the same summary axis even when
    # one of the individual readings was not numeric enough for a candidate.
    axes = {r["axis"] for r, _, _ in group}
    if len(axes) != 1:
        return False
    vertical = axes == {"column"}
    cross = 0 if vertical else 1
    known = {a.asset_id for _, a, _ in group}
    positions = {a.row if vertical else a.col for _, a, _ in group}
    for cell in cells:
        if cell.asset_id in known or (cell.row if vertical else cell.col) not in positions:
            continue
        center = (cell.bbox[cross] + cell.bbox[cross + 2]) / 2
        labels = [a.text for a in cells if a.bbox[cross] <= center < a.bbox[cross + 2]]
        if any(clean(s) == subject for s in labels) and any(scale(s) == unit for s in labels):
            return False
    return True


def _narrative(doc, idx):
    groups = defaultdict(list)
    decisions = doc.get("relations", {}).get("decisions")
    for item in candidates(idx):
        if item["op"] != "mean" or item["unit"] not in _UNITS or item["axis"] == "link":
            continue
        dest = idx.get(item["ids"][-1])
        ctx = [idx.get(aid) for aid in item["context"]]
        key = dest.page, dest.table, item["unit"]
        groups[key].append((item, dest, ctx))
    for (pn, table, unit), entries in groups.items():
        page = idx.page_assets(pn)
        cells = [
            a for a in page if a.table == table and a.kind in ("GRID", "CELL") and len(a.bbox) == 4
        ]
        if not cells:
            continue
        title = cells[0].table_title or ""
        adjacent = _paragraph(page, max(c.bbox[3] for c in cells), title)
        if not adjacent:
            continue
        refs, text = adjacent
        subject_groups = defaultdict(list)
        for r, dest, ctx in entries:
            subject = _subject(ctx)
            if subject:
                subject_groups[subject].append((r, dest, ctx))
        for subject, group in subject_groups.items():
            if len(group) > 12 or not _complete(cells, group, subject, unit):
                continue
            if any(
                r["key"] not in decisions if decisions is not None else r["mode"] != "direct"
                for r, _, _ in group
            ):
                continue
            basis = clean(title + "".join(a.text for _, _, ctx in group for a in ctx))
            if _BANNED.search(basis) or _BANNED.search(text.split(subject)[0].split(";")[-1]):
                continue
            if (
                len(set(_POINT.findall(basis + text))) > 1
                or len(set(_SIDE.findall(basis + text))) > 1
            ):
                continue
            hit = _claim(text, subject, unit)
            if not hit:
                continue
            n, through = hit
            anchors = []
            for asset in refs:
                anchors.append(asset)
                through -= len(clean(asset.text))
                if through <= 0:
                    break
            raw = [a.text for _, a, _ in group] + [n]
            vals = [numeric(t) for t in raw]
            if None in vals or not _disjoint(vals):
                continue
            scope = f"第{pn}页 {title} {subject}排放{_UNITS[unit]}"
            evidence = [
                _evidence(idx, [a, *ctx], "reported_mean", float(v), unit, "表中均值", scope)
                for (_, a, ctx), v in zip(group, vals)
            ]
            evidence.append(
                _evidence(
                    idx, anchors, "narrative_mean", float(vals[-1]), unit, "表后正文汇总", scope
                )
            )
            marks = "、".join(raw[:-1])
            yield dict(
                kind="narrative_range",
                status="conflict",
                text=(
                    f"第{pn}页{subject}排放{_UNITS[unit]}的表内均值为 {marks} {unit}，紧接表格的正文写 {n} {unit}，"
                    "超出所列均值范围。请调取监测底表，核对小数点、指数和统计时段，不能由此认定排放超标。"
                ),
                evidence=evidence,
                replay=dict(raw=raw, unit=unit, scope=scope),
            )


def findings(doc, idx):
    if (
        doc.get("code", idx.project_code) != idx.project_code
        or doc.get("sha256", idx.source_sha256) != idx.source_sha256
    ):
        raise ValueError("文内审核原件身份不一致")
    return [*_timeline(doc, idx), *_narrative(doc, idx)]


def arithmetic(row):
    """Recalculate the claim from immutable replay literals and independently bound operands."""
    try:
        ev, rep = row["evidence"], row["replay"]
        if (
            row["status"] != "conflict"
            or not 2 <= len(ev) <= 13
            or len({e["code"] for e in ev}) != 1
            or not all(e["ids"] and e["page"] > 0 for e in ev)
        ):
            return False
        if row["kind"] == "timeline_order":
            a, b = rep["stages"]
            first, last = rep["dates"]
            return (
                len(ev) == 2
                and list(_STAGES).index(a) < list(_STAGES).index(b)
                and all(
                    e["role"] == stage
                    and e["field"] == "event_date"
                    and e["value"] == int(re.sub(r"\D", "", s))
                    and e["unit"] == ("年月日" if _DATE.fullmatch(s)[3] else "年月")
                    for e, stage, s in zip(ev, (a, b), (first, last))
                )
                and _date_span(first)[0] > _date_span(last)[1]
            )
        if row["kind"] != "narrative_range" or rep["unit"] not in _UNITS:
            return False
        numbers = [numeric(t) for t in rep["raw"]]
        if (
            len(numbers) != len(ev)
            or len({e["ids"][0] for e in ev}) != len(ev)
            or not all(
                x is not None
                and x >= 0
                and e["scope"] == rep["scope"]
                and e["unit"] == rep["unit"]
                and e["field"] == ("narrative_mean" if i == len(ev) - 1 else "reported_mean")
                and Fraction(x) == Fraction(str(e["value"]))
                for i, (x, e) in enumerate(zip(numbers, ev))
            )
        ):
            return False
        half = [Fraction(10) ** n.as_tuple().exponent / 2 for n in numbers]
        delta = [Fraction(numbers[-1]) - Fraction(n) for n in numbers[:-1]]
        return any(all(d * sign > h + half[-1] for d, h in zip(delta, half)) for sign in (1, -1))
    except (KeyError, TypeError, ValueError, ArithmeticError, IndexError, AttributeError):
        return False
