"""Offline original-file fixtures. No dependency on out/, reports/ or network access."""
from copy import deepcopy

import pytest

from ecoaudit.evidence_gate import check_cross_document
from ecoaudit.parser.loader import index_any


def _docs(tmp_path, *, lines=None, title="年产十万套休闲用品技改项目", industry="金属家具制造", city="台州市"):
    # Short excerpts preserve the value-bearing Asset_IDs of the public pair.
    # Hash the actual temporary text originals, never reuse a public PDF hash.
    if lines is None:
        lines = [
            ["1.2m/s。项目涂装车间废气设计风量为 35000m3/h，VOCs 初始浓度约",
             "52.9mg/m3，配套3个活性炭吸附箱，单个箱体活性炭初装量约0.9t（箱内活性",
             "炭填装量约2m3，采用抽屉式结构分层间隔摆放，活性炭容重为400-450kg/m3，",
             "折重约 0.9吨），项目吸附箱活性炭填装量共计为 2.7 吨。项目采用蜂窝活性"],
            ["#根据台州同创环保工程有限公司的废气设计方案，活性炭约每半年更换1",
             "次（视废气情况而定），活性炭总装填质量为4332kg，故年产生量约8.67t，"],
        ]
    indices, originals = {}, {}
    docs = [("AEIA", "建设项目环境影响报告表（污染影响类）", 34, 15),
            ("ASPEC", "竣工环境保护验收监测报告表", 59, 11)]
    for (code, cover, pg, last), content in zip(docs, lines):
        original = tmp_path / (code + ".txt")
        body = ["", "1", cover, "项目名称：" + title, "建设地点：" + city,
                "国民经济行业类别：" + industry, "", str(pg), *([""] * (last - len(content))), *content]
        original.write_text("\n".join(body), encoding="utf-8")
        originals[code] = original
        indices[code], _ = index_any(original, code)
    return indices, originals


def _finding(indices):
    def row(code, suffix, quote, value):
        return dict(project_code=code, asset_id=code + suffix, sha256=indices[code].source_sha256,
                    quote=quote, field="fill_kg", value=value, unit="kg")

    return dict(
        evidence=[row("AEIA", "_P034_TXT_L015", "项目吸附箱活性炭填装量共计为 2.7 吨", 2700),
                  row("ASPEC", "_P059_TXT_L011", "活性炭总装填质量为4332kg", 4332)],
        comparison_scope="project", standard_reference="环办环评函〔2020〕688号 第8条",
        standard_context=dict(region="浙江省", industry="金属家具制造", medium="废气",
                              as_of="2024-11-30", sector_list=False),
        calculation=dict(expression="e1 - e0", result=1632, unit="kg"),
    )


def test_real_ids_and_design_estimate_are_only_project_level(tmp_path):
    docs = _docs(tmp_path)
    finding = _finding(docs[0])
    result = check_cross_document(finding, *docs)
    assert result["passed"] and all(result["checks"].values()), result
    assert result["verified_scope"] == "project"
    first, second = result["verified_evidence"]
    assert (first["value"], second["value"], second["role"]) == (2700, 4332, "设计估算")
    assert "ASPEC_P059_TXT_L010" in second["context_ids"]
    assert result["standard"]["legal_determination"] is None
    assert result["standard"]["missing_for_determination"]
    for overclaim in [dict(major_change=True), dict(comparison_scope="facility"),
                      dict(conclusion="该差额已构成重大变动"), dict(calculation_trace="0+1=9")]:
        assert not check_cross_document({**finding, **overclaim}, *docs)["passed"]


@pytest.mark.parametrize("change", [
    dict(sha256="0"*64), dict(version="其他版本"), dict(sha256=None), dict(quote=None),
    dict(quote="活性炭总装填质量为4332k"), dict(quote="332kg"), dict(quote="活性炭总装填质量为4332"),
    dict(quote="活性炭总装填质量为4.332t"), dict(quote="8.67t"), dict(value=True), dict(value=332),
    dict(unit="t"), dict(stage="eia"), dict(role="实测"), dict(facility_id="TA001"),
    dict(asset_id="AEIA_P034_TXT_L015"), dict(asset_id="ASPEC_P059_TXT_L010"), dict(project_code="../ASPEC"),
])
def test_forged_or_incomplete_source_never_passes(tmp_path, change):
    docs = _docs(tmp_path)
    finding = _finding(docs[0])
    finding["evidence"][1].update(change)
    assert not check_cross_document(finding, *docs)["passed"]


def test_orphan_and_replaced_original(tmp_path):
    indices, paths = _docs(tmp_path)
    finding = _finding(indices)
    assert not check_cross_document(finding, indices, {})["checks"]["version"]
    paths["ASPEC"].write_text("已替换", encoding="utf-8")
    assert not check_cross_document(finding, indices, paths)["checks"]["version"]


