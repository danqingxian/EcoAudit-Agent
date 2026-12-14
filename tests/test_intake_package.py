"""Private mixed document upload, coordinates, and honest coverage."""

from hashlib import sha256
import io
import stat
import time
from zipfile import ZipFile, ZipInfo

from PIL import Image
import pytest
from reportlab.pdfgen.canvas import Canvas
from starlette.testclient import TestClient

from ecoaudit.parser import attachments
from ecoaudit.parser.loader import read_report
from ecoaudit.studio import intake, intake_package

EIA = """建设项目环境影响报告表
项目名称：示例橡胶轮胎技改项目
建设单位：中南示例有限公司
编制日期：2023年3月
TA001 活性炭一次装填量为2.2t。""".encode()


def archive(parts):
    f = io.BytesIO()
    with ZipFile(f, "w") as z:
        for path, data in parts:
            z.writestr(path, data)
    return f.getvalue()


def image():
    buf = io.BytesIO()
    Image.new("RGB", (100, 60), "white").save(buf, format="PNG")
    return buf.getvalue()


def workbook():
    return archive(
        [
            (
                "xl/workbook.xml",
                """<workbook xmlns:r="urn:rel"><sheets>
        <sheet name="换炭" r:id="s9"/><sheet name="内部" state="hidden" r:id="s1"/>
        </sheets></workbook>""",
            ),
            (
                "xl/_rels/workbook.xml.rels",
                """<Relationships>
        <Relationship Id="s9" Target="/xl/worksheets/sheet9.xml" Type="urn:rel/worksheet"/>
        <Relationship Id="s1" Target="worksheets/sheet1.xml" Type="urn:rel/worksheet"/>
        </Relationships>""",
            ),
            ("xl/sharedStrings.xml", "<sst><si><r><t>换炭</t></r><r><t>台账</t></r></si></sst>"),
            (
                "xl/worksheets/sheet9.xml",
                """<worksheet><sheetData>
        <row r="1"><c r="A1" t="s"><v>0</v></c></row>
        <row r="2"><c r="A2" t="inlineStr"><is><t>项目名称：示例橡胶轮胎技改项目</t></is></c></row>
        <row r="3"><c r="A3" t="inlineStr"><is><t>建设单位：中南示例有限公司</t></is></c></row>
        <row r="6"><c r="A6" t="inlineStr"><is><t>2024年8月10日 TA001 本次装填量：</t></is></c>
         <c r="E6"><v>2100</v></c><c r="F6" t="inlineStr"><is><t>kg</t></is></c></row>
        <row r="7"><c r="F7"><f>SUM(E6:E6)</f><v>9000</v></c></row>
        </sheetData></worksheet>""",
            ),
        ]
    )


def submit(c, *parts):
    r = c.post("/api/intake", files=[("files", pair) for pair in parts], headers={"X-Intake": "1"})
    assert r.status_code == 202, r.text
    for _ in range(350):
        data = c.get("/api/intake").json()
        if not data["busy"]:
            return data
        time.sleep(0.02)
    pytest.fail("upload timeout")


@pytest.fixture
def client(tmp_path):
    with TestClient(intake.application(tmp_path)) as c:
        page = c.get("/intake")
        assert ".zip" in page.text and ".xlsx" in page.text
        yield c


def test_mix_archive_originals_revision_and_citation(tmp_path, client, monkeypatch):
    monkeypatch.setattr(attachments, "_recognize", lambda _: [])
    pdf = io.BytesIO()
    page = Canvas(pdf)
    page.drawString(10, 300, "Manual review required")
    page.save()
    docx = archive(
        [
            (
                "word/document.xml",
                """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
    <w:body><w:p><w:r><w:t>企业补交说明 设备购置原始清单</w:t></w:r></w:p></w:body></w:document>""",
            )
        ]
    )
    parts = [
        ("环评/旧稿.txt", EIA),
        ("企业/运行.xlsx", workbook()),
        ("企业/照片.png", image()),
        ("附件/新稿.pdf", pdf.getvalue()),
        ("附件/说明.docx", docx),
        ("重复交件.TXT", EIA),
        ("外来程序.exe", b"A"),
        ("嵌套.zip", archive([("inner.txt", b"hidden")])),
        ("损坏.pdf", b"invalid"),
    ]
    package = archive(parts)
    state = submit(client, ("环保资料.zip", package))
    assert state["received"] == [sha256(package).hexdigest()]
    assert len(state["documents"]) == 5, state["issues"]
    records = state["inventory"]
    assert [i["status"] for i in records] == [
        "indexed",
        "indexed",
        "unread",
        "indexed",
        "indexed",
        "duplicate",
        "skipped",
        "skipped",
        "failed",
    ]
    assert all(i["package_sha256"] == state["received"][0] for i in records)
    assert records[0]["code"] == records[5]["code"]
    for i, row in enumerate(records[:5]):
        original = client.get("/api/intake/source", params={"code": row["code"]})
        assert original.content == parts[i][1]
        assert row["sha256"] == sha256(original.content).hexdigest()
    book = state["documents"][1]
    assert book["kind"] == "运行记录" and book["sheets"]["1"] == "换炭"
    assert book["facts"][0]["value"] == 2100
    assert "-100 kg" in state["answer"]
    refs = client.get("/api/intake/search", params={"q": "2100", "code": book["code"]}).json()
    cell = next(x for x in refs["items"] if x["kind"] == "CELL")
    assert (cell["row"], cell["col"], cell["page"]) == (6, 5, 1)
    assert (
        client.get("/api/intake/cite", params={"code": book["code"], "aid": cell["asset_id"]}).json()[
            "quote"
        ]
        == "2100"
    )
    assert not list(tmp_path.rglob("*.part"))
    # Reuse the exact received bytes. Re-serializing a workbook can change ZIP timestamps.
    later = submit(client, ("另一份.xlsx", parts[1][1]))
    assert later["inventory"][-1]["status"] == "duplicate"
    assert client.get("/api/intake?revision=1").json()["inventory"] == records
    with TestClient(intake.application(tmp_path)) as other:
        other.get("/intake")
        assert not other.get("/api/intake").json()["inventory"]
        assert other.get("/api/intake/source", params={"code": book["code"]}).status_code == 404


