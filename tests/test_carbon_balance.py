"""Independent printed balances and register-to-register checks on unseen layouts."""

import hashlib

import pytest

from ecoaudit.intake import analyse
from ecoaudit.ontology.graph_store import compile_ledger
from ecoaudit.ontology.intake_graph import compile_review
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.review_gate import anchors, digest, verify

HEADER = ["环境影响报告表", "项目名称：涂装技改项目", "建设单位：示范材料有限公司"]
PARAGRAPH = [
    "本工程烘干工序废气拟采用活性炭处理。单次活性炭装填量为",
    "0.12t。活性炭对有机废气的吸附量约为45kg/年。",
    "理论年更换频次约为2.67次/年，建议每年更换3次，",
    "废活性炭年产生量为120×3+45=405kg/年。",
]


def setup_doc(lines=(), page=13):
    idx = AssetIndex(
        "UANY", "article.pdf", page, source_sha256=hashlib.sha256(str(lines).encode()).hexdigest()
    )
    for i, s in enumerate([*HEADER, *lines]):
        p = 1 if i < len(HEADER) else page
        idx.add(Asset(f"{idx.project_code}_P{p:03d}_TXT_L{i:03d}", p, "TXT", s, [0, 0, 1, 1]))
    return idx


def compile_checks(idx):
    doc = analyse(idx)
    keys = {idx.project_code: idx}
    g, r = compile_review([doc], keys)
    for row in r["checks"]:
        row = dict(row, category="graph", quote_digest=digest(list(anchors(row, keys))))
        assert verify(row, keys, [doc], {})["checks"]["calculation"] is True
    return compile_ledger(g), r


def test_printed_balance_uses_labelled_operands_not_rounded_theoretical_frequency():
    idx = setup_doc(["本项目注塑废气通过DA012排放。", *PARAGRAPH])
    ledger, r = compile_checks(idx)
    (check,) = r["checks"]
    assert check["status"] == "consistent"
    assert check["formula"] == dict(expression="e1*e2+e3", result=405, values=[120, 3, 45, 405])
    assert "烘干工序" in check["text"] and "注塑" not in check["text"]
    rows = [x for x in ledger.lifecycle["observations"] if x.get("balance")]
    assert len(rows) == 4
    assert all(
        r["address"]["process"] == ["烘干工序"] and not r["outlet_or_facility"] for r in rows
    )
    assert [a["page"] for a in check["evidence"]] == [13] * 4


def test_arithmetic_error_is_visible_and_same_process_not_joined_across_equations():
    broken = PARAGRAPH[-1].replace("405", "450")
    _, r = compile_checks(setup_doc([*PARAGRAPH[:-1], broken, *PARAGRAPH]))
    assert sorted(c["status"] for c in r["checks"]) == ["conflict", "consistent"]
    assert r["diagnostics"] and not r["sandbox"]["plans"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("本工程烘干工序", "本工程"),
        ("活性炭对有机废气的吸附量约为45kg/年。", ""),
        ("45kg/年", "45kg/次"),
        ("每年更换3次", ""),
        ("每年更换3次", "每年更换3次。原有每年更换2次"),
        ("120×3+45", "120×2+45"),
        ("0.12t", "0.12t。另一工序废气"),
    ],
)
def test_missing_or_inconsistent_operands_do_not_create_a_balance(old, new):
    _, r = compile_checks(setup_doc([s.replace(old, new) for s in PARAGRAPH]))
    assert not any(c["kind"] == "spent" for c in r["checks"])


def register(idx, no, title, headers, rows):
    key = f"{idx.project_code}_P013_TBL{no}"
    idx.add(Asset(key + "_CAP", 13, "TBL", title, [0, 0, 1, 1], no, title, 0))
    for n, row in enumerate([headers, *rows], 1):
        for c, s in enumerate(row, 1):
            idx.add(Asset(key + f"_R{n:02d}C{c}", 13, "CELL", s, [0, 0, 1, 1], no, title, n, c))


def table_pair(amount="220kg/年", code="111-222-33", duplicate=False):
    idx = setup_doc(PARAGRAPH)
    row = ["废活性炭", "111-222-33", "0.22"]
    register(
        idx,
        "9-6",
        "固体废物信息表",
        ["废物名称", "废物代码", "年产生量（t/a）"],
        [row] * (2 if duplicate else 1),
    )
    register(
        idx,
        "9-8",
        "危险废物清单",
        ["产生量", "危险废物名称", "危险废物代码"],
        [[amount, "S3废活性炭", code]],
    )
    return idx


def test_waste_registers_independent_of_paragraph_and_column_order():
    _, r = compile_checks(table_pair())
    assert len(r["checks"]) == 2
    (check,) = [c for c in r["checks"] if c["kind"] == "register"]
    assert check["formula"]["values"] == [220, 220]
    assert all(not e["facility"] and not e["outlet"] for e in check["evidence"])
    assert not r["diagnostics"]
    _, bad = compile_checks(table_pair(amount="240kg/年"))
    assert bad["metrics"]["conflicts"] == 1


@pytest.mark.parametrize(
    "params",
    [
        {"amount": "0.22"},
        {"amount": "0.22t/月"},
        {"code": "222-333-44"},
        {"duplicate": True},
    ],
)
def test_register_identity_and_annual_unit_required(params):
    _, r = compile_checks(table_pair(**params))
    assert [c["kind"] for c in r["checks"]] == ["spent"]


BRACKETED = [
    "本项目废气中非甲烷总烃处理采用活性炭吸附。活性炭吸附装置每年吸附有机废气约0.425t/a。",
    "本次拟购的吸附箱放置活性炭",
    "350kg，活性炭每三个月更换一次，则废活性炭产生量为1.825（0.35×4+0.425=1.825）",
    "t/a。",
]


def test_bracketed_formula_requires_count_reproduced_by_calendar():
    ledger, r = compile_checks(setup_doc(BRACKETED))
    (check,) = r["checks"]
    assert check["formula"]["values"] == [350, 4, 425, 1825]
    assert "非甲烷总烃处理" in check["text"]
    assert check["status"] == "consistent"
    assert any(
        o["derived"] and o["field"] == "times_per_year" for o in ledger.lifecycle["observations"]
    )


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("三个月", "两个月"),
        ("1.825（", "1.8251（"),
        ("0.425t/a", "0.425/a"),
        ("t/a。", "ta。"),
    ],
)
def test_bracketed_equation_with_damaged_unit_or_conflicting_calendar_is_not_certified(old, new):
    _, r = compile_checks(setup_doc([s.replace(old, new) for s in BRACKETED]))
    assert not r["checks"]
