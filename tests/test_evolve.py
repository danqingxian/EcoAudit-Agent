"""场景三：通报驱动的规则进化。现场材料可选，缺文件时跳过本组集成测试。"""
import os
from pathlib import Path

import pytest

from ecoaudit.evolve import rules as R
from ecoaudit.evolve.notice import parse_notice
from ecoaudit.evolve.scenario import wording_checks
from ecoaudit.parser.assets import add_struct_tables, build_index

REP = Path(os.getenv("ECOAUDIT_TEST_REPORTS", Path(__file__).parent.parent / "reports"))
NOTICE = REP / "重庆_2025第二批环评质量抽查通报.doc"
POS = REP / "铜梁_拟批准环评信息公示表_2025-03-07.pdf"
pytestmark = pytest.mark.skipif(not (NOTICE.exists() and POS.exists()),
                                reason="缺少通报/公示表")


@pytest.fixture(scope="module")
def setup():
    nt = parse_notice(NOTICE)
    it = nt["items"][0]
    meta = {"id": "R-T-01", "title": nt["title"], "date": nt["date"], "item": 1, "project": it["project"],
            "quote": it["problem"], "basis": ""}
    pos = build_index(POS, "CQTL2025")
    add_struct_tables(pos, POS)
    return nt, it, meta, pos


def test_notice(setup):
    nt, it, *_ = setup
    assert nt["date"] == "2025年8月29日" and len(nt["items"]) == 8
    assert "TP" in it["problem"] and it["approval_no"] == "渝（铜）环准〔2025〕14号"


def test_hypotheses_and_verify(setup):
    _, it, meta, pos = setup
    hyps = R.propose_hypotheses(it["problem"], meta)
    assert len(hyps) == 2 and "表调" in hyps[0].scope["process_any"] and "三聚磷酸钠" in hyps[1].scope["material_any"]
    v = R.verify(hyps, pos, [])
    assert v["per_rule"]["R-T-01-H1"]["positive"]["status"] == "UNKNOWN"
    assert all(R.accept(v, h.rule_id)[0] == "待验证" for h in hyps)
    assert v["per_rule"]["R-T-01-H2"]["positive"]["status"] == "UNKNOWN"


def test_wording(setup):
    *_, pos = setup
    w = wording_checks(pos)
    assert w and "生活垃圾" in w[0]["conclusion"]
