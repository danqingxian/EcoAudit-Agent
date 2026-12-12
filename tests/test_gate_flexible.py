"""溯源门禁对智能体常见传参写法的兼容性（Nexent 实测中 evidence/asset_ids 写法曾被误判为“证据不足”）。"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "mcp_servers"))

from ecoaudit.parser.text_report import build_index_from_text  # noqa: E402
from ecoaudit.tracer import check_finding  # noqa: E402

STD = "《建设项目环境影响报告书（表）编制监督管理办法》第二十六条"


@pytest.fixture(scope="module")
def idx():
    from ecoaudit.parser.assets import Asset, AssetIndex
    rows = [
        ("HN2024_P130_TXT_L007", 130, "装填活性炭按 0.4 t 计，一年更换 1 次。"),
        ("HN2024_P227_TXT_L011", 227, "蒸气脱附，活性碳纤维内部的有机物基本挥发出来。"),
        ("HN2024_P131_TBL3.5.4-1_R19", 131, "6 废润滑油"),
        ("HN2024_P183_TBL5.5.2-1_R19", 183, "6 废机油"),
    ]
    return AssetIndex("HN2024", "synthetic", 227, [Asset(k, p, "TXT", t, []) for k, p, t in rows])


@pytest.mark.parametrize("f", [
    {"asset_ids": ["HN2024_P130_TXT_L007", "HN2024_P227_TXT_L011"], "basis": [STD]},
    {"evidence": ["HN2024_P130_TXT_L007", "HN2024_P227_TXT_L011"], "standard_reference": [STD], "calculation": "无"},
    {"evidence": ["HN2024_P131_TBL3.5.4-1_R19（第131页）6 废润滑油", "HN2024_P183_TBL5.5.2-1_R19（P183）：“6 废机油”"],
     "standard_reference": STD},
    {"traceable_evidence": [{"asset_id": "HN2024_P130_TXT_L007", "quote": "装填活性炭按0.4t计，一年更换1次……"},
                            {"asset_id": "HN2024_P227_TXT_L011", "quote": "蒸气脱附，活性碳纤维内部的有机物基本挥发出来"}],
     "standard_reference": [STD]},
])
def test_accepts_agent_styles(idx, f):
    r = check_finding(f, idx)
    assert r["passed"], r["errors"]


def test_still_blocks_fabrication(idx):
    r = check_finding({"traceable_evidence": [{"asset_id": "HN2024_P130_TXT_L007", "quote": "装填活性炭按 0.8 t 计"},
                                              {"asset_id": "HN2024_P999_TXT_L001"}], "standard_reference": STD}, idx)
    assert not r["passed"]
    assert any("引文与原文不符" in e for e in r["errors"]) and any("不存在" in e for e in r["errors"])
    assert "example" in r and r["asset_texts"]["HN2024_P130_TXT_L007"].startswith("装填活性炭")


def test_requires_standard(idx):
    r = check_finding({"asset_ids": ["HN2024_P130_TXT_L007", "HN2024_P227_TXT_L011"]}, idx)
    assert not r["passed"] and any("依据" in e for e in r["errors"])


def test_cycle_tool_units():
    import ecoaudit_mcp as M
    r = M.t_cycle(800, 0.15, 4.05, 32000, 1, removal_eff=0.9)
    assert round(r["cycle_hours"]) == 1029 and r["within_500_hours"] is False and r["within_3_months"] is None
    assert "800 kg" in r["calculation"]
