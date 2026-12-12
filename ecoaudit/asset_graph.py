"""Extract local evidence from vector process diagrams and selected carbon specifications."""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from pathlib import Path

import pdfplumber

from ecoaudit.parser.assets import CAPTION_RE, norm_text

_CONTROL = re.compile(r"活性炭|吸附|过滤|除尘|水帘|喷淋|洗涤塔|催化燃烧|焚烧炉|沸石|化粪池|污水处理厂|RTO|RCO|carbon|filter", re.I)
_OUTLET = re.compile(r"排气筒|排放口|DA\d{2,}|stack", re.I)
_PROCESS = re.compile(r"调漆|喷漆|喷涂|涂装|晾干|烘干|固化|燃烧|打磨|焊接|清洗|喷粉|喷塑|喷丸|机加工|组装|paint|coating", re.I)
_POLLUTANT = re.compile(r"非甲烷总烃|颗粒物|二甲苯|甲苯|苯系物|氮氧化物|二氧化硫|挥发性有机物|TVOC|VOCs?|NMHC", re.I)
_CARBON = re.compile(r"活性炭|炭箱|炭层|炭床")
_MASS = re.compile(r"(?:一次(?:性)?(?:装填|填装)量|装填量|填充量|活性炭的?用量)"
                   r"[，,:：；;（(为是按]*(?P<prefix>kg|千克|吨|t)?[）);；，,:：为是按]*"
                   r"(?P<amount>\d+(?:\.\d+)?)(?P<suffix>kg|千克|吨|t)?(?![\d./年月a-z])", re.I)
_TABLE_REF = re.compile(r"表(\d+(?:\.\d+)*[-－—]\d+)")


def _box(o):
    return o["x0"], o["top"], o["x1"], o["bottom"]


def _union(boxes):
    x0, y0, x1, y1 = zip(*boxes)
    return min(x0), min(y0), max(x1), max(y1)


def _ev(p, box, quote, modality):
    return {"page": p.page_number, "bbox": [round(v, 2) for v in box],
            "quote": quote, "modality": modality}


def _kind(label):
    if re.search(r"用水|废水|清洗水|生活污水|废活性炭|作为危废", label):
        return "stream"
    for rx, key in ((_OUTLET, "outlet"), (_CONTROL, "control"), (_PROCESS, "process"),
                    (_POLLUTANT, "pollutant")):
        if rx.search(label):
            return key
    return "label"


def _runs(chars):
    """Group by baseline first. Some PDFs encode horizontal labels as rotated glyphs."""
    groups = []
    for c in sorted(chars, key=lambda t: t["top"]):
        if not c["text"].strip():
            continue
        if not groups or c["top"] - groups[-1][0]["top"] > 2.2:
            groups.append([])
        groups[-1].append(c)
    for group in groups:
        spans = []
        for c in sorted(group, key=lambda t: t["x0"]):
            if not spans or c["x0"] - spans[-1][-1]["x1"] > 3:
                spans.append([])
            spans[-1].append(c)
        for span in spans:
            yield _union(map(_box, span)), norm_text("".join(c["text"] for c in span))