def test_independent_calculator_checks_every_item(tmp_path):
    docs = _docs(tmp_path)
    finding = _finding(docs[0])
    valid = finding["calculation"]
    for bad in ["0+1=9", None, [], dict(expression="0+1", result=9, unit="kg"),
                [valid, dict(valid, result=9)], dict(valid, expression="e0 + e0", result=5400)]:
        result = check_cross_document(dict(finding, calculation=bad), *docs)
        assert not result["passed"] and not result["checks"]["calculation"]


@pytest.mark.parametrize("field,value", [
    ("industry", "汽车制造"), ("as_of", "2019-02-28"), ("as_of", "2025-02-29"),
    ("sector_list", True), ("sector_list", None), ("region", "江苏省"), ("medium", "废水"),
])
def test_clause_applicability_requires_matching_context(tmp_path, field, value):
    docs = _docs(tmp_path)
    finding = _finding(docs[0])
    finding["standard_context"][field] = value
    assert not check_cross_document(finding, *docs)["checks"]["standard"]


def test_clause_existence_and_subject(tmp_path):
    docs = _docs(tmp_path)
    finding = _finding(docs[0])
    for ref in ["环办环评函〔2020〕688号 第999条", "环办环评函〔2020〕688号 第6条",
                "DB32/4439-2022 第4.1.1条", "DB44/814-2010", "任意非空字符串", None]:
        assert not check_cross_document(dict(finding, standard_reference=ref), *docs)["checks"]["standard"]


@pytest.mark.parametrize("a,b", [("2022年度", "2023年度"), ("一期工程", "二期工程")])
def test_scope_checks_headings_outside_the_quote(tmp_path, a, b):
    indices, paths = _docs(tmp_path, lines=[
        [a, "TA001废气项目吸附箱活性炭填装量共计为 2.7 吨。"],
        [b, "TA001废气活性炭总装填质量为4332kg。"]])
    finding = _finding(indices)
    finding["comparison_scope"] = "facility"
    for row in finding["evidence"]:
        row["quote"] = indices[row["project_code"]].get(row["asset_id"]).text
    result = check_cross_document(finding, indices, paths)
    assert result["checks"]["quote"] and not result["checks"]["scope"]
    assert any("分期" in error for error in result["errors"])


