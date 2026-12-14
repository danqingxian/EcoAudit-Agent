"""PDF extraction regressions use fabricated marks and no company/project fixtures."""

import hashlib

import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from ecoaudit.parser.assets import add_struct_tables, build_index
from ecoaudit.parser.loader import read_report


def _overlay(canvas, label):
    canvas.saveState()
    canvas.setFont("Helvetica", 26)
    for y in (10, 180):
        canvas.saveState()
        canvas.translate(5, y)
        canvas.rotate(42)
        canvas.drawString(0, 0, label)
        canvas.restoreState()
    canvas.restoreState()


def _hidden(canvas, value, x=10, y=180):
    text = canvas.beginText(x, y)
    text.setFont("Helvetica", 12)
    text.setTextRenderMode(3)
    text.textLine(value)
    text.setTextRenderMode(0)
    canvas.drawText(text)


def _grid(canvas):
    canvas.grid([5, 120, 235], [150, 170, 200])
    canvas.drawString(10, 180, "sample")
    canvas.drawString(125, 180, "kg")
    canvas.drawString(10, 155, "unit")
    canvas.drawString(125, 155, "12")


def test_watermark_is_removed_before_native_cell_reading_and_not_used_for_identity(tmp_path):
    path = tmp_path / "generic.pdf"
    canvas = Canvas(str(path), pagesize=(260, 320))
    for i in range(2):
        _overlay(canvas, "DIAGONAL-STAMP")
        if i == 1:
            _grid(canvas)
        canvas.showPage()
    canvas.save()
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    index, tables, routing = read_report(path, "R", uploaded=True)
    assert index.source_sha256 == before and not index.page_assets(1)
    assert routing["pdf_layers"] == {"diagonal": [1, 2]}
    assert [r.text for r in index.assets if r.kind == "ROW"] == ["sample kg", "unit 12"]
    assert all(a.page == 2 and len(a.bbox) == 4 for a in index.assets)
    native = build_index(path, "R")
    assert add_struct_tables(native, path) == tables


@pytest.mark.parametrize("labels", [("PANEL-ONE-AB",), ("PANEL-ONE-AB", "PANEL-TWO-CD")])
def test_oneoff_or_different_inclined_labels_are_not_discarded(tmp_path, labels):
    path = tmp_path / "labels.pdf"
    canvas = Canvas(str(path), pagesize=(260, 320))
    for label in labels:
        _overlay(canvas, label)
        canvas.showPage()
    canvas.save()
    index, _, routing = read_report(path, "X")
    assert all(index.page_assets(p) for p in range(1, len(labels) + 1))
    assert "pdf_layers" not in routing


def test_visible_table_wins_over_invisible_searchable_duplicates(tmp_path):
    path = tmp_path / "mixed.pdf"
    canvas = Canvas(str(path), pagesize=(260, 320))
    _grid(canvas)
    _hidden(canvas, "999", 125, 155)
    _hidden(canvas, "UNTRUSTED")
    canvas.showPage()
    canvas.save()
    index, _, routing = read_report(path, "X")
    assert routing["pdf_layers"] == {"hidden": [1]}
    assert all("999" not in a.text and "UNTRUSTED" not in a.text for a in index.assets)
    assert [a.text for a in index.assets if a.kind == "ROW"] == ["sample kg", "unit 12"]


def test_embedded_search_text_is_ocr_only_when_there_is_a_scanned_page(tmp_path):
    path = tmp_path / "scan.pdf"
    canvas = Canvas(str(path), pagesize=(260, 320))
    canvas.drawImage(ImageReader(Image.new("RGB", (64, 72), "white")), 0, 0, 260, 320)
    _hidden(canvas, "SEARCH-LAYER")
    canvas.showPage()
    _hidden(canvas, "GHOST")
    canvas.showPage()
    canvas.save()
    index, _, routing = read_report(path, "X")
    assert routing["pdf_layers"] == {"ocr": [1], "hidden": [2]}
    assert not index.page_assets(2)
    assert {a.text for a in index.assets} == {"SEARCH-LAYER"}
    assert all("_OCR_" in a.asset_id and a.kind == "TXT" for a in index.assets)
    assert routing["notes"]
