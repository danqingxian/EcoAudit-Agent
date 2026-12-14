"""Model responses are cell pointers, never trusted measurements."""
import base64
import io
import json

import pytest

from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.parser.loader import fingerprint
from ecoaudit.parser.semantic_cells import propose


class Reader:
    def __init__(self, *choices):
        self.choices = choices
        self.sent = []

    def chat_json(self, system, user):
        self.sent.append(user)
        return {"choices": list(self.choices)}


def table(tmp_path, rows, pages=1):
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "secret.pdf"
    pdf = Canvas(str(path), pagesize=(600, 800))
    idx = AssetIndex("PRIVATE", path.name, pages)
    for p in range(1, pages+1):
        pdf.drawString(20, 730, "SECRET")
        pdf.showPage()
        for r, row in enumerate(rows, 1):
            for c, s in enumerate(row, 1):
                idx.add(Asset(f"PRIVATE_{p}_{r}_{c}", p, "CELL", s,
                              [c*60, r*30, c*60+60, r*30+30], "A", row=r, col=c))
    pdf.save()
    idx.source_sha256 = fingerprint(path)
    return idx, path


def choice(field="fill_kg", col=2, **kw):
    return dict(field=field, value_id=f"R2C{col}", header_id=f"R1C{col}", **kw)


def test_pointers_restore_exact_ids_without_sending_project_or_other_rows(tmp_path):
    idx, path = table(tmp_path, [["名称", "年产生量（t/a）", "联系人"],
                                 ["废活性炭", "4.501①", "李四"], ["污泥", "6", "13800000000"]])
    c = choice("waste_kg_y", label_id="R2C1")
    reader = Reader(c, c)
    out = propose(idx, path, reader)
    assert out["calls"] == 1 and not out["errors"]
    assert json.loads(reader.sent[0]) == {"R1C1": "名称", "R1C2": "年产生量（t/a）",
                                          "R2C1": "废活性炭", "R2C2": "4.501①"}
    assert out["candidates"] == [dict(field="waste_kg_y", unit="kg/年", value=4501,
        page=1, scope="年产生量（t/a） / 废活性炭", role="语义候选待核", facility="",
        ids=["PRIVATE_1_2_2", "PRIVATE_1_1_2", "PRIVATE_1_2_1"])]
    assert idx.get("PRIVATE_1_2_2").text == "4.501①"


def test_scope_minimum_per_facility_and_page_budget(tmp_path):
    idx, path = table(tmp_path, [["装置", "最小装填量（吨）", "更换频次（次/a）", "废活性炭（吨/年）"],
                                 ["TA012", "1.23", "3", "5"]], pages=3)
    reader = Reader(choice(facility_id="R2C1"), choice("cycles", 3, facility_id="R2C1"))
    out = propose(idx, path, reader, max_pages=2)
    assert out["calls"] == len(reader.sent) == 2
    assert [(c["page"], c["facility"], c["value"], c["unit"]) for c in out["candidates"]] == [
        (1, "TA012", 1230, "kg"), (1, "TA012", 3, "次/年"),
        (2, "TA012", 1230, "kg"), (2, "TA012", 3, "次/年")]
    assert "最小" in out["candidates"][0]["scope"]


@pytest.mark.parametrize("heading,raw,field,expected", [
    ("活性炭初装量（kg）", "1,234.5", "fill_kg", 1234.5),
    ("活性炭单次装载量（千克）", "12", "fill_kg", 12),
    ("活性炭箱装填量m³（t）", "4（2）", "fill_kg", 2000),
    ("活性炭箱装填量m³（t）", "4", "fill_kg", None),
    ("活性炭初装量（kg）", "2t", "fill_kg", None),
    ("活性炭初装量（kg）", "2次", "fill_kg", None),
    ("活性炭更换次数（次/年）", "2kg", "cycles", None),
    ("活性炭初装量（kg）", "−1", "fill_kg", None),
    ("活性炭初装量（kg）", "1～2", "fill_kg", None),
    ("活性炭每年用量(t/a)", "123", "fill_kg", None),
    ("活性炭去除量(t/a)", "123", "waste_kg_y", None),
    ("废活性炭试运行量(t)", "123", "waste_kg_y", None),
    ("活性炭更换间隔（天）", "30", "cycles", None),
    ("活性炭年更换次数（次）", "3", "cycles", 3),
    ("活性炭更换频次（次/年）", "1.2", "cycles", None),
    ("活性炭更换频次", "2次/年", "cycles", 2),
])
def test_quantity_validation(tmp_path, heading, raw, field, expected):
    idx, path = table(tmp_path, [["装置", heading], ["DA012", raw]])
    out = propose(idx, path, Reader(choice(field)))
    assert [c["value"] for c in out["candidates"]] == ([] if expected is None else [expected])


@pytest.mark.parametrize("problem", [
    {"value": 666}, {"scope": "已批准"}, {"value_id": "PRIVATE_2_2_2"},
    {"header_id": "R1C1"}, {"facility_id": "R3C1"}, {"field": "approved"},
    {"label_id": ["R1C1"]}, {"label_id": "R3C1"}, {"value_id": None},
])
def test_untrusted_completion_cannot_add_text_or_transplant_cells(tmp_path, problem):
    idx, path = table(tmp_path, [["装置", "活性炭装填量kg"], ["DA001", "123"], ["DA002", "456"]])
    out = propose(idx, path, Reader({**choice(), **problem}))
    assert out["calls"] == 1
    assert not out["candidates"]


def test_explicit_opt_in_digest_and_topic(tmp_path, monkeypatch):
    monkeypatch.setenv("ECOAUDIT_USE_LLM", "1")
    assert propose(None, None, None) == {"calls": 0, "errors": [], "candidates": []}
    reader = Reader(choice())
    idx, path = table(tmp_path, [["装置", "粉尘量kg"], ["DA001", "123"]])
    assert propose(idx, path, reader)["calls"] == 0
    idx, path = table(tmp_path, [["装置", "活性炭装填量kg"], ["DA001", "123"]])
    assert propose(idx, path, reader, max_pages=0)["calls"] == 0
    with pytest.raises(ValueError):
        propose(idx, path, reader, vision="yes")
    path.write_bytes(b"different")
    assert propose(idx, path, reader)["errors"]
    assert not reader.sent


def test_image_consent_masks_unselected_rows_and_invalid_bounds(tmp_path):
    from PIL import Image

    reader = Reader(choice("waste_kg_y", label_id="R3C1") | {"value_id": "R3C2"})
    idx, path = table(tmp_path, [["名称", "产生量t/a"], ["其他", "1"], ["废活性炭", "2"]])
    assert propose(idx, path, reader, vision=True)["candidates"]
    text, picture = reader.sent[0]
    assert "其他" not in text["text"]
    data = picture["image_url"]["url"]
    assert data.startswith("data:image/png;base64,")
    image = Image.open(io.BytesIO(base64.b64decode(data.split(",")[1])))
    assert image.size == (300, 225)
    assert image.getpixel((80, 100)) == (255, 255, 255)
    idx.assets[0].bbox = [0, 0, 600, 800]
    assert propose(idx, path, reader, vision=True)["errors"]
    assert len(reader.sent) == 1


def test_transport_error_is_not_echoed(tmp_path):
    class Failure:
        def chat_json(self, system, user):
            raise OSError("secret credentials")

    idx, path = table(tmp_path, [["装置", "活性炭初装量（kg）"], ["TA001", "456"]])
    out = propose(idx, path, Failure())
    assert out["calls"] == 1 and out["errors"] and "secret" not in str(out)
