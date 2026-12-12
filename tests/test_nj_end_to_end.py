"""南京报告表端到端测试。PDF 路径用环境变量 NJ_PDF 指定，缺失则跳过。"""
import os
from pathlib import Path

import pytest

from ecoaudit.checks import carbon_audit
from ecoaudit.parser.assets import build_index
from ecoaudit.tracer import verify_finding

PDF = os.environ.get("NJ_PDF", str(Path(__file__).parent.parent / "reports" / "南京_转向器项目报告表.pdf"))
pytestmark = pytest.mark.skipif(not Path(PDF).exists(), reason="南京报告表 PDF 不在本机")


@pytest.fixture(scope="module")
def idx():
    return build_index(PDF, "NJ2025")


@pytest.fixture(scope="module")
def res(idx):
    return carbon_audit.run(idx)


def test_conflicts_found(res):
    fills = {c["value"] for c in res["conflicts"]["m_fill_kg"]}
    assert fills == {1080.0, 300.0}
    types = {c["value"] for c in res["conflicts"]["carbon_type"]}
    assert types == {"活性炭纤维", "蜂窝活性炭"}


def test_evidence_locations(res):
    ids = {e["asset_id"] for e in res["finding"]["traceable_evidence"]}
    assert "NJ2025_P034_TBL3-7_R03" in ids        # 削减量
    assert "NJ2025_P049_TBL4-10_R09" in ids       # 一次装填量 300
    assert "NJ2025_P048_TXT_L025" in ids          # m = 1080 kg
    assert "NJ2025_P047_TXT_L028" in ids          # 活性炭纤维


def test_severity_and_gate(res, idx):
    f = res["finding"]
    assert f["severity"] == "HIGH"
    ok, errs = verify_finding(f, idx)
    assert ok, errs


def test_gate_blocks_fabricated_evidence(res, idx):
    import copy
    f = copy.deepcopy(res["finding"])
    f["traceable_evidence"] = [{"asset_id": "NJ2025_P999_TXT_L001", "quote": "x"},
                               {"asset_id": "NJ2025_P049_TBL4-10_R09", "quote": "一次装填量 500"}]
    ok, errs = verify_finding(f, idx)
    assert not ok and len(errs) >= 2


def test_consistency_checks_pass(res):
    assert all(c["pass"] for c in res["consistency_checks"])