def test_matching_number_is_not_enough_for_different_projects(tmp_path):
    indices, paths = _docs(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    b, paths_b = _docs(other, title="另一生产线扩建项目")
    indices["ASPEC"], paths["ASPEC"] = b["ASPEC"], paths_b["ASPEC"]
    assert not check_cross_document(_finding(indices), indices, paths)["checks"]["scope"]


@pytest.mark.parametrize("first,second,passed", [("TA001", "TA001", True), ("TA001", "TA002", False),
                                                 ("DA001", "DA001", False), ("TA001", "", False)])
def test_source_facility_cannot_be_invented_or_replaced_by_outlet(tmp_path, first, second, passed):
    lines = [[f"{first}废气项目吸附箱活性炭填装量共计为 2.7 吨。"],
             [f"{second}废气活性炭总装填质量为4332kg。"]]
    docs = _docs(tmp_path, lines=lines)
    finding = _finding(docs[0])
    for row, line in zip(finding["evidence"], lines):
        row["quote"] = line[0]
    finding["comparison_scope"] = "facility"
    result = check_cross_document(finding, *docs)
    assert result["checks"]["quote"], result
    assert result["passed"] is passed, result
    if not passed:
        for r in finding["evidence"]:
            r["facility_id"] = "TA001"
        assert not check_cross_document(finding, *docs)["passed"]


def test_db32_coating_scope_is_independently_supported(tmp_path):
    lines = [[f"DA003工业涂装车间排气筒有组织非甲烷总烃排放浓度为{n}mg/m³。"] for n in (33, 37)]
    docs = _docs(tmp_path, lines=lines, city="泰州市", industry="电子设备制造")
    finding = _finding(docs[0])
    finding.update(standard_reference="DB32/4439-2022 第4.1.1条", comparison_scope="outlet",
                   standard_context=dict(region="江苏省", industry="电子设备制造", as_of="2024-01-02",
                                         medium="废气", mode="有组织", process="工业涂装"))
    for row, n, line in zip(finding["evidence"], (33, 37), lines):
        row.update(field="nmhc_mg_m3", unit="mg/m³", quote=line[0], value=n)
    finding["calculation"].update(result=4, unit="mg/m³")
    result = check_cross_document(finding, *docs)
    assert result["passed"], result
    for override in [dict(mode="无组织"), dict(as_of="2023-09-27"), dict(process="注塑")]:
        altered = deepcopy(finding)
        altered["standard_context"].update(override)
        assert not check_cross_document(altered, *docs)["checks"]["standard"]
    furniture = _docs(tmp_path, lines=lines, city="泰州市")
    finding["standard_context"]["industry"] = "金属家具制造"
    for row in finding["evidence"]:
        row["sha256"] = furniture[0][row["project_code"]].source_sha256
    assert not check_cross_document(finding, *furniture)["checks"]["standard"]


def test_equipment_header_witness_prevents_substituting_the_design_column(tmp_path):
    indices, paths = {}, {}
    for code, title, heading, numbers in [
        ("AEIA", "建设项目环境影响报告表（污染影响类）", "<td>数量</td>", "<td>20</td>"),
        ("ASPEC", "竣工环境保护验收监测报告表", "<td>环评数量</td><td>实际数量</td>", "<td>20</td><td>12</td>"),
    ]:
        path = tmp_path / (code + ".doc")
        path.write_text(
            f'<html><head><meta charset="utf-8"></head><body><p>{title}</p>'
            '<p>项目名称：蓝湾休闲用品技改项目</p><p>建设地点：台州市</p>'
            '<p>国民经济行业类别：金属家具制造</p><p>表2-4 主要生产设备表</p>'
            f'<table><tr><td>设备名称</td><td>单位</td>{heading}</tr>'
            f'<tr><td>冲床</td><td>台</td>{numbers}</tr></table></body></html>',
            encoding="utf-8")
        indices[code], _ = index_any(path, code)
        paths[code] = path
    finding = _finding(indices)
    finding["standard_reference"] = "环办环评函〔2020〕688号 第6条"
    finding["calculation"].update(result=-8, unit="台")
    for row, n in zip(finding["evidence"], (20, 12)):
        asset = next(a for a in indices[row["project_code"]].assets if a.kind == "CELL" and a.text == str(n))
        row.update(field="equipment_count", name="冲床", unit="台", asset_id=asset.asset_id, quote=str(n), value=n)
    result = check_cross_document(finding, indices, paths)
    assert result["passed"], result
    wrong = next(a for a in indices["ASPEC"].assets if a.kind == "CELL" and a.text == "20")
    finding["evidence"][1].update(asset_id=wrong.asset_id, quote="20", value=20)
    finding["calculation"]["result"] = 0
    assert not check_cross_document(finding, indices, paths)["checks"]["quote"]


def test_tracer_and_mcp_use_real_cross_document_ids(tmp_path, monkeypatch):
    from mcp_servers import ecoaudit_mcp as service
    from ecoaudit.tracer import verify_finding
    indices, originals = _docs(tmp_path)
    finding = _finding(indices)
    monkeypatch.setattr(service, "OUT", tmp_path)
    monkeypatch.setattr(service, "REPORTS", tmp_path)
    for code, idx in indices.items():
        idx.to_json(tmp_path / (code + "_assets.json"))
    assert verify_finding(finding, indices=indices, originals=originals) == (True, [])
    assert not verify_finding(finding, indices["AEIA"])[0]
    assert service.t_verify_finding(**finding)["passed"]
    assert service.t_verify_finding("AEIA", finding=finding)["passed"]
    bad = {"expression": "0+1", "result": 9, "unit": "kg"}
    assert not service.t_verify_finding(finding=finding, calculation=bad)["passed"]
    for formula in ("0+1=9", bad, [finding["calculation"], bad]):
        r = service.t_verify_finding(**{**finding, "calculation": formula})
        assert not r["passed"] and not r["checks"]["calculation"]
    originals["ASPEC"].write_text("replaced")
    assert not service.t_verify_finding(**finding)["checks"]["version"]


@pytest.mark.parametrize("bad", [
    "0+1=9", "0＋1＝9", "0+1=1=9", "计算结果 0 + 1 = 9", "1/0=9", "0+1=9 kg",
    {"tool": "add", "formula": "0+1", "result": 9},
    {"tool": "add", "formula": "0+1=9", "inputs": [0, 1]},
    {"tool": "add", "inputs": [0, 1], "result": 9},
    {"tool": "add", "formula": "0+1=1", "result": 9},
    ["0+1=1", "0+1=9"],
])
def test_wrong_arithmetic_never_passes_legacy_tracer(tmp_path, bad):
    from ecoaudit.tracer import verify_finding
    doc = _docs(tmp_path)[0]["AEIA"]
    f = dict(asset_ids=["AEIA_P034_TXT_L013", "AEIA_P034_TXT_L015"], basis="工程核算")
    assert verify_finding({**f, "calculation": "0.1+0.2=0.3"}, doc)[0]
    assert not verify_finding({**f, "calculation": bad}, doc)[0]
    assert not verify_finding({**f, "calculation": "无", "calc": bad}, doc)[0]


def test_arithmetic_uses_only_verified_operands_and_correct_dimensions():
    from ecoaudit.calculation_check import verify_calculations
    values = [dict(value=2700, unit="kg"), dict(value=4332, unit="kg")]
    formula = dict(expression="e1 - e0", result=1632, unit="kg")
    assert not verify_calculations(formula, values)
    for change in [dict(result=1631.9999), dict(unit="g"), dict(result=True), dict(unit="t"),
                   dict(expression="e1 - 2700"), dict(expression="e1-e2"), dict(expression="e0 ** e1"),
                   dict(expression="e0 / (e1 - e1)"), dict(expression="abs(e0 - e1)"),
                   dict(expression="e0/e1 + e1"), dict(expression="e0*e1"), dict(extra="0+1=9")]:
        assert verify_calculations([formula, {**formula, **change}], values)
    assert verify_calculations(formula, [*values, values[1]])
