"""Synthetic rotated overlays, never tied to a company, text, or page."""

from reportlab.pdfgen.canvas import Canvas
import pytest
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.grid_recovery import recover


def _draw(c, text, x, y, angle=45):
    c.saveState()
    c.translate(x, y)
    c.rotate(angle)
    c.setFont("Helvetica", 16)
    c.drawString(0, 0, text)
    c.restoreState()


def _make(path, pages):
    c = Canvas(str(path), pagesize=(320, 440))
    for items in pages:
        c.grid([20, 120, 230, 300], [20, 120, 230, 420])
        c.drawString(24, 44, "4.25")
        c.drawString(130, 139, "ORD")
        # A tilted label in the same font and orientation is not the overlay.
        _draw(c, "Tag", 240, 165)
        for text, pos, angle in items:
            _draw(c, text, *pos, angle)
        c.showPage()
    c.save()
    idx = AssetIndex("rot", path.name, len(pages))
    stats = recover(idx, path)
    return stats, [a.text for a in idx.assets]


def _placements(text, angle=45, dx=0):
    return [(text, (x + dx, y), angle) for x, y in [(23, 44), (130, 136), (230, 313), (138, 335)]]


@pytest.mark.parametrize("mark", ["QxZ", "Data1", "Note"])
@pytest.mark.parametrize("angle", [34, 45, 56])
def test_short_repeated_tiling_only(tmp_path, mark, angle):
    pages = [_placements(mark, angle)] * 2
    data, txt = _make(tmp_path / "x.pdf", pages)
    _, expected = _make(tmp_path / "original.pdf", [[], []])
    assert data["stamp_glyphs"] == {"1": 4 * len(mark), "2": 4 * len(mark)}
    assert txt == expected
    assert txt.count("4.25") == 2
    assert txt.count("ORD") == 2


@pytest.mark.parametrize(
    "pages",
    [
        [_placements("One")],
        [_placements("One"), _placements("Two")],
        [_placements("Same"), _placements("Same", dx=19)],
        [_placements("1234")] * 2,
        [_placements("Word", 0)] * 2,
        [_placements("XYZ")[:2]] * 2,
        [[("XYZ", (x, 34), 45) for x in (24, 130, 235)]] * 2,
    ],
)
def test_ordinary_labels_and_single_page_data_preserved(tmp_path, pages):
    data, txt = _make(tmp_path / "sample.pdf", pages)
    assert not data["stamp_glyphs"]
    assert txt


def test_changed_placement_on_later_page_is_not_an_approved_layer(tmp_path):
    unchanged = _placements("ABC")
    shifted = _placements("ABC", dx=22)
    data, _ = _make(tmp_path / "different.pdf", [unchanged, unchanged, shifted])
    assert data["stamp_glyphs"] == {"1": 12, "2": 12}
