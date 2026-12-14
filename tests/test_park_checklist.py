"""Check only materials present in the authorized project and stage."""

import json

import pytest

from ecoaudit.park_checklist import checklist
from ecoaudit.parser.assets import Asset, AssetIndex


def scope(*lines, stage="acceptance", kind="验收报告", code="A"):
    index = AssetIndex(code, "company.pdf", len(lines), source_sha256="a" * 64)
    for page, line in enumerate(lines, 1):
        if line:
            index.add(Asset(f"{code}-{page}", page, "OCR" if page == 3 else "TXT", line, []))
    return {"codes": [code]}, [dict(code=code, stage=stage, kind=kind, sha256="a" * 64)], {code: index}


def items(report):
    return {r["key"]: r for r in report["materials"]}


def test_one_volume_and_embedded_scan():
    report = checklist(
        *scope(
            "第二部分 验收意见 第20页",
            "竣工环境保护验收监测报告表",
            "某铸件项目竣工环境保护验收意见",
            "其他需要说明的事项",
            "附件3：环评批复",
            "附件4：排污许可证",
            "附件6：危废台账",
            "附件7：废气设施运行台账",
            None,
        )
    )
    result = items(report)
    assert "归档复核" in report["stage"]
    assert report["scope"] == dict(documents=1, pages_without_text=1)
    assert "扫描" in result["opinion"]["status"]
    for key, page in [
        ("monitor", 2),
        ("opinion", 3),
        ("explanation", 4),
        ("approval", 5),
        ("permit", 6),
        ("waste", 7),
        ("operation", 8),
    ]:
        (proof,) = result[key]["evidence"]
        assert proof["page"] == page and proof["id"] == f"A-{page}"
    assert [r["item"] for r in report["article8"]] == list(range(1, 10))
    assert report["article8"][-1]["status"] == "人工补查"
    assert "permit" in report["article8"][4]["leads"]
    assert "已通过" not in json.dumps(report, ensure_ascii=False)


def test_monitoring_draft_not_charged_for_future_opinion():
    report = checklist(
        *scope(
            "验收调查报告", "目录 验收意见......16", "尚未取得排污许可证", "需提供其他需要说明的事项"
        )
    )
    result = items(report)
    assert "待确认" in report["stage"]
    assert "目录" in result["opinion"]["status"]
    assert not result["permit"]["evidence"]
    assert "先不索要" in result["explanation"]["status"]
    assert not any("opinion" in x["leads"] for x in report["article8"])


def test_commissioning_and_registration_precede_monitoring():
    report = checklist(
        *scope(
            "调试前自查",
            "结合产能核实，本项目实行登记管理。",
            "本企业不涉及危险废物管理台账",
            stage="other",
            kind="调试",
        )
    )
    result = items(report)
    assert report["stage"] == "调试前" and not report["article8"]
    assert any("不得调试" in n for n in report["notices"])
    assert "先不索要" in result["monitor"]["status"]
    assert "不直接索证" in result["permit"]["status"]
    assert not result["waste"]["evidence"]


def test_previous_report_and_references_are_not_current_acceptance():
    report = checklist(
        *scope(
            "项目环境影响报告表",
            "现有工程环保验收意见",
            "甲项目验收意见",
            "审查文件名称及文号：关于园区环境影响报告书的批复",
            "在全国排污许可证",
            stage="eia",
            kind="环评",
        )
    )
    assert not report["article8"]
    assert [k for k, v in items(report).items() if v["evidence"]] == ["eia"]


def test_neighbouring_archive_hidden_and_versions_fail_closed():
    project, docs, indexes = scope("活性炭更换记录", stage="acceptance", kind="运行记录")
    _, other, foreign = scope("企业乙验收意见", code="B")
    report = checklist(project, docs + other, indexes | foreign)
    assert report["stage"] == "运行记录复核" and not report["article8"]
    assert "企业乙" not in json.dumps(report, ensure_ascii=False)
    with pytest.raises(ValueError):
        checklist(project, docs, foreign)
    docs[0]["sha256"] = "b" * 64
    with pytest.raises(ValueError):
        checklist(project, docs, indexes)
