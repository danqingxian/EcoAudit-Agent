"""跨格式回归。常规测试只用临时生成的微型文档，完整 PDF 验收通过 HN_PDF 指定。"""
import json
import os
from pathlib import Path
from zipfile import ZipFile

import pypdfium2 as pdfium
import pytest

from ecoaudit.cli import audit_file, check_report
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.parser.loader import add_logical_rows, chapter_view, pdf_routing

HEAD = ["序号", "名称", "种类", "代码", "产生量（t/a）"]
DATA = ["2", "废润滑油", "危险废物", "HW08 900-217-08", "2"]
TITLE = "表2.6-1 固体废物"
BODY = "项目废润滑油每年产生1000千克。"


def _write_docx(path):
    def para(value):
        return f"<w:p><w:r><w:t>{value}</w:t></w:r></w:p>"

    def row(fields):
        return "<w:tr>" + "".join(f"<w:tc>{para(x)}</w:tc>" for x in fields) + "</w:tr>"

    doc = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f"<w:body>{para(BODY)}{para(TITLE)}<w:tbl>{row(HEAD)}{row(DATA)}</w:tbl></w:body></w:document>")
    with ZipFile(path, "w") as f:
        f.writestr("word/document.xml", doc)


def test_docx_and_text_same_quantity_conflict(tmp_path):
    txt = tmp_path / "test.txt"
    txt.write_text("\n".join([BODY, TITLE, " ".join(HEAD), " ".join(DATA)]), encoding="utf-8")
    word = tmp_path / "different.docx"
    _write_docx(word)
    findings = []
    for path in (txt, word):
        result = audit_file(str(path), path.stem, tmp_path, use_llm=False)
        assert result["meta"]["coverage"]["status"] == "partial"
        assert "error" not in result["root_cause"]
        f = next(x for x in result["findings"] if "固废产生量" in x["category"])
        assert "1 t/a" in f["conclusion"] and "2 t/a" in f["conclusion"]
        assert {e["page"] for e in f["traceable_evidence"]} == {1}
        findings.append(f["conclusion"])
    assert findings[0] == findings[1]


def test_continued_pdf_table_preserves_physical_page_and_bbox():
    idx = AssetIndex("A", "input.pdf", 3)
    idx.add(Asset("A_P001_TXT_L001", 1, "TXT", BODY, [20, 100, 300, 110]))
    idx.add(Asset("A_P002_TBL2.6-1_CAP", 2, "TBL", TITLE, [20, 705, 300, 715], "2.6-1", "固体废物", 0))
    rows = []
    for i, fields in enumerate((HEAD, DATA), start=1):
        cells = []
        y = 720 if i == 1 else 60
        for col, value in enumerate(fields, start=1):
            a = Asset(f"A_P{i+1:03d}_TBL2.6-1_R{i:02d}C{col}", i+1, "CELL", value,
                      [col*70, y, (col+1)*70, y+20], "2.6-1", None, i, col)
            idx.add(a)
            cells.append(a)
        rows.append(cells)
    tables = {"2.6-1": rows}
    add_logical_rows(idx, tables)
    assert len([a for a in chapter_view(idx).assets if a.table == "2.6-1"]) == 3
    _, _, findings, blocked, _, _ = check_report(idx, tables, pdf_routing(idx), "A")
    assert not blocked
    f = next(x for x in findings if "固废产生量" in x["category"])
    assert {e["page"] for e in f["traceable_evidence"]} == {1, 3}
    assert idx.get(f["traceable_evidence"][-1]["asset_id"]).bbox == [70, 60, 420, 80]


def test_blank_pdf_never_passes(tmp_path):
    path = tmp_path / "empty.pdf"
    doc = pdfium.PdfDocument.new()
    doc.new_page(200, 300).close()
    doc.save(str(path))
    doc.close()
    result = audit_file(str(path), "EMPTY", tmp_path, use_llm=False)
    cov = result["meta"]["coverage"]
    assert cov["status"] == "no_text" and cov["unreadable_pages"] == [1]
    assert "OCR" in cov["message"] and not result["passed_checks"]
    assert json.loads(Path(result["files"]["findings_json"]).read_text("utf-8"))["meta"]["coverage"] == cov


def test_unmatched_document_explicitly_reports_insufficient_evidence(tmp_path):
    path = tmp_path / "short.txt"
    path.write_text("工程名称：测试项目\n暂无设备资料。", encoding="utf-8")
    r = audit_file(str(path), "SHORT", tmp_path, use_llm=False)
    assert r["meta"]["coverage"]["status"] == "insufficient"
    assert not r["findings"] and not r["passed_checks"]
    assert "不能据此" in Path(r["files"]["summary_md"]).read_text("utf-8")


def test_repeated_captions_keep_distinct_citations():
    idx = AssetIndex("A", "input.pdf", 1)
    for i in (1, 2):
        idx.add(Asset("A_P001_TBL3.2-1_CAP", 1, "TBL", f"标题{i}", [], "3.2-1"))
    assert len({a.asset_id for a in idx.assets}) == 2
    assert all(a.asset_id.endswith("_CAP") and idx.get(a.asset_id) is a for a in idx.assets)


@pytest.mark.skipif(not os.environ.get("HN_PDF"), reason="可用 HN_PDF 指定淮南原始 PDF")
def test_real_long_pdf_keeps_chapter_evidence(tmp_path):
    r = audit_file(os.environ["HN_PDF"], "CHECK", tmp_path, use_llm=False)
    assert r["meta"]["pages"] == 266 and r["routing"]["source"]["page_source"] == "physical"
    f = next(x for x in r["findings"] if "固废产生量" in x["category"])
    assert "废润滑油正文为 1 t/a" in f["conclusion"] and "2 t/a" in f["conclusion"]
    assert {e["page"] for e in f["traceable_evidence"]} == {135, 137}
    assert len(f["evidence_images"]) == 2 and all(Path(x).is_file() for x in f["evidence_images"])
    assert "error" not in r["root_cause"] and not r["blocked"]
