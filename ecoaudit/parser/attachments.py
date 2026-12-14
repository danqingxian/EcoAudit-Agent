"""Local image and XLSX indexing for evidence intake. No Office process or formula execution."""
from __future__ import annotations

import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .assets import Asset, AssetIndex

IMAGES = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}
MIB = 1024 * 1024


def _safe_xml(book, name):
    raw = book.read(name)
    if b"<!DOCTYPE" in raw.replace(b"\0", b""):
        raise ValueError("不接受外部文档声明。")
    return raw


def check_office(path):
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if (
            len(entries) > 3000
            or len(set(archive.namelist())) != len(entries)
            or sum(e.file_size for e in entries) > 200 * MIB
            or any(e.file_size > 20 * MIB and e.filename.endswith(".xml") for e in entries)
            or any(e.filename.lower().endswith("vbaproject.bin") for e in entries)
        ):
            raise ValueError("Office 文件过大、结构异常或含宏。")
        if path.suffix.lower() == ".docx":
            _safe_xml(archive, "word/document.xml")


def _xml(book, name):
    root = ET.fromstring(_safe_xml(book, name))
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    return root


def _string(element):
    return "".join(t.text or "" for t in element.iter("t"))


def _number(letters):
    col = 0
    for char in letters:
        col = col * 26 + ord(char) - 64
    return col


def workbook_index(path, code):
    """Expose sparse sheet positions as explicit coordinates, never as physical PDF pages."""
    check_office(path)
    with ZipFile(path) as book:
        refs = _xml(book, "xl/_rels/workbook.xml.rels")
        targets = {r.attrib["Id"]: r.attrib["Target"] for r in refs
                   if r.get("TargetMode") != "External" and r.get("Type", "").endswith("/worksheet")}
        shared = []
        if "xl/sharedStrings.xml" in book.namelist():
            shared = [_string(s) for s in _xml(book, "xl/sharedStrings.xml").findall("si")]
        sheets = _xml(book, "xl/workbook.xml").findall("sheets/sheet")
        if not 1 <= len(sheets) <= 100:
            raise ValueError("请将工作簿拆分成 1 至 100 个工作表。")
        index = AssetIndex(code, path.name, len(sheets))
        notes = ["页序对应原工作表顺序。日期、百分比等格式保留底层原值，使用前核对单元格显示。"]
        titles = {}
        grid_size = 0
        total_text = 0
        for page, sheet in enumerate(sheets, 1):
            title = sheet.attrib["name"]
            titles[page] = title
            rid = next(v for k, v in sheet.attrib.items() if k.endswith("}id"))
            if sheet.get("state", "visible") != "visible" or rid not in targets:
                notes.append(f"第 {page} 个工作表隐藏或非数据页，未纳入核查。")
                continue
            member = posixpath.normpath(posixpath.join("xl", targets[rid])).lstrip("/")
            if not member.startswith("xl/worksheets/") or not member.endswith(".xml"):
                raise ValueError("工作表路径异常。")
            data = _xml(book, member)
            table = f"X{page}"
            base = f"{code}_P{page:03d}_TBL{table}"
            if any(c.get("hidden") in {"1","true"} for c in data.findall("cols/col")):
                notes.append(f"第 {page} 个工作表有隐藏列，需在原表中确认可见范围。")
            seen = set()
            for row in data.iterfind("sheetData/row"):
                cells = []
                number = int(row.attrib["r"])
                incomplete = False
                if row.get("hidden") in {"1", "true"}:
                    if "隐藏行未纳入核查。" not in notes:
                        notes.append("隐藏行未纳入核查。")
                    continue
                for cell in row.findall("c"):
                    ref = cell.attrib["r"]
                    match = re.fullmatch(r"([A-Z]{1,3})([1-9]\d{0,6})", ref)
                    if not match or int(match[2]) != number or ref in seen:
                        raise ValueError("工作表行列标记异常。")
                    seen.add(ref)
                    col = _number(match[1])
                    if col > 16384 or number > 1048576 or len(index.assets) >= 100000:
                        raise ValueError("工作簿超过单次读取范围，请按项目拆分。")
                    value = cell.findtext("v", "")
                    kind = cell.get("t", "n")
                    formula = cell.find("f")
                    key = f"{base}_R{number:02d}C{col:02d}"
                    if formula is not None or kind == "e":
                        # Don't pass cached values (which can be stale) into the numerical ledger.
                        incomplete = True
                        label = "公式和错误单元格仅存档，缓存值未纳入核算。"
                        if label not in notes:
                            notes.append(label)
                        if formula is not None:
                            index.add(Asset(key+"_F", page, "FORMULA", formula.text or "", [],
                                            table, title, number, col))
                        if value:
                            index.add(Asset(key+"_V", page, "CACHE", value, [], table, title, number, col))
                        continue
                    if kind == "inlineStr":
                        value = _string(cell)
                    elif kind == "s":
                        if not value.isdigit():
                            raise ValueError("共享字符串索引无效。")
                        value = shared[int(value)]
                    if not value.strip():
                        continue
                    total_text += len(value)
                    if total_text > 10_000_000:
                        raise ValueError("工作簿内容过长，请按项目拆分。")
                    asset = Asset(key, page, "CELL", value, [], table, title, number, col)
                    index.add(asset)
                    cells.append(asset)
                if cells:
                    cells.sort(key=lambda a: a.col)
                    # _word_tables builds rectangular rows. Bound sparse data before expansion.
                    grid_size += cells[-1].col
                    if grid_size > 1_000_000:
                        raise ValueError("工作簿过宽，请按项目拆分。")
                    if incomplete:
                        continue
                    text = " ".join(a.text for a in cells)
                    index.add(Asset(f"{base}_ROW{number:02d}", page, "TXT" if len(cells)==1 else "ROW",
                                    text, [], table, title, number))
        return index, {"sheets": titles, "notes": notes}


def _recognize(image):
    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1, det_limit_side_len=1280)
    return engine(image)[0]


def image_index(path, code):
    from PIL import Image, ImageOps

    index = AssetIndex(code, path.name, 1)
    with Image.open(path, formats=[IMAGES[path.suffix.lower()]]) as original:
        if original.width * original.height > 30000000 or getattr(original, "n_frames", 1) != 1:
            raise ValueError("请拆分或缩小图片。")
        image = ImageOps.exif_transpose(original).convert("RGB")
        try:
            rows = _recognize(image)
        except Exception:
            return index, {"notes": ["已保存图片，文字识别未完成，请对照原件。"]}
    for n, (points, text, _score) in enumerate(rows or [], 1):
        xs, ys = zip(*points)
        bbox = [float(v) for v in (min(xs), min(ys), max(xs), max(ys))]
        index.add(Asset(f"{code}_P001_OCR_L{n:03d}", 1, "TXT", text, bbox))
    note = "图中文字为 OCR 转录，数字请对照原图核实。" if index.assets else "图片未识别到文字，请人工核对。"
    return index, {"notes": [note]}