def _arrows(p):
    """Pair the shaft with a solid triangle or two short strokes meeting at its tip."""
    # Short diagonal wings form an open head. Index them by endpoint so gridded
    # tables, which may have thousands of horizontal/vertical rules, stay cheap.
    wings = {}
    for line in p.lines:
        if 1 < min(line["width"], line["height"]) and max(line["width"], line["height"]) < 18:
            a, b = line["pts"]
            for end, back in ((a, b), (b, a)):
                key = tuple(round(v, 1) for v in end)
                wings.setdefault(key, []).append((back, line))
    for shaft in p.lines:
        axis = int(shaft["height"] > shaft["width"])
        if min(shaft["width"], shaft["height"]) > 1 or max(shaft["width"], shaft["height"]) < 5:
            continue
        other = 1 - axis
        a, b = shaft["pts"]
        for start, tip in ((a, b), (b, a)):
            sign = 1 if tip[axis] > start[axis] else -1
            marks = [(pt, ln) for pt, ln in wings.get(tuple(round(v, 1) for v in tip), [])
                     if (tip[axis] - pt[axis]) * sign > 1]
            if len(marks) != 2:
                continue
            (left, l1), (right, l2) = marks
            if (abs(left[axis] - right[axis]) < .8
                    and abs(left[other] + right[other] - 2 * tip[other]) < .8):
                yield start, tip, axis, sign, _union([_box(shaft), _box(l1), _box(l2)])
    for shape in p.curves:
        pts = list(dict.fromkeys((round(x, 2), round(y, 2)) for x, y in shape["pts"]))
        if len(pts) != 3 or not shape["fill"] or not (1 < min(shape["width"], shape["height"])
                                                       <= max(shape["width"], shape["height"]) < 18):
            continue
        for axis in (0, 1):
            other = 1 - axis
            pts.sort(key=lambda q: q[axis])
            if abs(pts[0][axis] - pts[1][axis]) < .4:
                a, b, tip = pts
            elif abs(pts[1][axis] - pts[2][axis]) < .4:
                tip, a, b = pts
            else:
                continue
            base = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            if abs(base[other] - tip[other]) > .6:
                continue
            sign = 1 if tip[axis] > base[axis] else -1
            shafts = []
            for line in p.lines:
                start, end = sorted(line["pts"], key=lambda q: q[axis] * sign)
                if (math.dist(end, base) <= 2.4 and abs(start[other] - base[other]) <= 1
                        and math.dist(start, end) >= 5):
                    shafts.append((start, line))
            if len(shafts) == 1:
                start, line = shafts[0]
                yield start, tip, axis, sign, _union([_box(shape), _box(line)])
            break


def _endpoint(runs, frames, point, axis, side):
    """Prefer an adjacent figure box. Skip ambiguous or very distant labels."""
    other = 1 - axis
    hits = [b for b in frames if abs(b[axis + (2 if side < 0 else 0)] - point[axis]) < 3
            and b[other] - 1 <= point[other] <= b[other + 2] + 1]
    if len(hits) > 1:
        return None
    if hits:
        l, t, r, b = hits[0]
        content = [s for (x, y, u, v), s in runs if l <= (x + u) / 2 <= r and t <= (y + v) / 2 <= b]
        label = "".join(content)
        return (hits[0], label) if 0 < len(label) < 72 else None
    nearby = []
    for box, label in runs:
        gap = side * (box[axis + (2 if side < 0 else 0)] - point[axis])
        cross = abs((box[other] + box[other + 2]) / 2 - point[other])
        if -1 <= gap <= 14 and cross <= 4 and len(label) < 48:
            nearby.append((gap + cross, box, label))
    nearby.sort()
    if not nearby or (len(nearby) > 1 and nearby[1][0] - nearby[0][0] < 2):
        return None
    return nearby[0][1:]


