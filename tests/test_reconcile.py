"""Public, synthetic acceptance tests. No report downloads and no model calls."""
import asyncio

import pytest

from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.reconcile import document_fields, fields, reconcile, review_balance
from ecoaudit.tracer import check_finding
from examples.demo import generate, run
from mcp_servers import ecoaudit_mcp as M


@pytest.fixture
def pair(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    out = tmp_path / "out"
    monkeypatch.setattr(M, "REPORTS", reports)
    monkeypatch.setattr(M, "OUT", out)
    result, cross, scenarios = run(reports, out)
    return result, cross, scenarios


def test_two_files_two_scenarios_and_unrelated_project(pair):
    result, cross, checks = pair
    assert result["findings"] and "None" not in result["findings"][0]["conclusion"]
    assert result["meta"]["llm"] is None and len(result["meta"]["sha256"]) == 64
    assert cross["status"] == "review" and cross["comparisons"][0]["values"] == {
        "DEMO": [300, 1080], "SPEC": [1080]}
    assert [c["expected_kg"] for c in checks] == [4847.4, 1727.4]
    assert all("仅核对算术" in c["basis_note"] for c in checks)
    assert "1380 kg" in result["findings"][0]["conclusion"]
    assert "1727.4 kg" in result["findings"][0]["conclusion"]
    assert [c["status"] for c in checks] == ["consistent", "review"]
    a, b = M._index("DEMO"), M._index("SPEC")
    assert reconcile([a, b], "DA002")["status"] == "insufficient"
    for item in b.assets:
        item.text = item.text.replace("海棠", "梧桐")
    assert reconcile([a, b], "DA001")["status"] == "insufficient"


def test_arithmetic_and_evidence_must_be_anchored(pair):
    idx = M._index("DEMO")
    ids = [e["asset_id"] for e in pair[2][0]["evidence"]]
    data = {"asset_ids": ids, "basis": "内部算术校验"}
    assert not check_finding(dict(data, quotes={ids[2]: "年吸附量为 05274 t/a"}), idx)["passed"]
    assert not check_finding(dict(data, asset_ids=[ids[0] + "x", ids[1]]), idx)["passed"]
    with pytest.raises(ValueError):
        review_balance(idx, ids[1], *ids[1:])
    idx.get(ids[1]).text = idx.get(ids[1]).text.replace("DA001", "DA002")
    with pytest.raises(ValueError):
        review_balance(idx, *ids)


def test_document_scope_and_safe_defaults(pair):
    for path in ["../secret.txt", "https://example.org", "a/b.pdf", r"C:\file.pdf", ".."]:
        with pytest.raises(ValueError):
            M._resolve(path)
    with pytest.raises(ValueError):
        M._index("../elsewhere")
    with pytest.raises(ValueError):
        M._document("DEMO", "涂装_设备清单.pdf")
    with pytest.raises(FileExistsError):
        p = M.REPORTS / "manual.pdf"
        p.write_bytes(b"user document")
        generate(p)
    assert "rollback_kg" not in {row[0] for items in M.SERVICES.values() for row in items}


def test_mcp_roundtrip(pair):
    from fastmcp import Client
    async def exercise():
        async with Client(M.build_server("all")) as c:
            names = {tool.name for tool in await c.list_tools()}
            assert {"audit_report", "reconcile_carbon_documents", "extract_asset_graph"} <= names
            assert "rollback_kg" not in names
            for name, args in [
                ("list_reports", {}),
                ("audit_report", dict(report="涂装_演示报告.pdf", project_code="DEMO", crop_evidence=False)),
                ("extract_asset_graph", dict(report="涂装_演示报告.pdf", project_code="DEMO", pages=[1, 2])),
                ("reconcile_carbon_documents", dict(report_codes=["DEMO", "SPEC"], facility_id="DA001")),
            ]:
                response = await c.call_tool(name, args)
                assert not response.is_error
                if name == "audit_report":
                    assert response.data["coverage_note"] and response.data["findings"]
                if name == "extract_asset_graph":
                    assert response.data["summary"]["flow_edges"] >= 2
                if name == "reconcile_carbon_documents":
                    assert response.data["status"] == "review"
    asyncio.run(exercise())


def _document(code, *lines):
    idx = AssetIndex(code, code + ".pdf", 1)
    for n, text in enumerate(("项目名称：青竹涂装项目", *lines), 1):
        idx.add(Asset(f"{code}_P001_TXT_L{n:03}", 1, "TXT", text, []))
    return idx


@pytest.mark.parametrize("period", ["原项目", "迁建前", "现有工程", "原有工程", "2022年", "一期工程"])
def test_incompatible_periods(period):
    old = _document("OLD", period + " DA001 整套装填量为300 kg")
    new = _document("NEW", "2025年二期工程 DA001 整套装填量为1.08 t")
    assert reconcile([old, new], "DA001")["status"] == "insufficient"
    old.assets.extend(_document("MIX", "2025年二期工程 DA001 每年更换4次",
                                "2025年二期工程 DA001 年吸附量0.5274 t/a",
                                "2025年二期工程 DA001 年废活性炭产生量4.8474 t/a").assets[1:])
    with pytest.raises(ValueError):
        review_balance(old, *(a.asset_id for a in old.assets[1:]))


def test_completely_matching_documents_are_not_marked_partial():
    values = ["DA001 每年更换4次", "DA001 年吸附量0.5274 t/a", "DA001 年废活性炭产生量4.8474 t/a"]
    main = _document("MAIN", "DA001 整套装填量为1080 kg", *values)
    spec = _document("SPEC", "DA001 整套装填量为1.08 t", *values)
    assert reconcile([main, spec], "DA001")["status"] == "consistent"


@pytest.mark.parametrize("line", [
    "活性炭装填量为300 kg/箱", "单个吸附室装填量为300 kg", "每套装填量为300 kg",
    "第二级装填量为300 kg", "活性炭装填量为100 kg~300 kg", "装填量为300 kg至420 kg",
    "活性炭装填量为300 kg/年", "年装填量为300 kg", "装填量为1 200 kg",
    "过滤棉装填量为300 kg", "脱附再生装置装填量为300 kg", "年吸附量为2.8 t/月",
    "年吸附量为2.8 kg/h", "废活性炭年产生量为4.2 kg/d", "废活性炭产生量为4.2 t",
    "每年更换3次至5次", "每年更换3.5次", "每2年更换3次", "每年更换3次/月",
    "DA002 年吸附量为2.8 t/a", "年吸附量为2.8 t/a/台", "排放口。另有一套装置装填量为500kg",
])
def test_reject_uncertain_scope_units_and_ranges(line):
    a = _document("R", f"DA001 {line}。").assets[-1]
    assert fields(a, "R") == []


def test_same_document_with_two_codes_is_not_corroboration():
    a = _document("R", "DA001 活性炭装填量为300 kg。")
    b = _document("S", "DA001 活性炭装填量为300kg。")
    assert "重复" in reconcile([a, b], "DA001")["reason"]
    b.source_pdf = a.source_pdf
    b.assets[-1].text = "DA001 活性炭装填量为500 kg。"
    assert "重复" in reconcile([a, b], "DA001")["reason"]


def test_wrapped_value_needs_explicit_adjacent_label():
    a = _document("R", "DA001 年吸附量为", "0.5274 t/a。")
    b = _document("S", "DA001 年吸附量为527.4 kg/年。")
    r = reconcile([a, b], "DA001")
    assert r["comparisons"][2]["status"] == "consistent"
    assert [p["asset_id"] for p in r["evidence"][0]["source_parts"]] == [x.asset_id for x in a.assets[1:]]
    a.assets[-1].page = 2
    assert reconcile([a, b], "DA001")["status"] == "insufficient"
    assert not document_fields(_document("R", "DA001", "年吸附量为0.5274 t/a。"))
    assert not document_fields(_document("R", "DA001 年吸附量为", "0.5274 t/a，DA002。"))


def _matrix():
    idx = _document("R")
    rows = [
        ["排放口编号", "活性炭一次装填量（kg）", "更换频次（次/年）", "年吸附量（t/a）", "废活性炭年产生量（t/年）"],
        ["DA001", "300", "4", "0.180", "1.380"],
        ["DA002", "450", "3", "0.20", "1.55"],
    ]
    for ri, row in enumerate(rows, 1):
        for ci, text in enumerate(row, 1):
            idx.add(Asset(f"R_P001_TBL4-1_R{ri:02}C{ci}", 1, "CELL", text, [],
                          table="4-1", row=ri, col=ci))
    return idx


def test_matrix_keeps_header_id_value_and_unit_together():
    a = _matrix()
    b = _document("S", "DA001 整套装填量为0.3 t。")
    r = reconcile([a, b], "DA001")
    assert r["comparisons"][0]["values"] == {"R": [300], "S": [300]}
    assert r["comparisons"][0]["status"] == "consistent"
    own = [e for e in r["evidence"] if e["document"] == "R"]
    assert [e["value"] for e in own] == [300, 4, 180, 1380]
    assert [p["quote"] for p in own[0]["source_parts"]] == [
        "排放口编号", "DA001", "活性炭一次装填量（kg）", "300"]
    result = review_balance(a, *(e["asset_id"] for e in own))
    assert result["status"] == "consistent" and result["expected_kg"] == 1380
    a.get("R_P001_TBL4-1_R01C2").text = "活性炭一次装填量（kg/箱）"
    assert not any(e["field"] == "fill_kg" for e in document_fields(a))
    a.get("R_P001_TBL4-1_R02C1").text = "DA001、DA002"
    assert not any(e["facility"] == "DA001" for e in document_fields(a))


def test_missing_third_value_cannot_hide_a_known_conflict():
    a = _document("A", "DA001 装填量为300 kg。")
    b = _document("B", "DA001 装填量为500 kg。")
    c = _document("C", "DA001 每年更换4次。")
    r = reconcile([a, b, c], "DA001")
    assert r["status"] == "review"
    assert r["comparisons"][0]["missing_documents"] == ["C"]


def test_pdf_equipment_list_uses_only_matching_outlet_row(tmp_path):
    """Parse actual PDF cell boundaries, including the header's units."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen.canvas import Canvas
    from ecoaudit.parser.loader import index_any

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    path = tmp_path / "list.pdf"
    doc = Canvas(str(path))
    doc.setFont("STSong-Light", 12)
    doc.drawString(50, 760, "项目名称：青竹涂装项目")
    doc.drawString(50, 720, "表 1-1 活性炭设备清单")
    for x in (50, 180, 385, 550):
        doc.line(x, 580, x, 700)
    for y in (580, 620, 660, 700):
        doc.line(50, y, 550, y)
    for y, values in [(675, ["排气筒编号", "活性炭一次装填量（t）", "年更换次数（次）"]),
                      (635, ["DA001", "1.08", "4"]), (595, ["DA002", "0.30", "5"])]:
        for x, text in zip((60, 190, 395), values):
            doc.drawString(x, y, text)
    doc.save()
    spec, _ = index_any(path, "SPEC")
    report = _document("R", "DA001 一次装填量为1080 kg。", "DA001 每年更换4次。")
    result = reconcile([report, spec], "DA001")
    assert [c["status"] for c in result["comparisons"][:2]] == ["consistent", "consistent"]
    assert result["comparisons"][0]["values"]["SPEC"] == [1080]
    assert all(spec.exists(p["asset_id"]) for e in result["evidence"] if e["document"] == "SPEC"
               for p in e["source_parts"])
