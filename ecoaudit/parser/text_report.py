"""文本版报告的资产化 + 长文档分层调度（策划书 4.8）。

适用于只有文字层导出（.txt）的报告：按“空行 + 单独一行页码”切页，页码即报告正文页码。
第一阶：读目录与正文标题，算出每章的页码区间，只保留核算相关的核心章节；
第二阶：核心章节逐行签发 Asset_ID（{项目编码}_P{页码}_TXT_L{行号} / _TBL{表号}_R{行号}）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ecoaudit.parser.assets import Asset, AssetIndex

CAP_RE = re.compile(r"^\s*表\s*(\d+(?:\.\d+)*\s*[-－—]\s*\d+)\s*(.*)$")
HEAD_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,2})\s*([一-鿿“][^\.。，,；;]{1,30})$")

CORE_KEYWORDS = ["工程分析", "固体废物", "污染防治", "环境保护措施", "污染源", "物料平衡", "水平衡"]


@dataclass
class Section:
    num: str
    title: str
    page_start: int
    page_end: int | None = None


def split_pages(text: str) -> tuple[list[tuple[int, list[str]]], list[str]]:
    """返回 ([(正文页码, 行列表)], 封面+目录行)。目录部分页码从 1 重新开始，单独返回。"""
    lines = text.replace("\r\n", "\n").split("\n")
    pages: dict[tuple[int, int], list[str]] = {}
    part, page = 0, 0
    for i, line in enumerate(lines):
        s = line.strip()
        if re.fullmatch(r"\d{1,3}", s) and i > 0 and lines[i - 1].strip() == "":
            n = int(s)
            if n == 1 and page > 1:
                part += 1
            page = n
            continue
        pages.setdefault((part, page), []).append(line)
    last = max((p for p, _ in pages), default=0)
    body = [(pg, ls) for (p, pg), ls in sorted(pages.items()) if p == last]
    front = [l for (p, _), ls in sorted(pages.items()) if p < last for l in ls]
    if body and body[0][0] == 0:
        if len(body) == 1:
            body = [(1, body[0][1])]
        else:
            front.extend(body.pop(0)[1])
    return body, front


TOC_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,2})\s*(.+?)(?:\.{3,}|…{2,}|·{3,}|\t+\s*[\dIVXivx]+\s*$)")


def route_sections(body: list[tuple[int, list[str]]], front: list[str], by_title: bool = False) -> list[Section]:
    """用目录里出现过的标题去正文中定位，得到章节页码区间。
    by_title=True（Word 文档）：标题编号若是 Word 自动编号、不在正文文字里，就按标题文字定位。"""
    toc = {}
    for l in front:
        m = TOC_RE.match(l.strip())
        if m:
            toc[m.group(1)] = re.sub(r"\s+", "", m.group(2))
    secs: list[Section] = []
    seen = set()
    for pg, ls in body:
        for l in ls:
            m = HEAD_RE.match(l.strip())
            if not m or m.group(1) in seen:
                continue
            num, title = m.group(1), re.sub(r"\s+", "", m.group(2))
            if num in toc and (toc[num].startswith(title[:4]) or title.startswith(toc[num][:4])):
                seen.add(num)
                secs.append(Section(num, toc[num], pg))
    if by_title:
        for num, title in toc.items():
            if num in seen or not title:
                continue
            hit = None
            for pg, ls in body:
                for l in ls:
                    t = re.sub(r"\s+", "", l)
                    t = re.sub(r"^(第[一二三四五六七八九十百]+[章节]|\d{1,2}(?:\.\d{1,2}){0,2})", "", t)
                    if t == title:
                        hit = pg
                        break
                if hit:
                    break
            if hit:
                seen.add(num)
                secs.append(Section(num, title, hit))
        key = lambda x: tuple(int(v) for v in x.num.split("."))
        secs.sort(key=lambda x: (x.page_start, key(x)))
    for i, s in enumerate(secs):
        depth = s.num.count(".")
        nxt = next((t for t in secs[i + 1:] if t.num.count(".") <= depth), None)
        s.page_end = (nxt.page_start if nxt else body[-1][0])
    return secs


def select_core(secs: list[Section], keywords=CORE_KEYWORDS) -> list[Section]:
    picked = []
    for s in secs:
        if any(k in s.title for k in keywords):
            if not any(p.num != s.num and s.num.startswith(p.num + ".") for p in picked):
                picked.append(s)
    return picked


def read_plain_text(path: str | Path) -> str:
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def build_index_from_text(path: str | Path, project_code: str, core_only: bool = True, *, allow_external=True):
    """文本版报告；Word 文档（.doc/.docx/RTF/网页）也走这里，由 build_index_from_word 直读。"""
    from ecoaudit.parser.word import is_word_file
    if is_word_file(path):
        return build_index_from_word(path, project_code, core_only, allow_external=allow_external)
    body, front = split_pages(read_plain_text(path))
    return _build(body, front, Path(path).name, project_code, core_only)


def build_index_from_word(path: str | Path, project_code: str, core_only: bool = True, *, allow_external=True):
    """Word 报告：段落一行、表格一行一行（另签发单元格级 Asset_ID），目录行用于分层调度。"""
    from ecoaudit.parser.word import read_word
    doc = read_word(path, allow_external=allow_external)
    body, front, cells = [], [], {}
    for pg, items in doc.pages_with_cells():
        kept = []
        for line, rc in items:
            if rc is None and TOC_RE.match(line.strip()):
                front.append(line)
                continue
            kept.append(line)
            if rc is not None:
                cells[(pg, len(kept))] = rc
        body.append((pg, kept))
    idx, routing = _build(body, front, Path(path).name, project_code, core_only, cells=cells)
    routing["source"] = {"format": "word", "method": doc.method, "page_source": doc.page_source,
                         "pages_note": {"rendered": "页码取自 Word 保存时的分页",
                                        "hard-breaks": "页码按文档中的分页符计算",
                                        "estimated": "文档没有分页信息，页码按篇幅估算（约 40 行/页）"}[doc.page_source],
                         "notes": doc.notes}
    return idx, routing


def _build(body, front, name, project_code, core_only=True, cells=None):
    word_mode = cells is not None
    cells = cells or {}
    secs = route_sections(body, front, by_title=word_mode)
    core = select_core(secs)
    keep = set()
    for s in core:
        keep.update(range(s.page_start, (s.page_end or s.page_start) + 1))
    use_keep = core_only and bool(keep)             # 找不到核心章节（如短文档、无目录）时全文解析
    idx = AssetIndex(project_code, name, max((p for p, _ in body), default=1))
    cur_tbl, cur_title, row, anon = None, None, 0, 0
    for pg, ls in body:
        if use_keep and pg not in keep:
            cur_tbl = None
            continue
        while ls and not ls[-1].strip():
            ls = ls[:-1]          # 页尾空行不代表表格结束（表格可能跨页续排）
        for li, l in enumerate(ls, start=1):
            t = l.strip()
            rc = cells.get((pg, li))
            if not t:
                if not (word_mode and cur_tbl and row == 0):   # Word：表题与表格之间的空段落不结束表格
                    cur_tbl = None
                continue
            m = CAP_RE.match(t)
            if m:
                cur_tbl = re.sub(r"\s|[－—]", lambda x: "" if x.group().isspace() else "-", m.group(1))
                cur_title, row = m.group(2).strip(), 0
                idx.add(Asset(f"{project_code}_P{pg:03d}_TBL{cur_tbl}_CAP", pg, "TBL", t, [], cur_tbl, cur_title, 0))
                continue
            hm = HEAD_RE.match(t)
            if rc is None and (t.startswith("图") or (hm and "." in hm.group(1))):
                cur_tbl = None
            if rc is not None and cur_tbl is None:               # Word 中没有表题的表格
                anon += 1
                cur_tbl, cur_title, row = f"p{pg}-{anon}", "", 0
            if cur_tbl:
                row += 1
                rid = f"{project_code}_P{pg:03d}_TBL{cur_tbl}_R{row:02d}"
                if idx.exists(rid):
                    rid = f"{rid}_{li:03d}"
                idx.add(Asset(rid, pg, "TBL", t, [], cur_tbl, cur_title, row))
                for ci, c in enumerate(rc or [], start=1):
                    if c.strip():
                        idx.add(Asset(f"{rid}C{ci}", pg, "CELL", c.replace("\n", " ").strip(), [], cur_tbl, cur_title, row, ci))
            else:
                idx.add(Asset(f"{project_code}_P{pg:03d}_TXT_L{li:03d}", pg, "TXT", t, []))
    routing = {"sections_found": len(secs), "core": [s.__dict__ for s in core],
               "pages_total": len(body), "pages_parsed": len({a.page for a in idx.assets})}
    return idx, routing


def table_text(idx: AssetIndex, table: str) -> tuple[str, list[tuple[int, int, Asset]]]:
    """把一张（可能跨页的）文本表拼成一个字符串（去空白、数字间保留空格），并返回字符偏移到 Asset 的映射。"""
    rows = [a for a in idx.assets if a.table == table and a.kind != "CELL" and not a.asset_id.endswith("_CAP")]
    return joined_text(rows)


def pages_text(idx: AssetIndex, p0: int, p1: int, kinds=("TXT",)):
    return joined_text([a for a in idx.assets if p0 <= a.page <= p1 and a.kind in kinds])


def joined_text(rows: list[Asset]) -> tuple[str, list[tuple[int, int, Asset]]]:
    buf, spans = "", []
    for a in rows:
        t = re.sub(r"(?<=\d)\s+(?=\d)", " ", a.text)
        t = re.sub(r"(?<!\d)\s+|\s+(?!\d)", "", t)
        spans.append((len(buf), len(buf) + len(t), a))
        buf += t
    return buf, spans


def assets_at(spans, start: int, end: int) -> list[Asset]:
    return [a for s0, s1, a in spans if s0 < end and s1 > start]
