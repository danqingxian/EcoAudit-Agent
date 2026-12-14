"""Recover a physical, page-local ruled grid without replacing logical table assets.

No title, field labels or expected values take part in segmentation. Missing
outer rules are inferred *only* between repeated horizontal endpoints with a
shared interior divider. All text still comes from visible glyphs on the page.
"""

from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path
from math import hypot
import re
from statistics import median

import pdfplumber
from pdfminer.pdfdevice import PDFTextDevice
from pdfminer.pdfinterp import PDFPageInterpreter
from pdfminer.pdftypes import resolve1
from pdfplumber import utils
from pdfplumber.table import TableFinder

from .assets import Asset, AssetIndex, norm_text
from .loader import fingerprint
from .pdf_layers import _slant, reading_layer, repeated_layers

_TOL = 3  # points, as in pdfplumber's default snap/intersection settings


class _TextModes(PDFTextDevice):
    """Track non-painting text in clipping mode and nested form streams."""

    def render_string(self, textstate, *args, **kwargs):
        self.skip = textstate.render in (3, 7)
        return super().render_string(textstate, *args, **kwargs)

    def render_char(self, matrix, font, fontsize, scaling, rise, cid, *args):
        self.modes[tuple(matrix)].append(self.skip)
        return font.char_width(cid) * fontsize * scaling


def _visible(original, patterns):
    page, ocr, _, hidden = reading_layer(original, patterns)
    # reading_layer handles ordinary invisible search text. PDF Form XObjects
    # have their own content streams and clip-only text also paints no glyphs.
    streams = (resolve1(s) for s in original.page_obj.contents)
    if ocr or not any(
        re.search(rb"(Tr|Do)\b", s.get_data()) for s in streams if hasattr(s, "get_data")
    ):
        return page, ocr, hidden
    device = _TextModes(original.pdf.rsrcmgr)
    device.modes = defaultdict(deque)
    try:
        PDFPageInterpreter(original.pdf.rsrcmgr, device).process_page(original.page_obj)
        masked = set()
        for glyph in original.chars:
            modes = device.modes[tuple(glyph["matrix"])]
            if modes and modes.popleft():
                masked.add(id(glyph))
        if masked:
            page = page.filter(lambda obj: id(obj) not in masked)
        return page, ocr, max(hidden, len(masked))
    finally:
        device.close()


def _stamp_runs(page):
    """Find widely tiled, inclined text, without assuming stamp content.

    Split at a baseline change or a large gap in rotated text coordinates.
    Independent page labels using the same font/angle retain their own runs.
    """
    styles = defaultdict(list)
    for c in page.chars:
        if (style := _slant(c)) and c["text"].strip():
            styles[style].append(c)
    for style, chars in styles.items():
        runs = []
        for c in chars:
            a, b, _, _, x, y = c["matrix"]
            size = hypot(a, b)
            if runs:
                prev = runs[-1][-1]
                dx, dy = x - prev["matrix"][4], y - prev["matrix"][5]
                along = (dx * a + dy * b) / size
                offset = abs(dx * b - dy * a) / size
                if offset <= 2 and 0 < along <= 2.25 * max(1, abs(prev["adv"]) * size):
                    runs[-1].append(c)
                    continue
            runs.append([c])
        tiled = defaultdict(list)
        for run in runs:
            if len(run) >= 3:
                tiled["".join(c["text"] for c in run)].append(run)
        for label, group in tiled.items():
            if len(group) < 3 or not any(ch.isalpha() for ch in label):
                continue
            origins = [r[0]["matrix"][4:] for r in group]
            xs, ys = zip(*origins)
            baseline = [y - style[0] * x for x, y in origins]
            if (
                max(xs) - min(xs) < 0.32 * page.width
                or max(ys) - min(ys) < 0.32 * page.height
                or max(baseline) - min(baseline) < 0.12 * page.height
            ):
                continue
            yield (style, label), list(zip(origins, group))


