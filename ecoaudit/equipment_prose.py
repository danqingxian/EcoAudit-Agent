"""Read counts embedded in structured project descriptions and control measures.

Only complete clauses in identified table cells are eligible. A short statement
of agreement is never a quantity source on its own.
"""
from __future__ import annotations

import re

from ecoaudit.equipment import _tables, norm
from ecoaudit.parser.assets import AssetIndex


_TOTAL = re.compile(
    r"(?:^|[。,;])(?:本项目|项目)?(?:技改|改造|扩建|迁建|改建|改扩建|实施|建成|投产)后,?"
    r"(?:全厂|厂区)?(?:一共|总共|合计|共计|共)?(?:布置|设有|设置|建有|配置)"
    r"(?P<items>[^。;]+)(?=[。;]|$)"
)
_LINE = re.compile(r"([1-9]\d{0,3})条([\u4e00-\u9fffA-Za-z0-9-]{1,24}生产线)")
_MEASURE = re.compile(
    r"(?P<process>[\u4e00-\u9fffA-Za-z0-9]{0,20}?)(?:设置|配备|配置|安装)"
    r'(?:[“"](?P<quoted>[\u4e00-\u9fffA-Za-z0-9+-]{2,36})[”"]|(?P<plain>[\u4e00-\u9fffA-Za-z0-9+-]{2,36}?))'
    r"(?P<suffix>(?:废气|废水)?(?:处理|净化|治理)?(?:装置|设施|系统))(?P<count>[1-9]\d{0,3})套"
)
_UNSAFE = re.compile(r"增[加减量设]|新增|新建|淘汰|拆除|削减|减少|原有|既有|现有|预留|拟|计划|变更|取消|未|不|每|各|分别|建议|示例|类比|至少|至多|最多|最少|约|以上|以下|左右|改为|设计|环评")
_CAVEAT = re.compile(r"原(?:环评|设计|计划)|环评(?:审批|要求)|未(?:建|设|实施|投产)|暂缓|取消|分期|一期|二期|先行|部分验收|不再|实际仅")
_AGREES = re.compile(r"与(?:环评)?(?:审批|批复)(?:情况|内容|要求)?一致[。]?")
_PLAN = re.compile(r"(?:环评)?(?:审批|批复)(?:建设)?(?:情况|内容|要求)?")
_ACTUAL = re.compile(r"实际建设(?:情况|内容)?")
_AIR_WATER = re.compile(r"(?:废气|废水)(?:处理|治理|防治)?")
_MAIN = re.compile("主体工程|生产工程")


def _lines(text):
    """Only a post-project list. A neighbouring delta column is never totalled."""
    if _CAVEAT.search(text):
        return
    for match in _TOTAL.finditer(text):
        parts = re.split(r"[、,]", match["items"])
        items = [_LINE.fullmatch(p) for p in parts]
        if all(items) and not _UNSAFE.search(match["items"]):
            for item in items:
                yield item[2], int(item[1]), ""


def _measures(text):
    if _CAVEAT.search(text):
        return
    for clause in re.split(r"[。;]", text):
        match = _MEASURE.fullmatch(clause)
        if match and not _UNSAFE.search(clause):
            name = (match["quoted"] or match["plain"]) + match["suffix"]
            yield name, int(match["count"]), match["process"]


def _unique(row, pattern):
    hits = [cell for cell in row.values() if pattern.fullmatch(norm(cell.text))]
    return hits[0] if len(hits) == 1 else None


def _aligned(head, cell):
    return bool(head.bbox and cell.bbox and all(abs(head.bbox[i] - cell.bbox[i]) <= 2 for i in (0, 2)))


def _continuation(rows, headers):
    """A merged category column may shift column numbers on the next page."""
    first = min(rows[0].values(), key=lambda c: c.col)
    if not (re.fullmatch(rf"p{first.page}-1", first.table) and first.bbox and first.bbox[1] < 130):
        return None
    if any(_PLAN.fullmatch(norm(c.text)) or _ACTUAL.fullmatch(norm(c.text)) for c in rows[0].values()):
        return None
    matches = []
    for plan, actual, last in headers:
        if not (last.page + 1 == first.page and last.bbox and last.bbox[3] > 580):
            continue
        if not all(any(_aligned(h, c) for c in rows[0].values()) for h in (plan, actual)):
            continue
        matches.append((plan, actual))
    return matches[0] if len(matches) == 1 else None


