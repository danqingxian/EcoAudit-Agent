"""第一层：多模态资产感知层（MVP：文本层 PDF）。

把 PDF 拆成“行级资产”，每行签发全局唯一 Asset_ID 并绑定页码与坐标框。
Asset_ID 格式（策划书 4.1）：{项目编码}_P{页码:03d}_{类型}{编号}_{定位符}
  - 表格内的行：NJ2025_P049_TBL4-10_R08   （第 49 页表 4-10 第 8 行）
  - 正文行：    NJ2025_P048_TXT_L29       （第 48 页第 29 行）

支持按版面接续跨页框线表。无文字层扫描件需要另行 OCR。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, asdict, field
from pathlib import Path

import pdfplumber

from .pdf_layers import reading_layer, repeated_layers

def norm_text(s: str) -> str:
    """只规范化康熙部首（U+2F00–2FDF）与 CJK 兼容字（U+F900–FAFF），如“⽣”→“生”；全角标点保持原样。"""
    import unicodedata
    return "".join(_RADICAL_SUPP.get(ch) or (unicodedata.normalize("NFKC", ch) if ("\u2f00" <= ch <= "\u2fdf" or "\uf900" <= ch <= "\ufaff") else ch)
                   for ch in s)


# CJK 部首补充区（U+2E80–2EFF）没有兼容分解，常见的手工映射
_RADICAL_SUPP = dict(zip("⻔⻓⻅⻄⻘⻛⻝⻥⻰⻢⻬⻚⻋⻜⻣⻩⻁⻨⻮⻆⻉⻊⻌⻍", "门长见西青风食鱼龙马齐页车飞骨黄虎麦龟角贝赤辶辶"))


CAPTION_RE = re.compile(r"^\s*(?:[\u4e00-\u9fff]\s+)?表\s*(\d+(?:\.\d+)*\s*[-－—]\s*\d+)\s*(.*)$")


@dataclass
class Asset:
    asset_id: str
    page: int                 # 公示 PDF 页码（从 1 开始）
    kind: str                 # TXT | TBL | CELL | ROW
    text: str
    bbox: list[float]         # [x0, top, x1, bottom]，单位 pt，原点左上
    table: str | None = None  # 如 "4-10"
    table_title: str | None = None
    row: int | None = None
    col: int | None = None


@dataclass
class AssetIndex:
    project_code: str
    source_pdf: str
    n_pages: int
    assets: list[Asset] = field(default_factory=list)
    source_sha256: str | None = None

    def __post_init__(self):
        self._by_id = {a.asset_id: a for a in self.assets}

    def add(self, a: Asset):
        # 同页两处重复表号或续表题不能覆盖之前的证据。保留 _CAP 后缀供表题识别。
        if self.exists(a.asset_id):
            base = a.asset_id.removesuffix("_CAP")
            suffix = a.asset_id[len(base):]
            number = 2
            while self.exists(f"{base}_D{number}{suffix}"):
                number += 1
            a.asset_id = f"{base}_D{number}{suffix}"
        self.assets.append(a)
        self._by_id[a.asset_id] = a

    def get(self, asset_id: str) -> Asset | None:
        return self._by_id.get(asset_id)

    def exists(self, asset_id: str) -> bool:
        return asset_id in self._by_id

    def page_assets(self, page: int) -> list[Asset]:
        return [a for a in self.assets if a.page == page]

    def to_json(self, path: str | Path):
        Path(path).write_text(json.dumps(
            {"project_code": self.project_code, "source_pdf": self.source_pdf,
             "source_sha256": self.source_sha256, "n_pages": self.n_pages, "assets": [asdict(a) for a in self.assets]},
            ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def from_json(cls, path: str | Path) -> "AssetIndex":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(d["project_code"], d["source_pdf"], d["n_pages"],
                   [Asset(**a) for a in d["assets"]], d.get("source_sha256"))


def _is_table_row(line: dict, page_width: float, min_gaps: int = 1) -> bool:
    """粗判：表题之后、一行内存在大间隔（>2 个字宽）即视为表格行。"""
    chars = [c for c in line.get("chars", []) if c["text"].strip()]
    if len(chars) < 2:
        return False
    gaps = 0
    for a, b in zip(chars, chars[1:]):
        w = max(a["x1"] - a["x0"], 5)
        if b["x0"] - a["x1"] > 2 * w:
            gaps += 1
    return gaps >= min_gaps


def build_index(pdf_path: str | Path, project_code: str,
                pages: list[int] | None = None, *, tables: dict | None = None, layers: dict | None = None) -> AssetIndex:
    pdf_path = Path(pdf_path)
    with pdfplumber.open(pdf_path) as pdf:
        idx = AssetIndex(project_code, pdf_path.name, len(pdf.pages))
        page_nums = pages or list(range(1, len(pdf.pages) + 1))
        previous = None
        patterns = repeated_layers(pdf, page_nums)
        for pn in page_nums:
            original = pdf.pages[pn - 1]
            page, from_ocr, diagonal, hidden = reading_layer(original, patterns)
            if layers is not None:
                if diagonal:
                    layers.setdefault("diagonal", []).append(pn)
                if from_ocr or hidden:
                    layers.setdefault("ocr" if from_ocr else "hidden", []).append(pn)
            text_tag = "OCR_EMBEDDED" if from_ocr else "TXT"
            lines = page.extract_text_lines(return_chars=True)
            cur_table, cur_title, row_no = None, None, 0
            for li, line in enumerate(lines, start=1):
                text = norm_text(line["text"]).strip()
                if not text:
                    continue
                bbox = [round(line["x0"], 1), round(line["top"], 1),
                        round(line["x1"], 1), round(line["bottom"], 1)]
                # An embedded transcription stays a marked OCR line. It must
                # never acquire an unmarked native table/cell evidence ID.
                m = CAPTION_RE.match(text) if not from_ocr else None
                if m:
                    cur_table = re.sub(r"\s|[－—]", lambda s: "" if s.group().isspace() else "-", m.group(1))
                    cur_title, row_no = m.group(2).strip(), 0
                    idx.add(Asset(f"{project_code}_P{pn:03d}_TBL{cur_table}_CAP", pn, "TBL",
                                  text, bbox, cur_table, cur_title, 0))
                    continue
                # 表题之后：有大间隔的行、或明显短于正文宽度的行（单元格换行碎片）都算表内；
                # 遇到通栏正文段落即认为表格结束
                is_para = (line["x1"] - line["x0"]) > 0.72 * (page.width - 2 * 80) and \
                    not _is_table_row(line, page.width)
                compact = text.replace(" ", "")
                if re.fullmatch(r"[-－—]\d+[-－—]", compact) or compact.startswith("图"):
                    cur_table = None          # 页脚页码或图题：表格结束
                elif cur_table and len(compact) <= 2:
                    pass                      # 合并单元格的竖排单字，不计行号，按正文行登记
                elif cur_table and not is_para:
                    row_no += 1
                    idx.add(Asset(f"{project_code}_P{pn:03d}_TBL{cur_table}_R{row_no:02d}", pn, "TBL",
                                  text, bbox, cur_table, cur_title, row_no))
                    continue
                else:
                    cur_table = None
                idx.add(Asset(f"{project_code}_P{pn:03d}_{text_tag}_L{li:03d}", pn, "TXT", text, bbox))
            if tables is not None:
                previous = None if from_ocr else _add_page_tables(idx, page, pn, tables, previous)
            original.close()
    return idx


def add_struct_tables(idx: AssetIndex, pdf_path: str | Path, pages: list[int] | None = None,
                      max_cell_chars: int = 300) -> dict[str, list[list[Asset | None]]]:
    """用框线识别表格单元格（pdfplumber.find_tables），签发单元格级 Asset_ID。

    每一行按“其上方最近的表题”归属到表号，因此页面外框表格里嵌套的小表也能分开。
    返回 {表号: 行列表}，行内为单元格 Asset（无内容为 None）。同一表跨页时行号连续（初步的跨页缝合）。
    """
    tables: dict[str, list[list[Asset | None]]] = {}
    previous = None
    with pdfplumber.open(pdf_path) as pdf:
        nums = pages or range(1, len(pdf.pages) + 1)
        patterns = repeated_layers(pdf, nums)
        for pn in nums:
            page, from_ocr, _, _ = reading_layer(pdf.pages[pn - 1], patterns)
            previous = None if from_ocr else _add_page_tables(idx, page, pn, tables, previous, max_cell_chars)
            pdf.pages[pn - 1].close()
    return tables


def _add_page_tables(idx, page, pn, tables, previous, max_cell_chars=300):
    """行、单元格均保留原 PDF 物理坐标，只有页首且列布局一致时才接续上页表格。"""
    caps = sorted([a for a in idx.page_assets(pn) if a.asset_id.endswith("_CAP")], key=lambda a: a.bbox[1])
    last = None
    for ti, table in enumerate(page.find_tables(), start=1):
        rows = table.rows
        if not rows:
            continue
        # 用字符中点归属单元格，避免逐个 crop 重复扫描整页、截断相邻格文本。
        texts = table.extract()
        left, top, right, bottom = table.bbox
        layout = (len(rows[0].cells), left, right)
        continuation = (
            previous and previous[0] == pn - 1 and ti == 1 and top < 130
            and layout[0] == previous[2][0]
            and all(abs(x - y) < 10 for x, y in zip(layout[1:], previous[2][1:]))
        )
        for row, raw in zip(rows, texts):
            values = [norm_text(x or "").replace("\n", "").strip() for x in raw]
            if not any(0 < len(x) <= max_cell_chars for x in values):
                continue
            if any(x.startswith("表") and CAPTION_RE.match(x) for x in values):
                continue
            above = [c for c in caps if c.bbox[3] <= row.bbox[1] + 2]
            num = above[-1].table if above else (previous[1] if continuation else f"p{pn}-{ti}")
            current = tables.setdefault(num, [])
            r = len(current) + 1
            cells = []
            for ci, (value, cb) in enumerate(zip(values, row.cells), start=1):
                if cb is None or not value or len(value) > max_cell_chars:
                    cells.append(None)
                    continue
                a = Asset(f"{idx.project_code}_P{pn:03d}_TBL{num}_R{r:02d}C{ci}", pn, "CELL", value,
                          [round(v, 1) for v in cb], num, None, r, ci)
                idx.add(a)
                cells.append(a)
            current.append(cells)
            if bottom >= page.height - 140:
                last = (pn, num, layout)
    return last


def find_text(idx: AssetIndex, pattern: str, pages: list[int] | None = None, kinds=("TXT", "TBL")):
    """在逐页拼接（去空白，数字之间保留一个空格）的文本上做正则检索，返回 [(match, [命中涉及的 Asset])]。可跨行匹配。"""
    rx = re.compile(pattern)
    out = []
    page_set = set(pages) if pages else None
    by_page: dict[int, list[Asset]] = {}
    for a in idx.assets:
        if a.kind in kinds and (page_set is None or a.page in page_set):
            by_page.setdefault(a.page, []).append(a)
    for pn, assets in sorted(by_page.items()):
        buf, spans = "", []
        for a in assets:
            t = re.sub(r"(?<=\d)\s+(?=\d)", " ", a.text.strip())   # 数字之间保留一个空格作分隔
            t = re.sub(r"(?<!\d)\s+|\s+(?!\d)", "", t)
            spans.append((len(buf), len(buf) + len(t), a))
            buf += t
        for m in rx.finditer(buf):
            hit = [a for (s0, s1, a) in spans if s0 < m.end() and s1 > m.start()]
            out.append((m, hit))
    return out