class _Graph:
    def __init__(self, code, digest):
        self.scope = f"{code}_{digest[:12]}"
        self.nodes, self.edges, self.warnings = [], [], []
        self.count = Counter()
        self.nodes.append({"id": self.scope, "label": code, "kind": "project",
                           "evidence": {"modality": "document", "sha256": digest}})

    def add(self, p, kind, label, evidence, **attrs):
        self.count[p.page_number] += 1
        nid = f"{self.scope}_P{p.page_number:03d}_G{self.count[p.page_number]:03d}"
        node = {"id": nid, "kind": kind, "label": label, "evidence": evidence, **attrs}
        self.nodes.append(node)
        self.link(self.scope, nid, "mentions", evidence)
        return node

    def link(self, src, dst, relation, evidence, status="observed"):
        self.edges.append({"source": src, "target": dst, "relation": relation,
                           "status": status, "evidence": evidence})

    def diagram(self, p):
        arrows = list(_arrows(p))
        if not arrows:
            return
        runs = list(_runs(p.chars))
        frames = set()
        for sh in p.curves + p.rects:
            if not sh["stroke"] or sh["width"] < 8 or sh["height"] < 5:
                continue
            if sh["object_type"] == "curve":
                pts = {(round(x, 1), round(y, 1)) for x, y in sh["pts"]}
                if len(pts) != 4 or any(len({pt[k] for pt in pts}) != 2 for k in (0, 1)):
                    continue
            frames.add(tuple(round(v, 2) for v in _box(sh)))
        labels, unresolved = {}, 0
        for start, tip, axis, sign, arrow_box in arrows:
            src = _endpoint(runs, frames, start, axis, -sign)
            dst = _endpoint(runs, frames, tip, axis, sign)
            if not src or not dst or src == dst:
                unresolved += 1
                continue
            for box, label in (src, dst):
                if box not in labels:
                    labels[box] = self.add(p, _kind(label), label, _ev(p, box, label, "figure_text"))["id"]
            ev = _ev(p, arrow_box, "", "vector_arrow")
            ev.update(tail=[round(v, 2) for v in start], tip=[round(v, 2) for v in tip])
            # Optional caption above a horizontal connector, e.g. the collection method.
            if axis == 0:
                notes = [(b, s) for b, s in runs if arrow_box[0] - 1 <= b[0]
                         and b[2] <= arrow_box[2] + 1 and 0 <= start[1] - b[3] <= 4
                         and re.search(r"捕集|收集|输送|排放", s)]
                if len(notes) == 1:
                    ev["annotation"] = _ev(p, *notes[0], "figure_text")
            self.link(labels[src[0]], labels[dst[0]], "flow_to", ev)
        if unresolved:
            self.warnings.append(f"第 {p.page_number} 页有 {unresolved} 条箭头无法唯一匹配两端标签。")

    def text_and_tables(self, p):
        lines = [(l, norm_text(re.sub(r"\s+", "", l["text"]))) for l in p.extract_text_lines()]
        captions = [(line, m) for line, text in lines if (m := CAPTION_RE.match(text))]
        for line, text in lines:
            if not _CARBON.search(text) or CAPTION_RE.match(text):
                continue
            ref = _TABLE_REF.search(text)
            if ref and "见表" in text:
                self.add(p, "control", text, _ev(p, _box(line), text, "text"), table_ref=ref[1])
            if m := _MASS.search(text):
                self.mass(p, m, _ev(p, _box(line), text, "text"))
        if not captions:
            return
        for table in p.find_tables():
            if len(table.rows) < 2:
                continue
            near = [(l, m) for l, m in captions if -1 <= table.bbox[1] - l["bottom"] <= 28]
            if not near:
                continue
            cap, match = max(near, key=lambda pair: pair[0]["top"])
            table_id = None
            for row in table.rows:
                cells = [b for b in row.cells if b]
                if len(cells) < 2:
                    continue
                # A vertically merged cell must not extend this row into the next.
                bottom = min(b[3] for b in cells)
                if bottom - row.bbox[1] > 80:
                    continue
                # Reconstruct by character centres to avoid clipping a neighbouring row.
                parts = []
                for x0, y0, x1, _ in cells:
                    chars = [c for c in p.chars if x0 <= (c["x0"] + c["x1"]) / 2 < x1
                             and y0 <= (c["top"] + c["bottom"]) / 2 < bottom]
                    parts.append("".join(s for _, s in _runs(chars)))
                text = " | ".join(parts)
                if not re.search(r"\d", text):
                    continue
                m = _MASS.search("".join(parts[:2])) if _CARBON.search(match[2]) else None
                pollutants = [v for v in parts if _POLLUTANT.fullmatch(v)]
                if not (m or pollutants):
                    continue
                if not table_id:
                    title = match.group(0)
                    table_id = self.add(p, "table", title, _ev(p, _box(cap), title, "table_title"),
                                        table_ref=match[1])["id"]
                ev = _ev(p, (*row.bbox[:3], bottom), text, "table_row")
                if m:
                    node = self.mass(p, m, ev)
                    if node:
                        self.link(table_id, node["id"], "lists", ev)
                for chemical in pollutants:
                    node = self.add(p, "pollutant", chemical, ev)
                    self.link(table_id, node["id"], "lists", ev)

    def mass(self, p, match, ev):
        unit = match["suffix"] or match["prefix"]
        if not unit or (match["suffix"] and match["prefix"] and match["suffix"] != match["prefix"]):
            return None
        kg = float(match["amount"]) * (1000 if unit.lower() in ("吨", "t") else 1)
        if math.isfinite(kg):
            return self.add(p, "parameter", match[0], ev, quantity="carbon_mass", kg=kg)

    def candidates(self):
        """Never merge similar equipment names or turn adjacency into a verified connection."""
        for ref in [n for n in self.nodes if n["kind"] == "control" and n.get("table_ref")]:
            page = ref["evidence"]["page"]
            tables = [n for n in self.nodes if n["kind"] == "table" and n["table_ref"] == ref["table_ref"]
                      and _CARBON.search(n["label"]) and 0 <= n["evidence"]["page"] - page <= 1]
            if len(tables) != 1:
                continue
            table = tables[0]
            self.link(ref["id"], table["id"], "references", ref["evidence"])
            text_params = [n for n in self.nodes if n["kind"] == "parameter"
                           and n["evidence"]["modality"] == "text"
                           and n["evidence"]["page"] == page
                           and 0 < n["evidence"]["bbox"][1] - ref["evidence"]["bbox"][3] <= 240]
            if len(text_params) == 1:
                self.link(ref["id"], text_params[0]["id"], "possible_parameter",
                          text_params[0]["evidence"], "needs_review")
            controls = [n for n in self.nodes if n["kind"] == "control"
                        and n["evidence"]["modality"] == "figure_text"
                        and n["evidence"]["page"] == table["evidence"]["page"]
                        and _CARBON.search(n["label"])]
            if len(controls) == 1:
                self.link(controls[0]["id"], table["id"], "possible_specification",
                          table["evidence"], "needs_review")


