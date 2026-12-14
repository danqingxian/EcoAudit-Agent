"""Synthetic unit tests for scan scheduling and original-image unit verification."""

from dataclasses import replace

import pytest

from ecoaudit.intake import analyse
from ecoaudit.intake_facts import _placements
from ecoaudit.parser import ocr, scanned_intake as scanner
from ecoaudit.parser.assets import Asset, AssetIndex


def line(n, text, row=1):
    return Asset(f"A_P{n:03d}_OCR_L{row:03d}", n, "TXT", text, [22, 50 * row, 365, 50 * row + 13])


def fake_book(monkeypatch, count, texts, *, corrupt=False):
    calls = []
    book = AssetIndex("A", "book.pdf", count, source_sha256="a" * 64)

    def fake_ocr(path, code, pages, **kwargs):
        calls.append(pages)
        return AssetIndex(
            code,
            path.name,
            count,
            [
                line(n, texts.get(n, "封面、目录或附件信息，本页没有任何相关线索"))
                for n in pages
                if texts.get(n) != ""
            ],
            source_sha256="b" * 64 if corrupt else book.source_sha256,
        )

    monkeypatch.setattr(scanner, "ocr_index", fake_ocr)
    return book, calls


def test_sample_activates_neighbour_and_brackets_unread(monkeypatch):
    available = set(range(1, 81))
    pilot = scanner._first(available, {}, 18, 80)
    seed = next(n for n in pilot if n > 40)
    book, calls = fake_book(
        monkeypatch,
        80,
        {
            seed: "本节列出改造后的活性炭装填量，见下页。",
            seed + 1: "1号处理设施吸附箱内放置活性炭0.80吨。",
            2: "",
        },
    )
    warnings = scanner.scan(book, "book.pdf", budget=18, engine=object())
    assert calls[0] == pilot and seed + 1 not in calls[0] and seed + 1 in calls[1]
    assert len(set(sum(calls, []))) == len(sum(calls, [])) == 18
    assert "62 页文字稀少" in warnings[-1] and any("第 2 页识别后" in item for item in warnings)
    assert list(_placements(book, "环评设计"))[0]["value"] == 800


def test_optional_full_only_reads_remaining_sparse_pages(monkeypatch):
    book, calls = fake_book(monkeypatch, 32, {})
    printed = Asset("A_P004_TXT_L001", 4, "TXT", "本页是可检索的原版报告文本，印刷内容不需要识别。", [])
    book.add(printed)
    scanner.scan(book, "book.pdf", budget=8, engine=object())
    monkeypatch.setenv("ECOAUDIT_OCR_MODE", "full")
    warnings = scanner.scan(book, "book.pdf", engine=object())
    assert sorted(sum(calls, [])) == [p for p in range(1, 33) if p != 4]
    assert book.assets[0] is printed
    assert all("未做识别" not in msg for msg in warnings)
    assert len(book.assets) == 32


def test_hash_mismatch_cannot_write_any_assets(monkeypatch):
    idx, _ = fake_book(monkeypatch, 4, {}, corrupt=True)
    with pytest.raises(ValueError, match="原件"):
        scanner.scan(idx, "book.pdf", engine=object())
    assert not idx.assets


def test_missing_ocr_resource_retains_exact_coverage_warning(monkeypatch):
    idx, _ = fake_book(monkeypatch, 31, {})

    def missing(*args, **kwargs):
        raise ImportError()

    monkeypatch.setattr(scanner, "ocr_index", missing)
    warnings = scanner.scan(idx, "book.pdf", engine=object())
    assert not idx.assets
    assert "1–31" in warnings[-1] and "OCR 未完成" in warnings[0]


@pytest.mark.parametrize(
    "other,restore",
    [
        ("每年吸附约1.65t/a，设计值", True),
        ("每年吸附约1.56t/a，设计值", False),
        ("每年吸附约1.65t/a，实际值", False),
        ("每年吸附约1.65t，设计值", False),
    ],
)
def test_reread_verifies_only_missing_units(monkeypatch, other, restore):
    raw = line(2, "每年吸附约1.65/a，设计值")
    monkeypatch.setattr(ocr, "read_cell", lambda *a, **kw: (replace(raw, text=other), 0.98))
    rows = scanner._reread(None, None, [raw], object())
    if restore:
        assert rows[0].text == other and rows[1].kind == "OCR_RAW" and rows[1].text == raw.text
    else:
        assert rows == [raw]
    assert raw.text == "每年吸附约1.65/a，设计值"


@pytest.mark.parametrize("other,restore", [("t/a。核对", True), ("ta。核对", False), ("kg/a。核对", False)])
def test_wrapped_unit_requires_agreement(monkeypatch, other, restore):
    raw = line(2, "ta。核对数量。")
    answers = iter(["t/a。核对", other])
    monkeypatch.setattr(ocr, "read_cell", lambda *a, **kw: (replace(raw, text=next(answers)), 0.98))
    rows = scanner._reread(None, None, [raw], object())
    assert rows[0].text == ("t/a。核对数量。" if restore else raw.text)


@pytest.mark.parametrize(
    "phrase",
    [
        "原有吸附箱放置活性炭800kg。",
        "每台吸附器内配置活性炭0.8吨。",
        "拟购吸附罐内装填活性炭0.8t/a。",
        "原料库放置活性炭800kg。",
        "拟购吸附箱放置活性炭0.8t及以上。",
        "过滤箱装入活性炭0.8~1.2吨。",
    ],
)
def test_unqualified_or_noncomparable_placement_stays_out(phrase):
    book = AssetIndex("A", "book.pdf", 1, [line(1, phrase)])
    assert list(_placements(book, "环评设计")) == []


def test_wrapped_placement_is_design_with_both_anchors():
    book = AssetIndex(
        "A",
        "book.pdf",
        2,
        [
            line(1, "建设项目环境影响报告表"),
            line(2, "拟采购吸附箱内放置活性炭"),
            line(2, "0.85吨，活性炭每三个月更换一次。", 2),
        ],
    )
    facts = analyse(book)["facts"]
    items = [f for f in facts if f["field"] == "fill_kg"]
    assert len(items) == 1
    assert items[0]["value"] == 850 and items[0]["role"] == "环评设计"
    assert items[0]["ids"] == [x.asset_id for x in book.assets[1:]]
    assert not list(_placements(book, "验收记载待核"))
