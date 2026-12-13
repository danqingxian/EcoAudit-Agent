"""Recover document-local process, treatment facility and outlet relationships.

An observed edge is an explicit document statement, not proof of field measurement.
A facility identifier is never inferred from the numeric suffix of its outlet.
"""
from __future__ import annotations

from collections import defaultdict
import re
import unicodedata

from ecoaudit.parser.assets import Asset, AssetIndex


_CODE = re.compile(r"(?<![A-Z0-9])([DT]A)[-_ ]?(\d{2,5})(?![A-Z0-9]|\.\d)")
_PROCESS = re.compile(
    r"天然气燃烧|涂装|注塑|吹塑|挤塑|挤出|滴漆|浸漆|调漆|喷漆|彩绘|晾干|烘干|喷塑|喷粉|"
    r"焊接|打磨|抛光|点胶|印刷|丝印|喷涂|烘烤|固化|喷砂|压铸|熔炼|电镀|酸洗|造粒|复合|涂布|混料"
)
_EXCLUDE = re.compile(r"未接入|不经|不再|不通过|不涉及|未设置|取消|拆除|拟拆|改为|改至|停用|变更为|原有项目|技改前")
_FLOW = re.compile(r"风量(?:为|约为|需|[:=])?(\d{2,8}(?:\.\d+)?)\s*M3/H")
_AIR_HEADER = re.compile(r"(?:设计|处理|收集)?风量[/(:]?M3/H\)?")
_SEP = re.compile(r"[。;！!？?]|,(?=[\u4e00-\u9fff]{1,6}(?:废气|粉尘)G\d)")
_LIST = re.compile(r"[,、/及和与]")


def _text(s: str) -> str:
    value = unicodedata.normalize("NFKC", s).upper()
    # Never turn a line's trailing number and a following quantity into one code.
    return re.sub(r"(?<!\d)\s+|\s+(?![\d\s]|[DT]A)", "", value)


def _codes(s: str, prefix: str) -> list[str]:
    return list(dict.fromkeys(p + n for p, n in _CODE.findall(s) if p == prefix and int(n)))


def _processes(s: str) -> list[str]:
    return list(dict.fromkeys(_PROCESS.findall(s)))


def _split_outlet(row: list[Asset], lines: list[Asset]):
    """Find a wrapped DA / 003 just outside the right border of a table row."""
    anchors = [a for a in row if a.bbox and _codes(_text(a.text), "TA")]
    if len(anchors) != 1:
        return None
    _, top, _, bottom = anchors[0].bbox
    right = max(a.bbox[2] for a in row if a.bbox)
    strip = [a for a in lines if a.bbox and top <= (a.bbox[1]+a.bbox[3])/2 < bottom
             and 0 < a.bbox[2] - right < 65]
    if len(strip) != 2:
        return None
    head, tail = sorted(strip, key=lambda a: a.bbox[1])
    number = re.search(r"(?:^|\s)(\d{2,5})$", tail.text.strip())
    if (not number or not int(number[1]) or abs(head.bbox[2]-tail.bbox[2]) > 4
            or not re.search(r"(?:^|\s)DA$", head.text.strip(), re.I)):
        return None
    return "DA" + number[1], [head, tail]


def _edge(process, facility, outlet, sources, *, status="observed", flow=None):
    data = dict(process=process, facility=facility, outlet=outlet,
                ids=list(dict.fromkeys(a.asset_id for a in sources)), status=status)
    if flow:
        data["airflow_m3_h"] = flow
    return data


def _table_edges(rows, lines):
    carried, headers = {}, {}
    for row_no in sorted(rows):
        row = rows[row_no]
        for a in row:
            if _AIR_HEADER.fullmatch(_text(a.text)):
                headers[a.col] = a
        # Vertical spanning cells apply only while enclosing this row's box.
        y = min((a.bbox[1] for a in row if a.bbox), default=None)
        carried = {c: a for c, a in carried.items() if y is not None and a.bbox[1] < y < a.bbox[3]-1
                   and not any(x.col == c for x in row)}
        carried.update({a.col: a for a in row if a.bbox})
        cells = [*row, *(a for a in carried.values() if a not in row)]
        values = [_text(a.text) for a in cells]
        if any(_EXCLUDE.search(s) for s in values):
            continue
        references = [a for a, s in zip(cells, values) if _codes(s, "DA") or _codes(s, "TA")]
        if not references:
            continue
        outlets = _codes(" ".join(values), "DA")
        facilities = _codes(" ".join(values), "TA")
        if len(facilities) > 1:
            continue
        if not outlets:
            split = _split_outlet(row, lines)
            if not split:
                continue
            outlet, witnesses = split
            outlets = [outlet]
            references.extend(witnesses)
        # Keep the process name from a compact row label, not equipment or
        # incidental words in a long control-measures / remarks cell.
        labels = [a for a, s in zip(cells, values) if len(s) <= 36 and _PROCESS.search(s)
                  and not re.search(r"标准|限值|效率|G[BJ]\d|收集后|建设情况|噪声", s)]
        if not labels:
            continue
        processes = _processes(" ".join(_text(a.text) for a in labels))
        if len(processes) > 1 and len(outlets) > 1:
            continue
        flows = set()
        for a, s in zip(cells, values):
            h = headers.get(a.col)
            if h and re.fullmatch(r"\d{2,8}(?:\.\d+)?(?:M3/H)?", s):
                flows.add(float(s.removesuffix("M3/H")))
                references.extend([h, a])
        flow = next(iter(flows)) if len(flows) == len(outlets) == 1 else None
        for p in processes:
            for outlet in outlets:
                yield _edge(p, facilities[0] if facilities else "", outlet, labels + references, flow=flow)