def extract_asset_graph(pdf_path: str | Path, project_code: str, pages: list[int] | None = None) -> dict:
    """Extract native PDF evidence. Page numbers are 1-based. None selects the entire PDF."""
    if not isinstance(project_code, str) or not project_code.strip():
        raise ValueError("请提供项目编码。")
    with Path(pdf_path).open("rb") as stream:
        sha = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
        stream.seek(0)
        graph = _Graph(project_code, sha.hexdigest())
        with pdfplumber.open(stream) as pdf:
            selected = list(range(1, len(pdf.pages) + 1)) if pages is None else list(pages)
            if not selected or any(type(n) is not int or not 1 <= n <= len(pdf.pages) for n in selected):
                raise ValueError(f"页码必须为 1 至 {len(pdf.pages)} 的整数。")
            selected = sorted(set(selected))
            for n in selected:
                p = pdf.pages[n - 1]
                if not p.chars:
                    graph.warnings.append(f"第 {n} 页无可读文字层，扫描页需先进行 OCR。")
                else:
                    graph.diagram(p)
                    graph.text_and_tables(p)
                p.close()
    graph.candidates()
    relations = Counter(e["relation"] for e in graph.edges)
    if not relations["flow_to"]:
        graph.warnings.append("未提取到可配对的矢量箭头。位图、曲折连线和未识别图形需人工复核。")
    return {"project_code": project_code, "document_sha256": sha.hexdigest(), "pages": selected,
            "nodes": graph.nodes, "edges": graph.edges, "warnings": graph.warnings,
            "summary": {"nodes": len(graph.nodes), "edges": len(graph.edges),
                        "flow_edges": relations["flow_to"], "needs_review": sum(
                            e["status"] == "needs_review" for e in graph.edges),
                        "by_kind": dict(Counter(n["kind"] for n in graph.nodes))}}
