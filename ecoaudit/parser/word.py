"""Word 文档直读（不依赖 Microsoft Word、WPS 或 LibreOffice）。

环评报告、复核通报、批复等“沉睡数据”大量以 Word 保存，这里用纯 Python 直接读取：
- .docx（Office Open XML）：zipfile + ElementTree 解析正文段落和表格（保留行、单元格结构），
  按 Word 保存时写入的分页标记（lastRenderedPageBreak）确定页码；没有该标记时按硬分页符，再没有就按篇幅估算；
- .doc（Word 97-2003 二进制）：自带复合文档（CFB/OLE2）读取器，解析 FIB 与片段表（piece table）抽取正文，
  再读段落属性（PAPX FKP）区分“单元格结束”和“行结束”，还原表格；
- 扩展名是 .doc、实际是 RTF / 网页（HTML、MHT）/ docx 的文件，按文件头自动识别；
- 以上都失败时，才依次尝试本机 Microsoft Word、WPS（经 PowerShell 调 COM，仅 Windows）和 LibreOffice，
  把文件转成 .docx 再按第一种方式解析。

统一输出 WordDoc：blocks = [Block(kind="p", page, text) | Block(kind="table", page, rows=[[单元格, ...], ...])]。
"""
from __future__ import annotations

import bisect
import html
import html.parser
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

CHARS_PER_LINE, LINES_PER_PAGE = 38, 40          # 估算页码用：A4 小四号约 38 字/行、40 行/页


@dataclass
class Block:
    kind: str                       # "p" 段落 | "table" 表格
    page: int
    text: str = ""
    rows: list[list[str]] = field(default_factory=list)


@dataclass
class WordDoc:
    blocks: list[Block]
    method: str                     # docx-xml | doc-binary | rtf | html | word-com | wps-com | libreoffice
    page_source: str                # rendered（Word 保存的分页）| hard-breaks（硬分页符）| estimated（按篇幅估算）
    notes: list[str] = field(default_factory=list)

    @property
    def n_pages(self) -> int:
        return max((b.page for b in self.blocks), default=1)

    def text(self, cells_on_own_line: bool = True) -> str:
        """纯文本：每段一行；表格默认每个单元格一行（与 LibreOffice 导出 txt 的习惯一致），否则每行单元格用空格连接。"""
        out = []
        for b in self.blocks:
            if b.kind == "p":
                out.append(b.text)
            else:
                for r in b.rows:
                    if cells_on_own_line:
                        out.extend(c for c in r)
                    else:
                        out.append(_row_text(r))
        return "\n".join(out)

    def pages_with_cells(self) -> list[tuple[int, list[tuple[str, list[str] | None]]]]:
        """同 pages()，但每行附带单元格列表（段落行为 None）。"""
        by: dict[int, list] = {}
        for b in self.blocks:
            ls = by.setdefault(b.page, [])
            if b.kind == "p":
                ls.extend((x, None) for x in b.text.split("\n"))
            else:
                ls.extend((_row_text(r), r) for r in b.rows if any(c.strip() for c in r))
                ls.append(("", None))
        return sorted(by.items())

    def pages(self) -> list[tuple[int, list[str]]]:
        """按页组织的行（段落一行；表格一行一行，单元格用空格连接；表格前后补空行，作为表格边界）。"""
        by: dict[int, list[str]] = {}
        for b in self.blocks:
            ls = by.setdefault(b.page, [])
            if b.kind == "p":
                ls.extend(b.text.split("\n"))
            else:
                ls.extend(_row_text(r) for r in b.rows)
                ls.append("")
        return sorted(by.items())


def _row_text(r: list[str]) -> str:
    return " ".join(c.replace("\n", " ") for c in r if c)


# ====================== 文件类型识别 ======================

