"""Optional vector PDF reader. Keep slanted stamps separate from horizontal cells."""
from pathlib import Path

import pdfplumber

from .assets import Asset, AssetIndex, _add_page_tables, norm_text
from .loader import fingerprint


def _horizontal(obj):
    return obj["object_type"] != "char" or abs(obj["matrix"][1]) < 1e-6


def _slanted_runs(chars):
    """Split the PDF drawing sequence when its direction or baseline changes."""
    run = []
    for c in chars:
        if _horizontal(c):
            if run:
                yield run
                run = []
            continue
        if run:
            a, b, _, _, x, y = run[-1]["matrix"]
            u, v, _, _, xx, yy = c["matrix"]
            dx, dy = xx-x, yy-y
            if (abs(a-u)+abs(b-v) > 0.001 or abs(a*dy-b*dx) > 1 or
                    a*dx+b*dy < -0.1 or a*dx+b*dy > 2*max(c["size"], run[-1]["size"])):
                yield run
                run = []
        run.append(c)
    if run:
        yield run


def index_text_layers(path, code):
    path = Path(path)
    sha = fingerprint(path)
    with pdfplumber.open(path) as pdf:
        idx = AssetIndex(code, path.name, len(pdf.pages), source_sha256=sha)
        tables, previous = {}, None
        for pn, page in enumerate(pdf.pages, 1):
            body = page.filter(_horizontal)
            for n, row in enumerate(body.extract_text_lines(return_chars=False), 1):
                bbox = [round(row[k], 2) for k in ("x0", "top", "x1", "bottom")]
                idx.add(Asset(f"{code}_P{pn:03}_TXT_L{n:03}", pn, "TXT", norm_text(row["text"]), bbox))
            previous = _add_page_tables(idx, body, pn, tables, previous)
            for n, run in enumerate(_slanted_runs(page.chars), 1):
                bbox = [round(fn(c[k] for c in run), 2) for fn, k in
                        ((min, "x0"), (min, "top"), (max, "x1"), (max, "bottom"))]
                text = norm_text("".join(c["text"] for c in run))
                idx.add(Asset(f"{code}_P{pn:03}_ROT_L{n:03}", pn, "ROT", text, bbox))
            page.close()
    if fingerprint(path) != sha:
        raise ValueError("分层读取时原件发生变化")
    return idx
