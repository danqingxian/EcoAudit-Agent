"""淮南报告书（文本版）端到端测试。路径用环境变量 HN_TXT 指定，缺失则跳过。"""
import os
from pathlib import Path

import pytest

from ecoaudit.cli import run_text

TXT = os.environ.get("HN_TXT", str(Path(__file__).parent.parent / "reports" / "淮南_集中涂装中心报告书.txt"))
pytestmark = pytest.mark.skipif(not Path(TXT).exists(), reason="淮南报告书文本不在本机")


@pytest.fixture(scope="module")
def result():
    return run_text(TXT, "HN2024")


def test_routing(result):
    _, routing, *_ = result
    core = {c["num"]: (c["page_start"], c["page_end"]) for c in routing["core"]}
    assert core["3"][0] == 52 and core["5.5"][0] == 183 and core["6"][0] == 225
    assert routing["pages_parsed"] < 0.5 * routing["pages_total"]


def test_six_plan_items(result):
    _, _, findings, blocked, passes = result
    cats = {f["category"] for f in findings}
    assert not blocked
    assert any("运行方式" in c for c in cats)
    assert any("废过滤棉" in c for c in cats)
    assert any("喷塑线活性炭" in c for c in cats)
    assert any("代码不一致" in c for c in cats)
    assert any("清单" in c for c in cats)
    assert passes and passes[0]["pass"]          # 漆料平衡通过


def test_numbers(result):
    _, _, findings, _, _ = result
    f = next(f for f in findings if "喷塑线活性炭" in f["category"])
    hrs = [s["cycle_hours"] for s in f["calculation_trace"]["scenarios"]]
    assert 1029 in hrs and 686 in hrs
    g = next(f for f in findings if "废过滤棉" in f["category"])
    assert "11.948" in g["conclusion"]