def test_unsafe_members_skipped_without_touching_paths(client, tmp_path):
    link = ZipInfo("shortcut.txt")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    bad = ["../escape.txt", r"C:\escape.txt", "/root.txt", "x/../f.txt", "x:x.txt", link]
    data = archive([(key, b"untrusted") for key in bad] + [("safe/a.txt", EIA)])
    result = submit(client, ("mixed.zip", data))
    assert [r["status"] for r in result["inventory"]] == ["skipped"] * len(bad) + ["indexed"]
    assert len(result["documents"]) == 1
    assert not list(tmp_path.rglob("escape.txt"))


def test_corrupt_and_over_budget_zip_do_not_discard_other_files(client, monkeypatch):
    monkeypatch.setattr(intake_package, "MAX_MEMBERS", 1)
    result = submit(
        client,
        ("empty.zip", b"invalid"),
        ("large.zip", archive([("a.txt", EIA), ("b.txt", EIA)])),
        ("a.txt", EIA),
    )
    assert [r["status"] for r in result["inventory"]] == ["failed", "skipped", "indexed"]
    monkeypatch.setattr(intake_package, "MAX_BATCH", 1)
    more = submit(client, ("limited.zip", archive([("a.txt", EIA)])))
    assert more["inventory"][-1]["status"] == "skipped"


def test_formula_is_preserved_but_not_used_as_measurement(tmp_path):
    file = tmp_path / "table.xlsx"
    file.write_bytes(workbook())
    index, _, routing = read_report(file, "TRY", uploaded=True)
    assert {a.text for a in index.assets if a.kind in ("FORMULA", "CACHE")} == {"SUM(E6:E6)", "9000"}
    assert not any("9000" in a.text for a in index.assets if a.kind != "CACHE")
    assert any("隐藏" in t for t in routing["notes"])
    assert index.source_sha256 == sha256(file.read_bytes()).hexdigest()


def test_image_local_ocr_and_missing_engine(client, monkeypatch):
    def ocr(_):
        return [([[1, 2], [3, 2], [3, 7], [1, 7]], "设施 TA002", 0.97)]

    monkeypatch.setattr(attachments, "_recognize", ocr)
    result = submit(client, ("现场.png", image()))
    assert result["documents"][0]["ocr_pages"] == [1]
    assert client.get("/api/intake/search", params={"q": "TA002"}).json()["total"] == 1

    def unavailable(_):
        raise ImportError

    monkeypatch.setattr(attachments, "_recognize", unavailable)
    client.post("/api/intake/new", headers={"X-Intake": "1"})
    state = submit(client, ("现场.png", image()))
    assert state["inventory"][0]["status"] == "unread"
    assert state["documents"][0]["warnings"]


def test_upload_refuses_mislabeled_document_without_office_fallback(client, monkeypatch):
    from ecoaudit.parser import word

    monkeypatch.setattr(
        word, "_convert_with_office", lambda *a: pytest.fail("unexpected external conversion")
    )
    state = submit(
        client,
        ("invalid.docx", archive([("word/document.xml", b"<bad")])),
        ("mislabelled.txt", workbook()),
    )
    assert not state["documents"]
    assert [r["status"] for r in state["inventory"]] == ["failed", "failed"]


def test_park_questions_only_prefill_and_keep_explicit_consent(client):
    html = client.get("/intake").text
    for question in (
        "本批先跟进谁，调什么记录？",
        "这家跟原来报的一样吗？",
        "查查园里哪些旧档提到废活性炭，能直接认定有问题吗？",
    ):
        assert f'<button type="button" data-question="{question}">' in html
    handler = html.split('$("examples").onclick=', 1)[1].split("};", 1)[0]
    assert '$("question").value=e.target.dataset.question' in handler
    assert "request(" not in handler and "submit(" not in handler
    assert "labels.has(ref.code)" in html and "result.park_items" in html
    assert "补件，请留在当前任务上传" in html
    assert '|| !$("consent").checked' in html
