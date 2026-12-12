"""No downloads, fonts or data files are required for these synthetic PDF tests."""
import json
import os
from pathlib import Path

import pytest

from ecoaudit.asset_graph import extract_asset_graph


def _text(x, y, text):
    return f"BT /F1 10 Tf {x} {y} Td <{text.encode('utf-16-be').hex()}> Tj ET\n"


def _pdf(path, content):
    # Built-in CJK font mapping, a single page and an uncompressed graphics stream.
    data = content.encode("ascii")
    parts = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 380 300] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UCS2-H "
        b"/DescendantFonts [5 0 R] >>",
        b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> >>",
        f"<< /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream",
    ]
    raw = bytearray(b"%PDF-1.5\n")
    xref = ["0000000000 65535 f "]
    for i, part in enumerate(parts, 1):
        xref.append(f"{len(raw):010d} 00000 n ")
        raw += f"{i} 0 obj\n".encode() + part + b"\nendobj\n"
    pos = len(raw)
    raw += (f"xref\n0 {len(xref)}\n" + "\n".join(xref)
            + f"\ntrailer\n<< /Size {len(xref)} /Root 1 0 R >>\nstartxref\n{pos}\n%%EOF\n").encode()
    path.write_bytes(raw)
    return path


def _fixture(reverse=False, arrow=True):
    head = ("63 196 m 57 200 l 63 204 l h f\n" if reverse else "94 196 m 100 200 l 94 204 l h f\n")
    shaft = "63 200 m 100 200 l S\n" if reverse else "94 200 m 57 200 l S\n"
    return ("10 190 47 20 re S\n100 190 85 20 re S\n" + shaft + (head if arrow else "")
            + _text(16, 197, "喷漆废气") + _text(110, 197, "活性炭吸附")
            + _text(12, 265, "活性炭装置主要参数见表2-8")
            + _text(12, 245, "活性炭的用量为1.3吨")
            + _text(12, 145, "表2-8活性炭装置主要参数")
            + "10 95 180 40 re S\n10 115 m 190 115 l S\n125 95 m 125 135 l S\n"
            + _text(16, 120, "设备参数") + _text(136, 120, "数值")
            + _text(16, 100, "一次装填量（kg）") + _text(136, 100, "750"))


@pytest.mark.parametrize("reverse", [True, False])
def test_geometry_reverses_with_arrowhead(tmp_path, reverse):
    path = _pdf(tmp_path / "layout.pdf", _fixture(reverse))
    g = extract_asset_graph(path, "demo", [1, 1])
    assert g["pages"] == [1]
    assert g["summary"]["flow_edges"] == 1
    nodes = {n["id"]: n for n in g["nodes"]}
    edge = next(e for e in g["edges"] if e["relation"] == "flow_to")
    assert nodes[edge["source"]]["kind"] == ("control" if reverse else "process")
    assert nodes[edge["target"]]["kind"] == ("process" if reverse else "control")
    assert edge["evidence"]["modality"] == "vector_arrow"
    assert all(len(e["evidence"]["bbox"]) == 4 for e in g["edges"])
    assert json.loads(json.dumps(g, allow_nan=False)) == g
    assert g == extract_asset_graph(path, "demo")


def test_references_and_candidate_links(tmp_path):
    path = _pdf(tmp_path / "sample.pdf", _fixture())
    g = extract_asset_graph(path, "demo")
    assert {n["kg"] for n in g["nodes"] if n["kind"] == "parameter"} == {1300, 750}
    assert any(e["relation"] == "references" for e in g["edges"])
    assert any(e["relation"] == "possible_specification" and e["status"] == "needs_review"
               for e in g["edges"])
    assert any(e["relation"] == "possible_parameter" and e["status"] == "needs_review"
               for e in g["edges"])


def test_no_head_no_direction_and_no_assumed_annual_mass(tmp_path):
    path = _pdf(tmp_path / "plain.pdf", _fixture(arrow=False) + _text(5, 20, "活性炭用量300kg/a"))
    g = extract_asset_graph(path, "demo")
    assert g["summary"]["flow_edges"] == 0
    assert g["warnings"]
    assert not any(n.get("kg") == 300 for n in g["nodes"])


def test_open_arrow_needs_both_wings(tmp_path):
    base = _fixture(arrow=False).replace("94 200 m 57 200 l S", "100 200 m 57 200 l S")
    upper, lower = "94 204 m 100 200 l S\n", "100 200 m 94 196 l S\n"
    path = _pdf(tmp_path / "one.pdf", base + upper)
    assert extract_asset_graph(path, "demo")["summary"]["flow_edges"] == 0
    path = _pdf(tmp_path / "two.pdf", base + upper + lower)
    assert extract_asset_graph(path, "demo")["summary"]["flow_edges"] == 1


def test_missing_text_bad_pages_and_document_isolation(tmp_path):
    p = _pdf(tmp_path / "blank.pdf", "0 0 80 70 re f\n")
    g = extract_asset_graph(p, "demo")
    assert len(g["nodes"]) == 1 and "OCR" in g["warnings"][0]
    for pages in ([], [0], [2], [False], [1.2]):
        with pytest.raises(ValueError):
            extract_asset_graph(p, "demo", pages)
    p2 = _pdf(tmp_path / "other.pdf", _fixture())
    assert extract_asset_graph(p2, "demo")["nodes"][0]["id"] != g["nodes"][0]["id"]


@pytest.mark.skipif(not os.environ.get("NJ_PDF"), reason="Optional public-report regression")
def test_public_diagram():
    g = extract_asset_graph(Path(os.environ["NJ_PDF"]), "report", [34, 48, 49])
    assert {n.get("kg") for n in g["nodes"] if n["kind"] == "parameter"} == {1080, 300}
    assert g["summary"]["flow_edges"] == 7
    assert g["summary"]["needs_review"] == 2
    assert "密闭收集" in [e["evidence"].get("annotation", {}).get("quote") for e in g["edges"]]
    labels = {n["id"]: n["label"] for n in g["nodes"]}
    paths = {(labels[e["source"]], labels[e["target"]]) for e in g["edges"] if e["relation"] == "flow_to"}
    assert ("喷漆废气（手工喷漆房）", "干式过滤") in paths
    assert ("喷漆废气（自动喷漆房）", "双层水帘") in paths
    assert any("活性炭" in src and "1#排气筒" in dst for src, dst in paths)