def sniff(path: str | Path) -> str:
    """按文件头判断真实格式：pdf | ole（.doc）| zip（.docx）| rtf | mht | html | text。"""
    head = Path(path).read_bytes()[:2048]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "ole"
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    h = head.lstrip(b"\xef\xbb\xbf \r\n\t").lower()
    if h.startswith(b"{\\rtf"):
        return "rtf"
    if h.startswith(b"mime-version") or b"multipart/related" in h[:600]:
        return "mht"
    if h.startswith((b"<html", b"<!doctype html", b"<?xml")) and (b"<html" in h or b"urn:schemas-microsoft-com:office" in h):
        return "html"
    return "text"


def is_word_file(path: str | Path) -> bool:
    kind = sniff(path)
    if kind in ("ole", "rtf", "mht", "html"):
        return True
    if kind == "zip":
        try:
            with zipfile.ZipFile(path) as z:
                return "word/document.xml" in z.namelist()
        except zipfile.BadZipFile:
            return False
    return False


# ====================== 页码分配 ======================

def _estimate_pages(blocks: list[Block]) -> None:
    lines = 0
    for b in blocks:
        b.page = lines // LINES_PER_PAGE + 1
        if b.kind == "p":
            lines += max(1, -(-len(b.text) // CHARS_PER_LINE))
        else:
            lines += sum(max(1, -(-len(" ".join(r)) // (CHARS_PER_LINE * 2))) for r in b.rows)


# ====================== .docx ======================
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_para(p, state) -> str:
    buf = []
    ppr = p.find(W + "pPr")
    pbb = ppr.find(W + "pageBreakBefore") if ppr is not None else None
    if pbb is not None and pbb.get(W + "val", "true") not in ("0", "false", "off"):
        state["hard"] += 1
    for el in p.iter():
        tag = el.tag
        if tag == W + "t":
            buf.append(el.text or "")
        elif tag == W + "tab":
            buf.append("\t")
        elif tag in (W + "br", W + "cr"):
            if el.get(W + "type") == "page":
                state["hard"] += 1
            else:
                buf.append("\n")
        elif tag == W + "lastRenderedPageBreak":
            state["rendered"] += 1
        elif tag == W + "noBreakHyphen":
            buf.append("-")
        elif tag == W + "sym":
            buf.append("□")
    return "".join(buf)


def _docx_cell_text(tc, state) -> str:
    parts = []
    for el in tc:
        if el.tag == W + "p":
            parts.append(_docx_para(el, state))
        elif el.tag == W + "tbl":                       # 嵌套表格：压平成文字
            for tr in el.iter(W + "tr"):
                parts.append(" ".join(_docx_cell_text(c, state) for c in tr.findall(W + "tc")))
        elif el.tag == W + "sdt":
            c = el.find(W + "sdtContent")
            if c is not None:
                parts.append(_docx_cell_text(c, state))
    return "\n".join(x.strip() for x in parts if x.strip())


def parse_docx_bytes(data: bytes) -> WordDoc:
    import io
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    body = root.find(W + "body")
    if body is None:
        raise ValueError("docx 缺少 w:body")
    state = {"rendered": 0, "hard": 0}
    blocks: list[tuple[Block, int, int]] = []          # (块, 块开始时已出现的 rendered 数, hard 数)

    def walk(container):
        for el in container:
            if el.tag == W + "p":
                r0, h0 = state["rendered"], state["hard"]
                t = _docx_para(el, state)
                blocks.append((Block("p", 0, t), r0, h0))
            elif el.tag == W + "tbl":
                r0, h0 = state["rendered"], state["hard"]
                rows = []
                for tr in el.findall(W + "tr"):
                    rows.append([_docx_cell_text(tc, state) for tc in tr.findall(W + "tc")])
                blocks.append((Block("table", 0, rows=rows), r0, h0))
            elif el.tag in (W + "sdt",):
                c = el.find(W + "sdtContent")
                if c is not None:
                    walk(c)
            elif el.tag in (W + "customXml", W + "ins", W + "smartTag"):
                walk(el)

    walk(body)
    out = [b for b, _, _ in blocks]
    if state["rendered"]:
        src = "rendered"
        for b, r0, _ in blocks:
            b.page = r0 + 1
    elif state["hard"]:
        src = "hard-breaks"
        for b, _, h0 in blocks:
            b.page = h0 + 1
    else:
        src = "estimated"
        _estimate_pages(out)
    # 分页标记出现在段落中间时，该段算到新页；上面用“段首已出现的标记数”计页，段内标记从下一段起生效，已足够定位
    return WordDoc(out, "docx-xml", src)


# ====================== .doc（Word 97-2003 二进制） ======================

class CFB:
    """最小复合文档（OLE2 / Compound File Binary）读取器，只读取流内容。"""
    FREE, END = 0xFFFFFFFF, 0xFFFFFFFE

    def __init__(self, data: bytes):
        if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise ValueError("不是 OLE2 复合文档")
        self.d = data
        self.ssz = 1 << struct.unpack_from("<H", data, 30)[0]
        self.mssz = 1 << struct.unpack_from("<H", data, 32)[0]
        n_fat, dir_start = struct.unpack_from("<I", data, 44)[0], struct.unpack_from("<I", data, 48)[0]
        self.cutoff = struct.unpack_from("<I", data, 56)[0]
        minifat_start, n_minifat, difat_start, n_difat = struct.unpack_from("<IIII", data, 60)
        difat = list(struct.unpack_from("<109I", data, 76))
        s, per = difat_start, self.ssz // 4
        for _ in range(n_difat):
            if s >= 0xFFFFFFFA:
                break
            vals = struct.unpack("<%dI" % per, self._sector(s))
            difat.extend(vals[:-1])
            s = vals[-1]
        self.fat: list[int] = []
        for fs in [x for x in difat if x < 0xFFFFFFFA][:n_fat]:
            self.fat.extend(struct.unpack("<%dI" % per, self._sector(fs)))
        dirdata = self._chain(dir_start)
        self.entries = []
        for off in range(0, len(dirdata) - 127, 128):
            e = dirdata[off:off + 128]
            nlen = struct.unpack_from("<H", e, 64)[0]
            name = e[:max(0, nlen - 2)].decode("utf-16-le", errors="replace")
            etype = e[66]
            start = struct.unpack_from("<I", e, 116)[0]
            size = struct.unpack_from("<Q", e, 120)[0]
            if self.ssz == 512:
                size &= 0xFFFFFFFF
            self.entries.append((name, etype, start, size))
        root = self.entries[0]
        self.ministream = self._chain(root[2])[:root[3]] if root[3] else b""
        self.minifat: list[int] = []
        if n_minifat and minifat_start < 0xFFFFFFFA:
            mf = self._chain(minifat_start)
            self.minifat = list(struct.unpack("<%dI" % (len(mf) // 4), mf))

    def _sector(self, i: int) -> bytes:
        off = (i + 1) * self.ssz
        return self.d[off:off + self.ssz]

    def _chain(self, start: int) -> bytes:
        out, s, seen = [], start, set()
        while s < 0xFFFFFFFA and s not in seen and s < len(self.fat):
            seen.add(s)
            out.append(self._sector(s))
            s = self.fat[s]
        return b"".join(out)

    def _mini_chain(self, start: int) -> bytes:
        out, s, seen = [], start, set()
        while s < 0xFFFFFFFA and s not in seen and s < len(self.minifat):
            seen.add(s)
            out.append(self.ministream[s * self.mssz:(s + 1) * self.mssz])
            s = self.minifat[s]
        return b"".join(out)

    def names(self) -> list[str]:
        return [e[0] for e in self.entries if e[1] == 2]

    def open(self, name: str) -> bytes:
        for n, t, start, size in self.entries:
            if t == 2 and n.lower() == name.lower():
                data = self._mini_chain(start) if size < self.cutoff else self._chain(start)
                return data[:size]
        raise KeyError(name)


def _sprm_size(sprm: int, gp: bytes, i: int) -> int:
    """返回操作数长度（不含 2 字节 sprm 本身）。"""
    spra = sprm >> 13
    if spra in (0, 1):
        return 1
    if spra in (2, 4, 5):
        return 2
    if spra == 3:
        return 4
    if spra == 7:
        return 3
    if sprm in (0xD608, 0xD606):                       # sprmTDefTable / sprmTDefTable10：2 字节长度
        return 2 + struct.unpack_from("<H", gp, i)[0] - 1
    if sprm == 0xC615:                                 # sprmPChgTabs
        n = gp[i]
        return 1 + (n if n != 255 else 0)
    return 1 + gp[i]


def _papx_runs(wd: bytes, tbl: bytes) -> list[tuple[int, int, bool, bool, bool]]:
    """读 PlcBtePapx → PapxFkp，返回 [(fc 起, fc 止, 是否“表格行结束”段落, 是否在表格内, 是否段前分页)]，按 fc 排序。"""
    fc_plc, lcb_plc = struct.unpack_from("<II", wd, 0x0102)
    if not lcb_plc:
        return []
    plc = tbl[fc_plc:fc_plc + lcb_plc]
    n = (lcb_plc - 4) // 8
    pns = struct.unpack_from("<%dI" % n, plc, 4 * (n + 1))
    runs = []
    for pn in pns:
        page = wd[(pn & 0x3FFFFF) * 512:(pn & 0x3FFFFF) * 512 + 512]
        if len(page) < 512:
            continue
        crun = page[511]
        rgfc = struct.unpack_from("<%dI" % (crun + 1), page, 0)
        for k in range(crun):
            boff = page[4 * (crun + 1) + 13 * k] * 2
            ttp = intbl = pbb = False
            if boff:
                cb = page[boff]
                if cb == 0:
                    size, start = 2 * page[boff + 1], boff + 2
                else:
                    size, start = 2 * cb - 1, boff + 1
                gp = page[start + 2:start + size]        # 跳过 istd
                i = 0
                while i + 2 <= len(gp):
                    sprm = struct.unpack_from("<H", gp, i)[0]
                    i += 2
                    if i >= len(gp) and (sprm >> 13) not in (0, 1):
                        break
                    sz = _sprm_size(sprm, gp, i)
                    if i < len(gp) and gp[i]:
                        if sprm in (0x2417, 0x244C):        # sprmPFTtp / sprmPFInnerTtp
                            ttp = True
                        elif sprm == 0x2416:                # sprmPFInTable
                            intbl = True
                        elif sprm == 0x6649:                # sprmPItap（表格嵌套层数 ≥1）
                            intbl = True
                        elif sprm == 0x2407:                # sprmPFPageBreakBefore（段前分页）
                            pbb = True
                    i += sz
            runs.append((rgfc[k], rgfc[k + 1], ttp, intbl, pbb))
    runs.sort()
    return runs


def parse_doc_bytes(data: bytes) -> WordDoc:
    cfb = CFB(data)
    wd = cfb.open("WordDocument")
    if struct.unpack_from("<H", wd, 0)[0] != 0xA5EC:
        raise ValueError("WordDocument 流标识不对")
    nfib = struct.unpack_from("<H", wd, 2)[0]
    if nfib < 101:
        raise ValueError(f"Word 6/95 格式（nFib={nfib}）暂不支持直读")
    flags = struct.unpack_from("<H", wd, 0x0A)[0]
    if flags & 0x0100:
        raise ValueError("文档已加密，需要密码")
    tbl = cfb.open("1Table" if flags & 0x0200 else "0Table")
    ccp_text = struct.unpack_from("<i", wd, 0x4C)[0]
    fc_clx, lcb_clx = struct.unpack_from("<II", wd, 0x01A2)
    clx = tbl[fc_clx:fc_clx + lcb_clx]
    i, plc = 0, None
    while i < len(clx):
        if clx[i] == 1:
            i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
        elif clx[i] == 2:
            lcb = struct.unpack_from("<I", clx, i + 1)[0]
            plc = clx[i + 5:i + 5 + lcb]
            break
        else:
            raise ValueError("片段表（CLX）格式异常")
    if plc is None:
        raise ValueError("找不到片段表")
    n = (len(plc) - 4) // 12
    cps = struct.unpack_from("<%di" % (n + 1), plc, 0)
    chars: list[str] = []
    fcs: list[int] = []                                # 每个字符在 WordDocument 流里的字节偏移
    for k in range(n):
        cp0, cp1 = cps[k], cps[k + 1]
        if cp0 >= ccp_text:
            break
        cp1 = min(cp1, ccp_text)
        fc = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * k + 2)[0]
        cch = cp1 - cp0
        if fc & 0x40000000:
            b0 = (fc & 0x3FFFFFFF) // 2
            s = wd[b0:b0 + cch].decode("cp1252", errors="replace")
            chars.extend(s)
            fcs.extend(range(b0, b0 + len(s)))
        else:
            s = wd[fc:fc + 2 * cch].decode("utf-16-le", errors="replace")
            chars.extend(s)
            fcs.extend(range(fc, fc + 2 * len(s), 2))
    try:
        runs = _papx_runs(wd, tbl)
    except Exception:                                  # 段落属性读不出来时退回启发式
        runs = []
    starts = [r[0] for r in runs]

    def props(pos: int) -> tuple[bool, bool, bool] | None:
        if not runs:
            return None
        j = bisect.bisect_right(starts, fcs[pos]) - 1
        return runs[j][2:5] if j >= 0 and runs[j][0] <= fcs[pos] < runs[j][1] else None

    # 每段的“段前分页”属性记在段落标记上：预先算出每个段落起点是否要换页
    break_before = set()
    prev_end = -1
    for p, ch in enumerate(chars):
        if ch in "\r\x07":
            pr = props(p)
            if pr and pr[2] and prev_end >= 0:
                break_before.add(prev_end + 1)
            prev_end = p

    # 域代码：\x13 指令 \x14 结果 \x15 → 只保留结果
    keep = [True] * len(chars)
    stack = []
    for p, ch in enumerate(chars):
        if ch == "\x13":
            stack.append([p, None])
            keep[p] = False
        elif ch == "\x14" and stack:
            stack[-1][1] = p
            keep[p] = False
        elif ch == "\x15" and stack:
            b, sep = stack.pop()
            keep[p] = False
            for q in range(b, (sep if sep is not None else p)):
                keep[q] = False
    blocks: list[Block] = []
    page, hard = 1, 0
    buf: list[str] = []
    row: list[str] = []
    rows: list[list[str]] = []
    table_page = 1

    def flush_table():
        nonlocal rows, row
        if row:
            rows.append(row)
            row = []
        if rows:
            blocks.append(Block("table", table_page, rows=rows))
            rows = []

    for p, ch in enumerate(chars):
        if p in break_before:
            hard += 1
            flush_table()
            if buf and not rows and not row:
                blocks.append(Block("p", page, "".join(buf)))
                buf = []
            page += 1
        if not keep[p]:
            continue
        if ch == "\r":
            pr = props(p)
            if pr and pr[1]:                           # 单元格内的分段：仍属于当前单元格
                buf.append("\n")
                continue
            flush_table()
            blocks.append(Block("p", page, "".join(buf)))
            buf = []
        elif ch == "\x07":
            cell = re.sub(r"[ \t]*\n[ \t]*", "\n", "".join(buf)).strip()
            buf = []
            if not rows and not row:
                table_page = page
            pr = props(p)
            re_ = pr[0] if pr else None
            if re_ is None:                            # 启发式：空段落紧跟单元格结束 → 行结束
                re_ = cell == "" and bool(row) and chars[p - 1] == "\x07"
            if re_:
                rows.append(row)
                row = []
            else:
                row.append(cell)
        elif ch == "\x0c":
            hard += 1
            flush_table()
            if buf:
                blocks.append(Block("p", page, "".join(buf)))
                buf = []
            page += 1
        elif ch == "\x0b":
            buf.append("\n")
        elif ch == "\t":
            buf.append("\t")
        elif ch == "\x1e":
            buf.append("-")
        elif ch in "\x01\x08\x1f\x02\x03\x04\x05\x06":
            continue
        elif ord(ch) < 32:
            continue
        else:
            buf.append(ch)
    flush_table()
    if buf:
        blocks.append(Block("p", page, "".join(buf)))
    src = "hard-breaks" if hard else "estimated"
    if not hard:
        _estimate_pages(blocks)
    notes = [] if runs else ["未读到段落属性，表格行按启发式切分"]
    return WordDoc(blocks, "doc-binary", src, notes)


# ====================== RTF / HTML / MHT ======================

_RTF_SKIP = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer", "headerl", "headerr", "footerl",
             "footerr", "headerf", "footerf", "listtable", "listoverridetable", "rsidtbl", "xmlnstbl", "themedata",
             "colorschememapping", "datastore", "latentstyles", "generator", "object", "fldinst", "footnote",
             "annotation", "revtbl", "pgdsctbl", "filetbl", "mmathPr", "wgrffmtfilter"}


def parse_rtf_bytes(data: bytes) -> WordDoc:
    s = data.decode("latin-1")
    m = re.search(r"\\ansicpg(\d+)", s[:5000])
    codepage = f"cp{m.group(1)}" if m else "cp1252"
    try:
        b"".decode(codepage)
    except LookupError:
        codepage = "cp1252"
    tok = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\(.)|([{}])|([^\\{}\r\n]+)|[\r\n]+", re.S)
    st = {"skip": False, "uc": 1, "drop": 0, "intbl": False, "page": 1, "hard": 0}
    stack: list[tuple[bool, int]] = []
    pending = bytearray()
    out: list[str] = []
    blocks: list[Block] = []
    cell_parts: list[str] = []
    cur_row: list[str] = []
    rows: list[list[str]] = []

    def flush_bytes():
        if pending:
            out.append(pending.decode(codepage, errors="replace"))
            pending.clear()

    def emit(t: str):
        if st["skip"] or not t:
            return
        if st["drop"]:
            k = min(st["drop"], len(t))
            t, st["drop"] = t[k:], st["drop"] - k
        flush_bytes()
        out.append(t)

    def take() -> str:
        flush_bytes()
        t = "".join(out)
        out.clear()
        return t

    def flush_table():
        nonlocal rows, cur_row
        if cur_row:
            rows.append(cur_row)
            cur_row = []
        if rows:
            blocks.append(Block("table", st["page"], rows=rows))
            rows = []

    for mt in tok.finditer(s):
        word, arg, hexv, sym, brace, text = mt.groups()
        if brace == "{":
            flush_bytes()
            stack.append((st["skip"], st["uc"]))
        elif brace == "}":
            flush_bytes()
            if stack:
                st["skip"], st["uc"] = stack.pop()
        elif sym is not None:
            if sym == "*":
                st["skip"] = True
            elif sym in "\\{}":
                emit(sym)
            elif sym == "~":
                emit(" ")
            elif sym == "_":
                emit("-")
        elif hexv is not None:
            if st["skip"]:
                continue
            if st["drop"]:
                st["drop"] -= 1
                continue
            pending.append(int(hexv, 16))
        elif word is not None:
            if word in _RTF_SKIP:
                st["skip"] = True
                continue
            if st["skip"]:
                continue
            if word == "uc":
                st["uc"] = int(arg or 1)
            elif word == "u":
                v = int(arg)
                flush_bytes()
                out.append(chr(v + 65536 if v < 0 else v))
                st["drop"] = st["uc"]
            elif word == "pard":
                st["intbl"] = False
            elif word == "intbl":
                st["intbl"] = True
            elif word in ("par", "sect"):
                t = take()
                if st["intbl"]:
                    cell_parts.append(t)
                else:
                    flush_table()
                    blocks.append(Block("p", st["page"], t))
            elif word in ("cell", "nestcell"):
                t = take()
                cur_row.append("\n".join(x.strip() for x in cell_parts + [t] if x.strip()))
                cell_parts.clear()
            elif word in ("row", "nestrow"):
                take()
                rows.append(cur_row)
                cur_row = []
            elif word == "line":
                emit("\n")
            elif word == "tab":
                emit("\t")
            elif word == "page":
                t = take()
                if t:
                    blocks.append(Block("p", st["page"], t))
                st["page"] += 1
                st["hard"] += 1
            elif word in ("emdash", "endash"):
                emit("—" if word == "emdash" else "–")
            elif word in ("lquote", "rquote"):
                emit("‘" if word == "lquote" else "’")
            elif word in ("ldblquote", "rdblquote"):
                emit("“" if word == "ldblquote" else "”")
            elif word == "bullet":
                emit("•")
        elif text is not None:
            emit(text)
    t = take()
    flush_table()
    if t.strip():
        blocks.append(Block("p", st["page"], t))
    src = "hard-breaks" if st["hard"] else "estimated"
    if not st["hard"]:
        _estimate_pages(blocks)
    return WordDoc(blocks, "rtf", src)


class _HTML(html.parser.HTMLParser):
    BLOCK = {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "table", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[Block] = []
        self.buf: list[str] = []
        self.skip = 0
        self.tables: list[list[list[str]]] = []
        self.cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        elif tag == "table":
            self._flush()
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.tables[-1].append([])
        elif tag in ("td", "th") and self.tables:
            self.cell = []
        elif tag == "br":
            (self.cell if self.cell is not None else self.buf).append("\u2028")
        elif tag in self.BLOCK and self.cell is None:
            self._flush()
        elif tag == "p" and self.cell is not None and "".join(self.cell).strip():
            self.cell.append("\u2028")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("td", "th") and self.tables and self.cell is not None:
            if not self.tables[-1]:
                self.tables[-1].append([])
            cell = re.sub(r"[ \t\r\n\xa0]+", " ", "".join(self.cell))
            self.tables[-1][-1].append("\n".join(x.strip() for x in cell.split("\u2028") if x.strip()))
            self.cell = None
        elif tag == "table" and self.tables:
            rows = [r for r in self.tables.pop() if r]
            if rows:
                self.blocks.append(Block("table", 1, rows=rows))
        elif tag in self.BLOCK and self.cell is None:
            self._flush()

    def handle_data(self, d):
        if self.skip:
            return
        d = re.sub(r"(?<=[^\x00-\x7f])[ \t\r]*\n\s*(?=[^\x00-\x7f])", "", d)   # 源码折行：汉字之间直接相连
        d = re.sub(r"\s*\n\s*", " ", d)
        (self.cell if self.cell is not None else self.buf).append(d)

    def _flush(self):
        t = re.sub(r"[ \t\r\f\v]+", " ", "".join(self.buf).replace("\xa0", " ")).strip()
        t = re.sub(r"(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])", "", t)      # 跨标签的源码折行
        self.buf = []
        for line in t.split("\u2028"):
            if line.strip():
                self.blocks.append(Block("p", 1, line.strip()))


def parse_html_text(text: str) -> WordDoc:
    p = _HTML()
    p.feed(text)
    p._flush()
    _estimate_pages(p.blocks)
    return WordDoc(p.blocks, "html", "estimated")


def _decode_html_bytes(data: bytes) -> str:
    m = re.search(rb"charset=[\"']?([A-Za-z0-9_\-]+)", data[:4000])
    enc = m.group(1).decode() if m else "utf-8"
    try:
        return data.decode(enc, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def parse_mht_bytes(data: bytes) -> WordDoc:
    import email
    msg = email.message_from_bytes(data)
    for part in msg.walk():
        if part.get_content_type() == "text/html":
            payload = part.get_payload(decode=True) or b""
            cs = part.get_content_charset() or "utf-8"
            try:
                return parse_html_text(payload.decode(cs, errors="replace"))
            except LookupError:
                return parse_html_text(payload.decode("utf-8", errors="replace"))
    raise ValueError("MHT 中找不到 HTML 正文")


# ====================== 外部程序兜底 ======================

def _convert_with_office(path: Path, prog_id: str, td: Path) -> Path | None:
    if not sys.platform.startswith("win"):
        return None
    dst = td / "converted.docx"
    ps = (
        "$ErrorActionPreference='Stop';"
        f"$app=New-Object -ComObject {prog_id};"
        "try{$app.Visible=$false}catch{};try{$app.DisplayAlerts=0}catch{};"
        f"$doc=$app.Documents.Open('{str(path)}',$false,$true);"
        f"try{{$doc.SaveAs2('{str(dst)}',12)}}catch{{$doc.SaveAs('{str(dst)}',12)}};"
        "$doc.Close($false);$app.Quit()"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       check=True, capture_output=True, timeout=180)
    except (OSError, subprocess.SubprocessError):
        return None
    return dst if dst.exists() else None


def _soffice() -> str | None:
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if exe:
        return exe
    for p in (r"C:\Program Files\LibreOffice\program\soffice.exe", r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
              "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if os.path.exists(p):
            return p
    return None


def _convert_with_libreoffice(path: Path, td: Path) -> Path | None:
    exe = _soffice()
    if not exe:
        return None
    src = td / ("in" + (path.suffix or ".doc"))
    src.write_bytes(path.read_bytes())
    try:
        subprocess.run([exe, "--headless", "--convert-to", "docx", "--outdir", str(td), str(src)],
                       check=True, capture_output=True, timeout=180)
    except (OSError, subprocess.SubprocessError):
        return None
    out = td / "in.docx"
    return out if out.exists() else None


# ====================== 入口 ======================

def _looks_ok(doc: WordDoc) -> bool:
    t = doc.text()
    if len(t.strip()) < 10:
        return False
    bad = sum(1 for ch in t if ch == "\ufffd")
    return bad / max(1, len(t)) < 0.02


def read_word(path: str | Path, allow_external: bool = True) -> WordDoc:
    """读取 Word 类文档。先用纯 Python 直读；失败或结果明显异常时，才尝试本机 Word / WPS / LibreOffice。"""
    path = Path(path)
    data = path.read_bytes()
    kind = sniff(path)
    errors = []
    parsers = {"ole": parse_doc_bytes, "zip": parse_docx_bytes, "rtf": parse_rtf_bytes, "mht": parse_mht_bytes,
               "html": lambda b: parse_html_text(_decode_html_bytes(b))}
    if kind in parsers:
        try:
            doc = parsers[kind](data)
            if _looks_ok(doc):
                return doc
            errors.append(f"纯 Python 直读结果异常（{kind}）")
        except Exception as e:  # noqa: BLE001
            errors.append(f"纯 Python 直读失败（{kind}）：{e}")
    else:
        errors.append(f"无法识别的文件格式（{kind}）")
    if allow_external:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            for name, fn in (("word-com", lambda: _convert_with_office(path.resolve(), "Word.Application", tdp)),
                             ("wps-com", lambda: _convert_with_office(path.resolve(), "KWps.Application", tdp)),
                             ("libreoffice", lambda: _convert_with_libreoffice(path, tdp))):
                try:
                    out = fn()
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{name}：{e}")
                    continue
                if out:
                    doc = parse_docx_bytes(out.read_bytes())
                    doc.method = name
                    doc.notes = errors
                    return doc
    raise RuntimeError("读取 Word 文档失败：" + "；".join(errors))


def read_any_text(path: str | Path) -> str:
    """Word 类文件返回纯文本（表格每个单元格一行）；其他文件按 UTF-8（失败再试 GBK）读取。"""
    path = Path(path)
    if is_word_file(path):
        return read_word(path).text()
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")
