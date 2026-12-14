"""Separate repeated diagonal overlays and invisible PDF search text before line/table grouping."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
import re

from pdfminer.converter import PDFPageAggregator
from pdfminer.pdfinterp import PDFPageInterpreter
from pdfminer.pdftypes import resolve1


def _slant(c):
    matrix = c.get("matrix")
    if not matrix:
        return None
    a, b = matrix[:2]
    if not a or not 0.25 <= abs(b / a) <= 4:
        return None
    return (round(b / a, 2), c.get("fontname"))


def _patterns(page):
    runs = defaultdict(list)
    for c in page.chars:
        style = _slant(c)
        if style and c["text"].strip():
            runs[style].append(c)
    for style, chars in runs.items():
        seq = "".join(c["text"] for c in chars)
        # Require an exact repeated string, on distinct baselines, spanning the page.
        cycle = (seq + seq).find(seq, 1)
        if not 6 <= cycle <= len(seq) // 2 or len(seq) % cycle:
            continue
        if max(c["x1"] for c in chars) - min(c["x0"] for c in chars) < page.width * 0.45:
            continue
        offsets = [c["matrix"][5] - style[0] * c["matrix"][4] for c in chars]
        if max(offsets) - min(offsets) < page.height * 0.12:
            continue
        yield style, seq[:cycle]


def repeated_layers(pdf, numbers):
    """An inclined heading on one page alone is not evidence of a watermark."""
    counts = Counter()
    for n in list(dict.fromkeys(numbers))[:3]:
        counts.update(set(_patterns(pdf.pages[n - 1])))
    return {pattern for pattern, n in counts.items() if n >= 2}


class _RenderModes(PDFPageAggregator):
    """pdfplumber exposes glyph positions but not the PDF text rendering mode."""

    invisible = False

    def render_string(self, textstate, *args, **kwargs):
        self.invisible = textstate.render == 3
        return super().render_string(textstate, *args, **kwargs)

    def render_char(self, matrix, *args, **kwargs):
        self.modes[tuple(matrix)].append(self.invisible)
        return super().render_char(matrix, *args, **kwargs)


def _hidden(page):
    # The stream match is only a fast-path hint. Confirm with the PDF interpreter.
    streams = (resolve1(s) for s in page.page_obj.contents)
    if not any(re.search(rb"\b3\s*Tr\b", s.get_data()) for s in streams if hasattr(s, "get_data")):
        return set()
    device = _RenderModes(page.pdf.rsrcmgr)
    try:
        device.modes = defaultdict(deque)
        PDFPageInterpreter(page.pdf.rsrcmgr, device).process_page(page.page_obj)
        found = set()
        for char in page.chars:
            matrix = tuple(char["matrix"])
            modes = device.modes[matrix]
            if modes and modes.popleft():
                found.add(id(char))
        return found
    finally:
        device.close()


def reading_layer(page, patterns):
    """Return a non-mutating view used for *both* native lines and ruled cells."""
    repeated = {k for k, s in _patterns(page) if (k, s) in patterns} if patterns else set()
    masked = {id(c) for c in page.chars if repeated and _slant(c) in repeated}
    hidden = _hidden(page)
    # On image-only pages, a searchable invisible layer is OCR, not native print.
    # Keep its anchors marked as OCR. On mixed pages, use the printed text only.
    image = any(i["width"] * i["height"] > page.width * page.height / 4 for i in page.images)
    ignored = hidden | masked
    visible = any(id(c) not in ignored and c["text"].strip() for c in page.chars)
    ocr = bool(hidden and not visible and image)
    if not ocr:
        masked.update(hidden)
    if masked:
        page = page.filter(lambda obj: id(obj) not in masked)
    return page, ocr, bool(repeated), len(hidden)
