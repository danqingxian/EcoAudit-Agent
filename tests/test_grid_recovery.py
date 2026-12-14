"""Physical grid recovery, independent of industry, page and report wording."""

from copy import deepcopy

import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.grid_recovery import recover
from ecoaudit.parser.loader import read_report


def _table(c, left=False, right=False):
    # Width 240. Shared left label across two rows. Right-hand subtotal
    # has a two-column heading above it. No numeric table identifier.
    c.setFont("Helvetica", 9)
    c.drawString(42, 249, "Unit inspection")
    for y in (240, 215, 165):
        c.line(10, y, 250, y)
    c.line(70, 190, 250, 190)
    for x in (70, 130):
        c.line(x, 165, x, 240)
    c.line(190, 165, 190, 215)
    if left:
        c.line(10, 165, 10, 240)
    if right:
        c.line(250, 165, 250, 240)
    for x, y, s in [
        (15, 221, "Item"),
        (75, 221, "Class"),
        (135, 221, "Results"),
        (15, 198, "Recy"),
        (15, 183, "cled"),
        (78, 197, "AA"),
        (135, 197, "0.4"),
        (197, 197, "0.5"),
        (78, 172, "BB"),
        (135, 172, "0.7"),
        (197, 172, "0.8"),
    ]:
        c.drawString(x, y, s)


def _make(tmp_path, draw):
    path = tmp_path / "sample.pdf"
    c = Canvas(str(path), pagesize=(270, 300))
    draw(c)
    c.showPage()
    c.save()
    return path, read_report(path, "T", uploaded=True)[0]


def _grid(index):
    return [a for a in index.assets if a.kind == "GRID"]


@pytest.mark.parametrize("left,right", [(False, False), (True, False), (False, True), (True, True)])
def test_margins_and_merges(tmp_path, left, right):
    path, index = _make(tmp_path, lambda c: _table(c, left, right))
    before = deepcopy(index.assets)
    stats = recover(index, path)
    assert index.assets[: len(before)] == before
    assert (stats["cells"], stats["tables"]) == (10, 1)
    assert stats["recovered_columns"] == 2 - left - right
    assert stats["gap_pages"] == ([] if left and right else [1])
    cells = {(a.row, a.col): a for a in _grid(index)}
    assert all(a.table == "grid1-1" and a.table_title == "Unit inspection" for a in cells.values())
    assert (3, 1) not in cells and (1, 4) not in cells
    assert cells[2, 1].text == "Recycled"
    assert cells[2, 1].bbox == pytest.approx([10, 85, 70, 135])
    assert cells[1, 3].bbox == pytest.approx([130, 60, 250, 85])
    assert cells[2, 4].text == "0.5"
    assert cells[3, 4].text == "0.8"
    assert all(index.get(c.asset_id) is c for c in cells.values())
    index.to_json(tmp_path / "index.json")
    loaded = AssetIndex.from_json(tmp_path / "index.json")
    assert recover(loaded, path) == stats
    assert loaded.assets == index.assets


def test_no_bridging_between_physical_tables_or_pages(tmp_path):
    def draw(c):
        for pn in (1, 2):
            if pn == 2:
                c.showPage()
            for shift in (0, -115):
                c.saveState()
                c.translate(0, shift)
                _table(c)
                c.restoreState()

    path, idx = _make(tmp_path, draw)
    outcome = recover(idx, path)
    assert [d["table"] for d in outcome["details"]] == ["grid1-1", "grid1-2", "grid2-1", "grid2-2"]
    assert len({a.asset_id for a in _grid(idx)}) == 40
    assert [a.text for a in _grid(idx) if a.col == 4] == ["0.5", "0.8"] * 4


def _hidden(c, mode=3):
    text = c.beginText(200, 175)
    text.setTextRenderMode(mode)
    text.textLine("987")
    text.setTextRenderMode(0)
    c.drawText(text)


def test_no_hidden_digits_ocr_or_false_page_completion(tmp_path):
    def draw(c):
        _table(c)
        _hidden(c)
        c.showPage()
        c.drawImage(ImageReader(Image.new("RGB", (80, 100), "white")), 0, 0, 270, 300)
        c.grid([10, 70, 130, 190, 250], [165, 190, 215, 240])
        _hidden(c)
        c.showPage()
        c.drawString(40, 275, "Partially marked page")
        for y in (110, 135, 160):
            c.line(50, y, 160, y)

    path, idx = _make(tmp_path, draw)
    outcome = recover(idx, path)
    assert outcome["image_pages"] == [2]
    assert outcome["hidden_pages"] == [1, 2]
    assert outcome["unrecognized_pages"] == [2, 3]
    assert outcome["no_text_pages"] == [2]
    assert _grid(idx)
    assert all(a.page == 1 and "987" not in a.text for a in _grid(idx))


def test_no_identity_swap_or_partial_commit(tmp_path, monkeypatch):
    path, index = _make(tmp_path, _table)
    before = deepcopy(index.assets)
    monkeypatch.setattr("ecoaudit.parser.grid_recovery.fingerprint", lambda _: "mismatch")
    with pytest.raises(ValueError, match="指纹"):
        recover(index, path)
    calls = iter([index.source_sha256, "changed"])
    monkeypatch.setattr("ecoaudit.parser.grid_recovery.fingerprint", lambda _: next(calls))
    with pytest.raises(ValueError, match="变化"):
        recover(index, path)
    assert index.assets == before


def test_conflicting_existing_grid_is_never_overwritten(tmp_path):
    path, index = _make(tmp_path, _table)
    recover(index, path)
    _grid(index)[0].text = "mislabelled"
    before = deepcopy(index.assets)
    with pytest.raises(ValueError, match="冲突"):
        recover(index, path)
    assert index.assets == before


@pytest.mark.parametrize("wrapped,mode", [(False, 7), (True, 3), (True, 7)])
def test_form_and_clipping_modes_never_supply_printed_digits(tmp_path, wrapped, mode):
    def draw(c):
        _table(c)
        if wrapped:
            c.beginForm("nested")
        _hidden(c, mode)
        if wrapped:
            c.endForm()
            c.doForm("nested")

    path, index = _make(tmp_path, draw)
    assert recover(index, path)["hidden_pages"] == [1]
    assert [a.text for a in _grid(index) if a.col == 4] == ["0.5", "0.8"]