def _overlap(point, others):
    x, y = point
    return any(hypot(x - i, y - j) < 3 for i, j in others)


def _confirmed_stamps(pdf):
    """Confirm the same placement on independent pages of a given orientation."""
    samples = defaultdict(int)
    prior = defaultdict(list)
    confirmed = defaultdict(set)
    for page in pdf.pages:
        orientation = page.width > page.height
        if samples[orientation] >= 4:
            continue
        samples[orientation] += 1
        for key, locations in _stamp_runs(page):
            current = [p for p, _ in locations]
            for old in prior[key]:
                shared = [pt for pt in current if _overlap(pt, old)]
                if len(shared) >= 3:
                    confirmed[key].update(shared)
            prior[key].append(current)
    return confirmed


def _filter_stamps(page, confirmed):
    if not confirmed:
        return page, 0
    ids = set()
    for key, runs in _stamp_runs(page):
        if key not in confirmed:
            continue
        matched = [run for point, run in runs if _overlap(point, confirmed[key])]
        if len(matched) >= 3:
            ids.update(id(c) for run in matched for c in run)
    if not ids:
        return page, 0
    return page.filter(lambda obj: id(obj) not in ids), len(ids)


def _sides(edges):
    """Infer short vertical segments, never a page-wide column cut."""
    horizontal = [e for e in edges if e["orientation"] == "h"]
    vertical = [e for e in edges if e["orientation"] == "v"]
    for side in ("x0", "x1"):
        for group in utils.cluster_objects(horizontal, side, _TOL):
            x = median(e[side] for e in group)
            # A wider enclosing rule may close the very first or last
            # row. Reuse the established edge only up to that crossing.
            if len(group) >= 3:
                crossing = [e for e in horizontal if e["x0"] < x - _TOL and e["x1"] > x + _TOL]
                for limit, direction in ((min, -1), (max, 1)):
                    y = limit(e["top"] for e in group)
                    outside = [e for e in crossing if (e["top"] - y) * direction > _TOL]
                    if outside:
                        group.append(min(outside, key=lambda e: abs(e["top"] - y)))
            group.sort(key=lambda e: e["top"])
            for a, b in zip(group, group[1:]):
                top, bottom = a["top"], b["top"]
                if bottom - top <= _TOL:
                    continue
                through = [
                    e["x0"]
                    for e in vertical
                    if e["top"] <= top + _TOL and e["bottom"] >= bottom - _TOL
                ]
                if any(abs(x - z) <= _TOL for z in through):
                    continue
                left = max(a["x0"], b["x0"]) - _TOL
                right = min(a["x1"], b["x1"]) + _TOL
                if any(left < z < right for z in through):
                    yield dict(
                        object_type="line",
                        x0=x,
                        x1=x,
                        top=top,
                        bottom=bottom,
                        height=bottom - top,
                        width=0,
                    )


def _title(lines, bounds):
    """Only nearby, visually aligned text is supplied as an optional hint."""
    left, top, right, _ = bounds
    for line in reversed(lines):
        distance = top - line["bottom"]
        if distance < -1 or distance > 30:
            continue
        if left <= (line["x0"] + line["x1"]) / 2 <= right:
            return norm_text(line["text"].strip())
    return None


def _cell_text(value):
    # Wrapped names are one label. Do not turn two independent numbers on
    # different lines into an invented quantity.
    return re.sub(r"(?<=\d)\n(?=\d)", " ", norm_text(value)).replace("\n", "").strip()


