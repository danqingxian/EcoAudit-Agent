"""Identity may align while a document's scope and numerical claims remain open."""
import pytest

from ecoaudit.equipment import _identity, compare_equipment, cover_identity
from ecoaudit.ontology.graph_store import build_graph, compile_ledger
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.reason.lifecycle import infer_stage, parse_lifecycle
from ecoaudit.reason.major_change import assess_major_change


NAME = "某地设备有限公司车间自动化改造项目"


def doc(code, *lines, ocr=False):
    idx = AssetIndex(code, f"{code}.pdf", 1, source_sha256=code.lower() * 64)
    for n, line in enumerate(lines, 1):
        kind = "OCR" if ocr else "TXT"
        idx.add(Asset(f"{code}_P001_{kind}_L{n:03}", 1, "TXT", line, []))
    return idx


def test_prior_acceptance_in_background_does_not_override_supplement_title():
    a = doc("A", NAME + "环境影响补充分析报告", "上阶段验收监测报告见附件。")
    b = doc("B", NAME[:-3], NAME[-3:] + "（第三阶段）竣工环境保护", "验收报告", ocr=True)
    assert [infer_stage(i) for i in (a, b)] == ["eia", "acceptance"]
    graph = build_graph({"eia": a, "acceptance": b})
    life = compile_ledger(graph).lifecycle
    assert life["project"] == NAME
    info = [d["cover"] for slot in life["stages"] for d in slot["documents"]]
    assert info[0]["document_kind"] == "环境影响补充分析报告"
    assert info[1]["phase"] == "第三阶段"
    assert all(r["scope_review_required"] for r in info)
    assert info[1]["ids"] == [a.asset_id for a in b.assets] == life["project_evidence"]["B"]
    assert compare_equipment(a, b)["stage_evidence"] == info[1]["ids"]
    assert "分期验收，需对齐验收范围" in assess_major_change(graph)["coverage"]["gaps"]
    assert not life["observations"]


def test_change_report_and_opinion_keep_distinct_evidence_without_mutating_source():
    a = doc("A", NAME + "一般变动环境影响分析", NAME + "一般变动环境影响分析", ocr=True)
    b = doc("B", "1/5", "Company: Non-Confidential", NAME, "竣工环境保护验收意见")
    life = parse_lifecycle({"eia": a, "acceptance": b})
    assert life["project_evidence"]["B"] == [s.asset_id for s in b.assets[2:]]
    assert life["stages"][0]["documents"][0]["cover"]["document_kind"] == "一般变动环境影响分析"
    assert life["stages"][-1]["documents"][0]["cover"]["document_kind"] == "竣工环境保护验收意见"
    assert a.assets[0].text == NAME + "一般变动环境影响分析"


@pytest.mark.parametrize("lead", ["详见", "依据", "原环评", "根据《", "参考", "附件："])
def test_citations_are_not_titles(lead):
    idx = doc("A", lead + NAME + "一般变动环境影响分析")
    assert cover_identity(idx) is None
    assert not _identity(idx)


@pytest.mark.parametrize("change", ["owner", "project_number", "project", "phase_in_name", "field"])
def test_equal_or_related_names_do_not_override_conflicts(change):
    left = NAME.replace("车间", "车间一期")
    right = {"project": NAME, "phase_in_name": left.replace("一期", "二期")}.get(change, left)
    a = doc("A", left + "环境影响补充分析报告", "建设单位：某地设备有限公司",
            "项目代码：2201-123456-12-34-123456")
    b = doc("B", right + "（第2阶段）竣工环境保护验收意见",
            "建设单位：其他设备有限公司" if change == "owner" else "建设单位：某地设备有限公司",
            "项目代码：2201-123456-12-34-123457" if change == "project_number" else "",
            "项目名称：另一个项目建设项目" if change == "field" else "")
    with pytest.raises(ValueError, match="项目"):
        parse_lifecycle({"eia": a, "acceptance": b})


def test_previous_name_and_history_do_not_join_distinct_projects():
    a = doc("A", "项目名称：改建机械装配车间项目", "建设单位：新机械设备有限公司",
            "原机械设备有限公司曾建设精密加工项目，现已验收。")
    b = doc("B", "原机械设备有限公司精密加工项目竣工环境保护验收意见")
    with pytest.raises(ValueError, match="项目名称"):
        parse_lifecycle({"eia": a, "acceptance": b})


def test_two_acceptance_documents_cannot_substitute_for_eia():
    a = doc("A", NAME + "竣工环境保护验收报告")
    b = doc("B", NAME + "竣工环境保护验收意见")
    with pytest.raises(ValueError, match="阶段"):
        parse_lifecycle({"eia": b, "acceptance": a})
