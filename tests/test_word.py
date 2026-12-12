"""Word 直读：不调用 Word / WPS / LibreOffice（allow_external=False），纯 Python 读取 .doc / .docx / 伪装成 .doc 的 RTF。"""
import hashlib
import sys
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FX = Path(os.environ.get("ECOAUDIT_TEST_FIXTURES", ROOT / "tests" / "fixtures"))
REPORTS = Path(os.environ.get("ECOAUDIT_TEST_REPORTS", ROOT / "reports"))
sys.path.insert(0, str(ROOT))

from ecoaudit.parser import word as W  # noqa: E402
from ecoaudit.parser.text_report import build_index_from_text  # noqa: E402

NOTICE = REPORTS / "重庆_2025第二批环评质量抽查通报.doc"


@pytest.fixture(autouse=True)
def no_external(monkeypatch):
    """确保测试中绝不调用外部程序。"""
    def boom(*a, **k):
        raise AssertionError("不应调用外部程序")
    monkeypatch.setattr(W, "_convert_with_office", boom)
    monkeypatch.setattr(W, "_convert_with_libreoffice", boom)


@pytest.mark.skipif(not all(p.is_file() for p in [NOTICE, FX / "notice_rtf_disguised.doc", FX / "word_report_sample.docx", REPORTS / "淮南_集中涂装中心报告书.txt"]), reason="需外部 Word 夹具")
def test_sniff():
    assert W.sniff(NOTICE) == "ole"
    assert W.sniff(FX / "notice_rtf_disguised.doc") == "rtf"
    assert W.sniff(FX / "word_report_sample.docx") == "zip"
    assert W.is_word_file(FX / "word_report_sample.docx") and not W.is_word_file(REPORTS / "淮南_集中涂装中心报告书.txt")


@pytest.mark.skipif(not NOTICE.exists(), reason="需外部通报")
def test_doc_binary_notice_table():
    d = W.read_word(NOTICE)
    assert d.method == "doc-binary" and d.page_source == "hard-breaks" and d.n_pages == 3
    tables = [b for b in d.blocks if b.kind == "table"]
    assert len(tables) == 1 and len(tables[0].rows) == 9 and {len(r) for r in tables[0].rows} == {10}
    assert "三聚磷酸钠" in d.text()


@pytest.mark.parametrize("path", [NOTICE, FX / "notice_rtf_disguised.doc"])
def test_parse_notice_without_office(path):
    if not path.is_file():
        pytest.skip("需外部通报")
    from ecoaudit.evolve.notice import parse_notice
    nt = parse_notice(path)
    assert nt["issuer"] == "重庆市生态环境局" and nt["date"] == "2025年8月29日"
    assert len(nt["items"]) == 8
    it = nt["items"][0]
    assert hashlib.sha256(it["unit"].encode("utf-8")).hexdigest() == "2a0c81a4d85301ee7bd8ff9009a18b713cac61477c142d19dccf491446f5985c"
    assert it["approval_no"] == "渝（铜）环准〔2025〕14号"
    assert "三聚磷酸钠" in it["problem"]


@pytest.mark.parametrize("name", ["word_report_sample.docx", "word_report_sample.doc"])
def test_word_report_tables_and_routing(name):
    if not (FX / name).is_file():
        pytest.skip("需外部 Word 夹具")
    from ecoaudit.checks import cross_chapter
    idx, routing = build_index_from_text(FX / name, "WS")
    assert routing["source"]["method"] in ("docx-xml", "doc-binary")
    assert [c["num"] for c in routing["core"]] == ["3", "5.5"]          # 第 5 章标题无编号（模拟自动编号），按标题文字定位
    assert idx.exists("WS_P002_TBL3.5.4-1_R02C4") and idx.get("WS_P002_TBL3.5.4-1_R02C4").text == "900-217-08"
    fs = cross_chapter.check_hazwaste_cross(idx, "WS", routing)
    assert any("900-217-08" in f["conclusion"] and "900-214-08" in f["conclusion"] for f in fs)


@pytest.mark.skipif(not all((REPORTS / name).is_file() for name in ("淮南_集中涂装中心报告书.txt", "淮南_集中涂装中心报告书_Word版.docx")), reason="需外部报告配对")
def test_word_report_end_to_end_matches_text(tmp_path):
    """同一份淮南报告：Word 版与文本版核查出的疑点一致。"""
    from ecoaudit.cli import audit_file
    a = audit_file(str(REPORTS / "淮南_集中涂装中心报告书.txt"), "HNT", tmp_path, crop=False, use_llm=False)
    b = audit_file(str(REPORTS / "淮南_集中涂装中心报告书_Word版.docx"), "HNW", tmp_path, crop=False, use_llm=False)
    sig = lambda r: [(f["category"], f["severity"], f["conclusion"]) for f in r["findings"]]
    assert len(b["findings"]) == 6 and sig(a) == sig(b)
    assert b["routing"]["source"]["page_source"] == "hard-breaks"
