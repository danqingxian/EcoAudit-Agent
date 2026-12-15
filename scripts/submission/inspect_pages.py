"""Check manuscripts and render exported pages for visual review. No network access."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile

from docx import Document
from pypdf import PdfReader
import pypdfium2 as pdfium

from design import pages as design
from platform_content import pages as platform
from cases import pages as examples, release

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "out" / "stage5"
SOURCES = [("环评智核开发设计文档", design),
           ("Nexent平台上智能体整体设计思路及详细说明", platform + examples)]


def ensure(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate(num, name, pages, dpi):
    src = ROOT / "deliverables" / name
    docx = src.with_suffix(".docx")
    pdf = src.with_suffix(".pdf")
    destination = OUT / f"preview{num}"
    destination.mkdir(exist_ok=True, parents=True)
    doc = Document(docx)
    paragraphs = [p for p in doc.paragraphs if not p.text.startswith("图 ")]
    cells = [p for t in doc.tables for row in t.rows for c in row.cells for p in c.paragraphs]
    result = dict(title=name, tables=len(doc.tables), docx=digest(docx.read_bytes()),
                  pdf=digest(pdf.read_bytes()))
    for key, group, size in (("text_min_pt", paragraphs, 11), ("table_min_pt", cells, 10)):
        runs = [r for p in group for r in p.runs if r.text.strip()]
        ensure(runs and all(r.font.size and r.font.size.pt >= size for r in runs), key)
        result[key] = min(r.font.size.pt for r in runs)

    with ZipFile(docx) as z:
        ensure(not z.testzip(), "Word 容器校验失败")
        result["emf"] = sum(f.endswith(".emf") for f in z.namelist())
        images = {digest(z.read(f)) for f in z.namelist() if f.startswith("word/media/")}
    capture_index = json.loads(Path(__file__).with_name("screens.json").read_bytes())
    by_key = {Path(x['file']).stem: x["sha256"] for x in capture_index}
    figures = [block[1] for _, _, body in pages for block in body
               if isinstance(block, tuple) and block[0] == "fig"]
    shots = [key for key in figures if key in by_key]
    ensure(all(by_key[key] in images for key in shots), "截图与原始字节不符")
    ensure(result["emf"] == 1 + len(figures) - len(shots), "矢量图数量不符")
    result["screenshots"] = shots

    reader = PdfReader(pdf)
    result["pages"] = len(reader.pages)
    ensure(len(reader.pages) == len(pages)+2, "章节分页异常")
    expected = [k for k, (n, *_) in enumerate(pages, 3) if k == 3 or pages[k-4][0] != n]
    ids = {p.indirect_reference.idnum: i for i,p in enumerate(reader.pages,1)}
    links = [ids[obj.get_object()["/Dest"][0].idnum] for obj in reader.pages[1]["/Annots"]]
    ensure(links == expected, f"目录跳转异常 {links} vs {expected}")
    result["chapter_starts"] = expected
    outlines = [(x.title,reader.get_destination_page_number(x)+1)
                for x in reader.outline if hasattr(x, "title")]
    ensure(outlines == [("目录",2)] + [(row[1], i) for i,row in enumerate(pages,3)],
           "PDF 标题书签与正文页码不一致")
    compact = []
    with pdfium.PdfDocument(pdf) as pdfdoc:
        for i,page in enumerate(pdfdoc,1):
            text = page.get_textpage()
            s = re.sub(r"\s+", "", text.get_text_bounded())
            text.close()
            ensure(not any(v in s for v in ("**",chr(96)*3,"\\frac","\\(","$$","�","□")), f"第{i}页标记残留")
            if i >= 3:
                ensure(re.sub(r"\s+", "", pages[i-3][1]) in s, f"第{i}页未找到标题")
            compact.append(s)
            if dpi:
                bitmap = page.render(scale=dpi/72)
                bitmap.to_pil().save(destination / f"page-{i}.png")
                bitmap.close()
            page.close()
    if num == 2:
        kb = json.loads((ROOT / "nexent_config/park_release/knowledge.json").read_bytes())["files"]
        fingerprints = [x["sha256"] for x in kb.values()] + list(release["sha256"].values())
        ensure(len(fingerprints) == 19 and all(h in "".join(compact) for h in fingerprints),
               "PDF 缺少语料或团队指纹")
        result["sha256_verified"] = len(fingerprints)
    print(name, result["pages"], "页，目录", links, "表格", len(doc.tables), "截图", len(shots))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dpi",type=int,default=120,help="0 表示仅验证，不渲染")
    args = parser.parse_args()
    results = [validate(i, *source, args.dpi) for i,source in enumerate(SOURCES,1)]
    (OUT / "layout.json").write_text(json.dumps(results,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
