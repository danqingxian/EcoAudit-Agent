"""格式只决定读取方式。核查器共享同一套资产、逻辑表行、章节及物理页码。"""
from __future__ import annotations

from collections import defaultdict
import hashlib
from dataclasses import replace
from pathlib import Path

from ecoaudit.parser.attachments import IMAGES, check_office, image_index, workbook_index
from ecoaudit.parser.assets import Asset, AssetIndex, build_index
from ecoaudit.parser.text_report import TOC_RE, build_index_from_text, route_sections, select_core


def pdf_routing(idx: AssetIndex) -> dict:
    """从目录和正文标题交叉定位。保留 PDF 物理页，不用页脚页号覆盖封面偏移。"""
    lines = defaultdict(list)
    front = []
    for a in idx.assets:
        if a.kind not in {"TXT", "TBL"}:
            continue
        if TOC_RE.match(a.text):
            front.append(a.text)
        else:
            lines[a.page].append(a.text)
    sections = route_sections(sorted(lines.items()), front)
    return {
        "sections_found": len(sections),
        "core": [vars(s) for s in select_core(sections)],
        "pages_total": idx.n_pages,
        "pages_parsed": len({a.page for a in idx.assets}),
        "source": {"format": "pdf", "method": "pdfplumber",
                   "page_source": "physical", "pages_note": "页码按 PDF 文件顺序计，含封面与目录"},
    }


def _word_tables(idx: AssetIndex) -> dict:
    rows = defaultdict(dict)
    for a in idx.assets:
        if a.kind == "CELL" and a.table and a.row and a.col:
            key = (a.page, a.row)
            cells = rows[a.table].setdefault(key, [])
            cells.extend([None] * (a.col - len(cells)))
            cells[a.col - 1] = a
    return {t: list(r.values()) for t, r in rows.items()}


def add_logical_rows(idx: AssetIndex, tables: dict) -> None:
    """合并同一框线行的多行文本。单元格与原版面行仍可独立引用。"""
    titles = {a.table: a.table_title for a in idx.assets if a.asset_id.endswith("_CAP")}
    for number, rows in tables.items():
        for row in rows:
            cells = [c for c in row if c]
            if len(cells) < 2:
                continue
            first = cells[0]
            # 横跨多行的合并单元格不应使截图覆盖其下整个表格。
            top = min(c.bbox[1] for c in cells)
            bottom = min(c.bbox[3] for c in cells)
            bounds = [min(c.bbox[0] for c in cells), top, max(c.bbox[2] for c in cells), bottom]
            aid = f"{idx.project_code}_P{first.page:03d}_TBL{number}_ROW{first.row:02d}"
            idx.add(Asset(aid, first.page, "ROW", " ".join(c.text for c in cells),
                          bounds, number, titles.get(number), first.row))


def chapter_view(idx: AssetIndex) -> AssetIndex:
    """一张表只送入一种行表示。跨页表用合并行，纯文本表与 Word 表沿用原始行。"""
    represented = {(a.page, a.table) for a in idx.assets if a.kind == "ROW"}
    selected = []
    for a in idx.assets:
        if a.kind == "CELL":
            continue
        if a.kind == "ROW":
            selected.append(replace(a, kind="TBL"))
        elif not (a.kind == "TBL" and (a.page, a.table) in represented and not a.asset_id.endswith("_CAP")):
            selected.append(a)
    selected.sort(key=lambda a: (a.page, a.bbox[1] if a.bbox else 0))
    return AssetIndex(idx.project_code, idx.source_pdf, idx.n_pages, selected, idx.source_sha256)


def fingerprint(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def read_report(path: str | Path, code: str, core_only: bool = False, *, uploaded: bool = False):
    path = Path(path)
    before = fingerprint(path)
    with path.open("rb") as stream:
        is_pdf = stream.read(5) == b"%PDF-"
    ext = path.suffix.lower()
    if uploaded:
        if is_pdf != (ext == ".pdf"):
            raise ValueError("文件内容与格式不符。")
        if ext == ".docx":
            check_office(path)
        elif ext in (".html", ".txt"):
            from ecoaudit.parser.word import sniff
            if sniff(path) not in ("text", "html"):
                raise ValueError("请选择文本或网页原件。")
    if is_pdf:
        tables = {}
        layers = {}
        idx = build_index(path, code, tables=tables, layers=layers)
        routing = pdf_routing(idx)
        if layers:
            notes = {
                "diagonal": "已分离跨页重复的斜向水印，正文和表格仍按原页定位。",
                "hidden": "已排除与可见正文混排或无对应图像的隐藏文字，必要时核对原件。",
                "ocr": "扫描件内嵌的文字为识别结果，单位名称和数值需回原页确认。",
            }
            routing.update(pdf_layers=layers, notes=[notes[k] for k in layers])
        add_logical_rows(idx, tables)
    elif ext == ".xlsx" or ext in IMAGES:
        read = workbook_index if ext == ".xlsx" else image_index
        idx, routing = read(path, code)
        tables = _word_tables(idx) if ext == ".xlsx" else {}
    else:
        idx, routing = build_index_from_text(path, code, core_only=core_only, allow_external=not uploaded)
        tables = _word_tables(idx)
    if fingerprint(path) != before:
        raise ValueError("建档期间原件发生变化，请确认版本后重新建档。")
    idx.source_sha256 = before
    return idx, tables, routing


def index_any(path: str | Path, code: str, core_only: bool = False) -> tuple[AssetIndex, dict]:
    idx, _, routing = read_report(path, code, core_only=core_only)
    return idx, routing