def _statements(lines):
    """Yield bounded spans split at punctuation, without crossing physical pages."""
    parts, sources = [], []
    for a in lines:
        if (sources and a.bbox and sources[-1].bbox and a.bbox[1] - sources[-1].bbox[3] > 32):
            yield "".join(parts), sources
            parts, sources = [], []
        for n, part in enumerate(_SEP.split(_text(a.text))):
            if n:
                if parts:
                    yield "".join(parts), sources
                parts, sources = [], []
            if part:
                parts.append(part)
                sources.append(a)
                if len(parts) > 3:
                    parts, sources = parts[-3:], sources[-3:]
    if parts:
        yield "".join(parts), sources


def _statement_edges(text, sources):
    if _EXCLUDE.search(text) or not re.search(r"废气|排气筒|排放口|排口|有组织|接入|汇入|排放|治理设施", text):
        return
    processes, outlets, facilities = _processes(text), _codes(text, "DA"), _codes(text, "TA")
    if not processes or not outlets or len(facilities) > 1:
        return
    if len(outlets) > 1 and (len(processes) > 1 or not _LIST.search(text)):
        return
    if len(processes) > 1 and not re.search(r"共用|合并|一并|一起|汇总|、", text):
        return
    # An outlet followed by a *new* subject in the next clause does not serve
    # that process (e.g. 排放(DA001)，点胶废气加强车间通风).
    first_outlet = next(m for m in _CODE.finditer(text) if m[1] == "DA" and int(m[2]))
    first_name = _PROCESS.search(text)
    if "," in text[first_outlet.end():first_name.start()]:
        return
    flows = _FLOW.findall(text) if "理论" not in text else []
    flow = float(flows[0]) if len(flows) == len(outlets) == 1 else None
    for process in processes:
        for outlet in outlets:
            yield _edge(process, facilities[0] if facilities else "", outlet, sources,
                        status="observed" if len(processes) == 1 or "共用" in text else "candidate", flow=flow)


def extract_topology(idx: AssetIndex) -> list[dict]:
    """Return traceable edges for one original. Missing TA codes stay blank."""
    tables, lines, rows = defaultdict(lambda: defaultdict(list)), defaultdict(list), []
    for a in idx.assets:
        if a.kind == "CELL" and a.table and a.row is not None:
            tables[a.page, a.table][a.row].append(a)
        elif a.kind == "TXT":
            lines[a.page].append(a)
        elif a.kind == "ROW":
            rows.append(a)

    edges = []
    for (page, _), groups in tables.items():
        edges.extend(_table_edges(groups, lines[page]))
    for page_lines in lines.values():
        for text, sources in _statements(page_lines):
            edges.extend(_statement_edges(text, sources))
    for a in rows:
        if a.row not in tables.get((a.page, a.table), {}):
            for text, sources in _statements([a]):
                edges.extend(_statement_edges(text, sources))

    merged, flows = {}, defaultdict(set)
    identified = defaultdict(set)
    for e in edges:
        if e["facility"] and e["status"] == "observed":
            identified[e["process"], e["outlet"]].add(e["facility"])
    for e in edges:
        key = (e["process"], e["outlet"], e["facility"])
        # Preserve corroborating process/outlet evidence when exactly one
        # facility is identified. Never duplicate a joint flow over two TAs.
        candidates = identified.get(key[:2])
        if not e["facility"] and candidates:
            if len(candidates) != 1 or e["status"] != "observed":
                continue
            key = (*key[:2], next(iter(candidates)))
            e = {**e, "facility": key[2]}
        if key not in merged or merged[key]["status"] == "candidate" and e["status"] == "observed":
            merged[key] = e
            flows[key].clear()
        result = merged[key]
        if result["status"] == e["status"]:
            result["ids"] = list(dict.fromkeys(result["ids"] + e["ids"]))
            if e.get("airflow_m3_h"):
                flows[key].add(e["airflow_m3_h"])
            if len(flows[key]) == 1:
                result["airflow_m3_h"] = next(iter(flows[key]))
            else:
                result.pop("airflow_m3_h", None)
    return [merged[k] for k in sorted(merged)]
