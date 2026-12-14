"""Only replay terms supported by a same-passage mass and adopted annual schedule."""

from hashlib import sha256
import time

import pytest
from starlette.testclient import TestClient

from ecoaudit.intake import analyse
from ecoaudit.ontology.graph_store import compile_ledger
from ecoaudit.ontology.intake_graph import compile_review
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.studio.intake import application
from mcp_servers.review_mcp import ReviewTools
from scripts.phase2_bind import bind, prepare

HEADER = ["建设项目环境影响报告表", "项目名称：轻工涂装技改项目", "建设单位：示例轻工有限公司"]
BODY = (
    "两级活性炭的装填量为1728kg。\n"
    "建议建设单位每年对活性炭吸附治理设施更换7次活性炭，废活\n"
    "性炭产生量为1.728×7+1.702（被吸附的有机废气量）=6.798t/a，"
    "项目废活性炭的产生量为6.798t/a。"
)


def compile_body(text, *, split_page=False, ocr=False):
    idx = AssetIndex("DOC", "匿名.pdf", 8, source_sha256=sha256(text.encode()).hexdigest())
    for n, line in enumerate([*HEADER, *text.splitlines()]):
        cover = n < len(HEADER)
        page = 1 if cover else 7 if split_page and n == len(HEADER) else 8
        tag = "OCR" if ocr and not cover else "TXT"
        idx.add(Asset(f"DOC_P{page:03d}_{tag}_L{n:03d}", page, "TXT", line, []))
    return compile_review([analyse(idx)], {"DOC": idx})


def test_mixed_line_equation_preserves_printed_target_and_external_mass_evidence():
    g, result = compile_body(BODY)
    (row,) = result["checks"]
    assert row["status"] == "conflict"
    assert row["kind"] == "spent"
    assert row["formula"]["values"] == [1728, 7, 1702, 6798]
    assert row["formula"]["result"] == 13798
    assert row["expected"] == 6798
    assert len(result["diagnostics"]) >= 1
    assert {e["page"] for e in row["evidence"]} == {8}
    assert not any(e["outlet"] or e["facility"] for e in row["evidence"])
    assert len(row["evidence"][-1]["ids"]) == 2
    entries = [o for o in compile_ledger(g).lifecycle["observations"] if o.get("balance")]
    assert len(entries) == 4
    assert len({o["balance"] for o in entries}) == 1


@pytest.mark.parametrize(
    "equation",
    [
        "0.4×3+0.12（被吸附的有机物量）=1.32吨/年。",
        "400KG*3次/年+0.12t/a（有机物吸附量）=1.32t/a。",
        "400x3＋120（VOCs吸附量）＝1320kg/a。",
    ],
)
def test_alternate_units_and_delimiters(equation):
    _, report = compile_body("活性炭填充量为400千克，年更换3次，废活性炭年产生量为" + equation)
    (check,) = report["checks"]
    assert check["formula"]["values"] == [400, 3, 120, 1320]
    assert check["status"] == "consistent"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("1728kg", "1728kg/a"),
        ("1728kg", "1729kg"),
        ("1728kg", "1.728"),
        ("每年对", "每月对"),
        ("每年对", "每半年对"),
        ("更换7次", "更换5次"),
        ("两级", "单箱"),
        ("两级", "示例，两级"),
        ("两级", "现有两级"),
        ("两级", "另一台"),
        ("两级", "活性炭装填量为123kg，两级"),
        ("两级", "每年更换8次，两级"),
        ("1.728×7", "1728kg×7"),
        ("1.728×7", "1.728×7.5"),
        ("1.728×7", "1.728×\n1\n7"),
        ("被吸附的有机废气量", "处理装置总废气量"),
        ("被吸附的有机废气量", "含水量"),
        ("6.798t/a", "6.798t/月"),
        ("6.798t/a", "6.798"),
        ("6.798t/a", "6.798t/a×2"),
    ],
)
def test_unsupported_or_ambiguous_operands_skip_balance(before, after):
    _, report = compile_body(BODY.replace(before, after))
    assert not any(r["kind"] == "spent" for r in report["checks"])


def test_separate_passages_not_borrowed_and_unconfirmed_ocr_not_used():
    for flags in (dict(ocr=True), dict(split_page=True)):
        _, report = compile_body(BODY, **flags)
        assert not any(r["kind"] == "spent" for r in report["checks"])
    _, report = compile_body(BODY + BODY.replace("6.798", "13.798"))
    assert sorted(r["status"] for r in report["checks"] if r["kind"] == "spent") == ["conflict", "consistent"]


def test_upload_formula_survives_review_mcp_and_gate(tmp_path):
    with TestClient(application(tmp_path)) as c:
        c.get("/intake")
        upload = c.post(
            "/api/intake",
            headers={"X-Intake": "1"},
            files={"files": ("环评.txt", ("\n".join(HEADER + [BODY])).encode())},
        )
        upload.raise_for_status()
        for _ in range(300):
            state = c.get("/api/intake").json()
            if not state["busy"]:
                break
            time.sleep(0.02)
        assert not state["busy"]
    binding = tmp_path / "active"
    bind(prepare(next(tmp_path.glob("private-intake/*/r1.json"))), binding)
    tools = ReviewTools(binding)
    key = tools.review_projects()["projects"][0]["key"]
    (row,) = [r for r in tools.review_graph(key)["findings"] if "13798" in r["text"]]
    assert "6798" in row["text"] and "未关联排口" in row["text"]
    proof = tools.review_verify(key, row["id"])
    assert proof["status"] != "拒绝"
    assert proof["checks"] == dict(version=True, quote=True, scope=True, calculation=True, standard=None)