def _items(cell, label, headers, parser, basis, column, *, design=None, agreement=None):
    planned = list(parser(norm(design.text))) if design else []
    evidence = [label, *headers, cell, design, agreement]
    for name, value, process in parser(norm(cell.text)):
        hits = [n for title, n, location in planned if title == name and location == process]
        item = dict(name=name, model="", value=value, unit="条" if parser is _lines else "套",
                    design=hits[0] if len(hits) == 1 else None, process=process, scope=None,
                    page=cell.page, table=cell.table, row=cell.row, column=column,
                    quantity_id=cell.asset_id, ids=list(dict.fromkeys(a.asset_id for a in evidence if a)),
                    record_basis=basis)
        if agreement:
            item["agreement_id"] = agreement.asset_id
        yield item


def _acceptance_lines(rows, headers):
    head = rows[0]
    plan, actual = _unique(head, _PLAN), _unique(head, _ACTUAL)
    continuation = not (plan and actual)
    if continuation:
        pair = _continuation(rows, headers)
        if not pair:
            return
        plan, actual = pair
    for row in rows:
        label = _unique(row, _MAIN)
        if not label:
            continue
        if continuation:
            left = [c for c in row.values() if _aligned(plan, c)]
            right = [c for c in row.values() if _aligned(actual, c)]
            if len(left) != 1 or len(right) != 1:
                continue
            source, report = left[0], right[0]
        else:
            source, report = row.get(plan.col), row.get(actual.col)
        if not source or not report or source.page != report.page:
            continue
        if _AGREES.fullmatch(norm(report.text)):
            yield from _items(source, label, [plan, actual], _lines,
                              "验收表同一行明确与审批一致，沿用该行审批列记载的总数，未独立列数。",
                              norm(plan.text), design=source, agreement=report)
        elif not continuation:
            yield from _items(report, label, [plan, actual], _lines,
                              "验收表实际建设情况列记载的总数。", norm(actual.text), design=source)


def prose_inventory(idx: AssetIndex, actual: bool) -> list[dict]:
    """Return inventory-compatible records with the source of each stated count."""
    tables = [[group[k] for k in sorted(group)] for group in _tables(idx).values()]
    headers = []
    for rows in tables:
        plan, built = _unique(rows[0], _PLAN), _unique(rows[0], _ACTUAL)
        if plan and built:
            headers.append((plan, built, next(iter(rows[-1].values()))))
    items = []
    for rows in tables:
        head = rows[0]
        if actual:
            items.extend(_acceptance_lines(rows, headers))
            # Two-level investment tables have identically named child columns.
            parent = _unique(head, re.compile("实际投资"))
            if not parent or len(rows) < 3:
                continue
            child = rows[1].get(parent.col)
            if not child or norm(child.text) not in {"处理措施", "治理措施", "环保措施"}:
                continue
            plan = _unique(head, re.compile("环评设计|环评投资"))
            design_header = rows[1].get(plan.col) if plan else None
            if not design_header or norm(design_header.text) != norm(child.text):
                plan = design_header = None
            for row in rows[2:]:
                label = _unique(row, _AIR_WATER)
                cell = row.get(child.col)
                if label and cell:
                    design = row.get(plan.col) if plan else None
                    items.extend(_items(cell, label, [parent, child, plan, design_header], _measures,
                                        "验收表实际投资栏所列处理装置套数。", norm(parent.text) + "/" + norm(child.text),
                                        design=design))
        else:
            note = _unique(head, re.compile("备注"))
            title = _unique(head, re.compile("项目名称|建设项目名称"))
            content = _unique(head, re.compile("内容|处理措施|治理措施|环保措施"))
            for row in rows[1:]:
                label = _unique(row, _MAIN)
                if title and note and label:
                    cells = [c for c in row.values() if label.col < c.col < note.col]
                    if len(cells) == 1:
                        items.extend(_items(cells[0], label, [title, note], _lines,
                                            "环评项目概况表中的建设后总数。", norm(label.text)))
                label = _unique(row, _AIR_WATER)
                if label and content and content.col in row:
                    items.extend(_items(row[content.col], label, [content], _measures,
                                        "环评处理措施中明确列出的装置套数。", norm(content.text)))
    return items