def _grids(page, pn, code, prior, stats):
    finder = TableFinder(page)
    extra = list(_sides(finder.edges))
    physical = page.find_tables({"explicit_vertical_lines": extra}) if extra else finder.tables
    lines = page.extract_text_lines(return_chars=False) if physical else []
    found = []
    for table in sorted(physical, key=lambda t: (t.bbox[1], t.bbox[0])):
        rows = table.rows
        if len(rows) < 2 or len(rows[0].cells) < 2:
            continue
        name = f"grid{pn}-{len(found) + 1}"
        title = _title(lines, table.bbox)
        cells = []
        for ri, (row, texts) in enumerate(zip(rows, table.extract()), 1):
            for ci, (bounds, raw) in enumerate(zip(row.cells, texts), 1):
                if not bounds or not raw or not (value := _cell_text(raw)):
                    continue
                ident = f"{code}_P{pn:03d}_GRID{len(found) + 1}_R{ri:03d}C{ci:03d}"
                cells.append(Asset(ident, pn, "GRID", value, list(bounds), name, title, ri, ci))
        if not cells:
            continue
        left, top, right, bottom = table.bbox
        before = {
            cell.col
            for cell in cells
            if any(
                abs(c.bbox[0] - cell.bbox[0]) <= _TOL
                and top <= (c.bbox[1] + c.bbox[3]) / 2 < bottom
                for c in prior
            )
        }
        extra_cols = sorted({c.col for c in cells} - before)
        stats["details"].append(
            dict(
                page=pn,
                table=name,
                rows=len(rows),
                columns=len(rows[0].cells),
                old_columns=len(before),
                recovered_columns=len(extra_cols),
                new_column_indices=extra_cols,
                bbox=[left, top, right, bottom],
            )
        )
        found.append(cells)
    if not found and (
        len([e for e in finder.edges if e["orientation"] == "h"]) >= 3 or pn in stats["image_pages"]
    ):
        stats["unrecognized_pages"].append(pn)
    return [cell for cells in found for cell in cells]


def recover(index: AssetIndex, path: str | Path) -> dict:
    """Append one GRID asset per non-empty physical cell, in reading order.

    Counts compare populated column positions with the original CELL assets,
    not the number of distinct business facts. Re-running is idempotent.
    """
    path = Path(path)
    digest = fingerprint(path)
    if index.source_sha256 and digest != index.source_sha256:
        raise ValueError("恢复表格前原件指纹不符")
    stats = dict(
        pages=index.n_pages,
        details=[],
        image_pages=[],
        hidden_pages=[],
        stamp_glyphs={},
        unrecognized_pages=[],
        no_text_pages=[],
    )
    prior = defaultdict(list)
    for asset in index.assets:
        if asset.kind == "CELL" and len(asset.bbox) == 4:
            prior[asset.page].append(asset)
    pending = []
    with pdfplumber.open(path) as pdf:
        if len(pdf.pages) != index.n_pages:
            raise ValueError("PDF 页数与索引不符")
        patterns = repeated_layers(pdf, range(1, index.n_pages + 1))
        stamps = _confirmed_stamps(pdf)
        for pn, original in enumerate(pdf.pages, 1):
            try:
                page, ocr, hidden = _visible(original, patterns)
                page, masked = _filter_stamps(page, stamps)
                if masked:
                    stats["stamp_glyphs"][str(pn)] = masked
                if hidden:
                    stats["hidden_pages"].append(pn)
                if any(
                    i["width"] * i["height"] > page.width * page.height / 4 for i in page.images
                ):
                    stats["image_pages"].append(pn)
                if ocr or not any(c["text"].strip() for c in page.chars):
                    stats["no_text_pages"].append(pn)
                    if pn in stats["image_pages"] or hidden:
                        stats["unrecognized_pages"].append(pn)
                    continue
                pending.extend(_grids(page, pn, index.project_code, prior[pn], stats))
            finally:
                original.close()
    if fingerprint(path) != digest:
        raise ValueError("恢复表格期间原件发生变化")
    if any(index.get(a.asset_id) not in (None, a) for a in pending):
        raise ValueError("物理表格证据编号冲突")
    for asset in pending:
        if not index.exists(asset.asset_id):
            index.add(asset)
    stats.update(
        tables=len(stats["details"]),
        cells=len(pending),
        recovered_columns=sum(t["recovered_columns"] for t in stats["details"]),
        gap_pages=sorted({t["page"] for t in stats["details"] if t["recovered_columns"]}),
    )
    return stats
