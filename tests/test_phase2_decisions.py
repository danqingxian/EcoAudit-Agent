"""Independent, synthetic controls for multi-year decisions and equipment matching."""

from copy import deepcopy
from hashlib import sha256

import pytest

from ecoaudit.intake import analyse, review
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.review_gate import verify, anchors, digest

OWNER = "示例科技有限公司"
PROJECT = "橡胶制品生产线改造项目"


def doc(code, *lines, scan=False):
    d = AssetIndex(code, code + ".pdf", 20, source_sha256=sha256(code.encode()).hexdigest())
    for line in lines:
        add(d, 1, line, scan=scan)
    return d


def add(d, page, text, kind="TXT", scan=False, **fields):
    suffix = "_OCR_EMBEDDED_" if scan else "_"
    d.add(Asset(f"{d.project_code}{suffix}{len(d.assets)}", page, kind, text, [], **fields))


def cells(d, *rows):
    for r, line in enumerate(rows, 1):
        for c, value in enumerate(line, 1):
            if value:
                add(d, 5, value, "CELL", row=r, col=c, table="2-3")


def eia(title=PROJECT):
    return doc(
        "E", "建设项目环境影响报告表", "项目名称：" + OWNER + title, "建设单位：" + OWNER, "2023年7月"
    )


def acceptance(title=PROJECT):
    return doc(
        "A",
        title + "竣工环境保护验收监测报告表",
        "建设单位：" + OWNER,
        "2024年9月",
        "批复文号为环审〔2023〕12号。",
    )


def approval(recipient=OWNER, title=PROJECT, code="L"):
    d = doc(
        code,
        "某市生态环境局文件",
        "环审〔2023〕12号",
        "关于" + OWNER + title + "环境影响报告表的批复",
        recipient + "：",
        "项目内设2L密炼机、压延机。",
    )
    add(d, 20, "2023年8月9日")
    return d


def opinion():
    d = doc(
        "N",
        PROJECT,
        "竣工环境保护验收意见",
        "2024年9月3日，" + OWNER + "根据《管理办法》组织验收。",
        OWNER + "选址位于园区。",
    )
    add(d, 2, "原环评中密炼机设备参数为2L；实际建设时，设置的密炼机设备参数为3L。")
    return d


def pair(
    quoted="2000毫升", built="0.003立方米", name="密炼机", qty="1", remark="", twice=False, title=PROJECT
):
    d, s = eia(), acceptance(title)
    cells(d, ["序号", "名称", "数量/台", "规格型号"], ["1", "2L密炼机", "1", "2公升"])
    fields = ["1", name, quoted, "1", built, qty, remark]
    cells(
        s,
        ["序号", "设备名称", "环评/批复", "", "实际建设", "", "备注"],
        ["", "", "规格型号", "数量", "规格型号", "数量"],
        fields,
        *([fields] if twice else []),
    )
    return d, s


def run(*files):
    refs = {i.project_code: i for i in files}
    docs = [analyse(i) for i in files]
    projects, refused = review(docs, refs.__getitem__)
    return projects, refused, docs, refs


def finding(kind, *files):
    projects, refused, docs, refs = run(*files)
    assert not refused and len(projects) == 1
    (row,) = [item for item in projects[0]["checks"] if item.get("kind") == kind]
    return (
        dict(row, id="F", category="materials", quote_digest=digest(list(anchors(row, refs)))),
        refs,
        docs,
    )


def test_four_distinct_documents_volume_replayed_in_litres():
    row, refs, docs = finding("equipment_volume", *pair(), approval(), opinion())
    assert [(x["kind"], x["year"]) for x in docs[2:]] == [("环评批复", 2023), ("验收意见", 2024)]
    assert not docs[2]["facts"] and not docs[3]["facts"]
    assert [(e["code"], e["value"], e["unit"]) for e in row["evidence"]] == [
        ("E", 2, "L"),
        ("A", 3, "L"),
        ("L", 2, "L"),
        ("N", 3, "L"),
    ]
    result = verify(row, refs, docs, {})
    assert result["checks"] == dict(version=True, quote=True, scope=True, calculation=True, standard=None)
    assert result["legal_determination"] is None
    assert "排放增幅" in result["text"]


@pytest.mark.parametrize("tamper", ["volume", "quoted", "unit", "scope", "digest"])
def test_gate_fails_when_replayed_volume_does_not_match(tamper):
    row, refs, docs = finding("equipment_volume", *pair())
    copied = deepcopy(row)
    if tamper == "volume":
        copied["evidence"][1]["value"] = 4
    elif tamper == "quoted":
        copied["volume_replay"]["raw"][1] = "20L"
    elif tamper == "unit":
        copied["volume_replay"]["raw"][2] = "3kg"
    elif tamper == "scope":
        copied["evidence"][0]["scope"] = "另一设备"
    else:
        copied["quote_digest"] = "bad"
    assert verify(copied, refs, docs, {})["status"] == "拒绝"


@pytest.mark.parametrize(
    "parameters",
    [
        {"name": "混炼机"},
        {"name": "4L密炼机"},
        {"qty": "2"},
        {"quoted": "2.7L"},
        {"built": "2L"},
        {"built": "100kg"},
        {"built": "0L"},
        {"remark": "备用"},
        {"twice": True},
        {"title": PROJECT + "（先行）"},
        {"title": "扩建二期工程项目"},
    ],
)
def test_do_not_infer_changes_for_ambiguous_equipment_or_phases(parameters):
    projects, *_ = run(*pair(**parameters))
    assert not any(row.get("kind") == "equipment_volume" for p in projects for row in p["checks"])


def test_letters_are_not_a_substitute_for_an_eia_report():
    row, refs, docs = finding("approval_reference", approval(), acceptance())
    assert verify(row, refs, docs, {})["checks"] == dict(
        version=True, quote=True, scope=True, calculation=None, standard=None
    )
    assert "环审〔2023〕12号" in row["text"]
    assert "环评报告" in run(approval(), acceptance())[0][0]["action"]


def test_same_owner_different_projects_and_mismatched_letter_recipients_are_separate():
    groups, refused, *_ = run(
        eia(), approval(title="电子器件生产项目"), approval_orphan := approval("其他企业有限公司", code="Z")
    )
    assert len(groups) == 3 and refused
    assert not analyse(approval_orphan)["company"]


@pytest.mark.parametrize("prefix", ["根据", "参考资料：", "引自", "受理公示", "拟对"])
def test_citing_a_letter_does_not_create_an_approval(prefix):
    d = doc("C", prefix + "关于" + OWNER + PROJECT + "环境影响报告表的批复", OWNER + "：")
    assert analyse(d)["kind"] != "环评批复"


def test_first_stage_capacity_is_not_realised_output():
    title = "年产500万件塑料零件项目"
    d, s = eia(title), acceptance(title + "（先行）")
    cells(
        s,
        ["设计生产能力", "年产500万件塑料零件", "实际产能", "年产320万件塑料零件", "其他信息", "另行验收"],
    )
    row, refs, docs = finding("production_scope", d, s)
    assert row["capacity_replay"]["built"] == "320"
    assert "先行" in row["text"] and "不代表全年实际产量" in row["text"]
    assert verify(row, refs, docs, {})["checks"]["calculation"] is True
    row["capacity_replay"]["quoted"] = "50"
    assert verify(row, refs, docs, {})["status"] == "拒绝"


@pytest.mark.parametrize(
    "product", ["年产20件塑料零件", "年产20万件汽车零件", "年产20万件塑料零件及其他制品"]
)
def test_product_or_unit_difference_cannot_be_subtracted(product):
    title = "年产500万件塑料零件项目"
    d, s = eia(title), acceptance(title)
    cells(s, ["设计生产能力", "年产500万件塑料零件", "实际产能", product])
    assert not any(row.get("kind") == "production_scope" for row in run(d, s)[0][0]["checks"])


def test_scanned_cover_can_use_labelled_printed_project_field_with_two_owner_declarations():
    d = doc("S", "建设项目环境影响报告表", "建设单位（盖章）：示例料技有限公司", scan=True)
    add(d, 13, "建设项目名称 " + OWNER + PROJECT, "ROW")
    add(d, 9, "二、我单位受" + OWNER + "（建设单位）的委托，主持编制", scan=True)
    assert not analyse(d)["company"]
    add(d, 10, "我单位" + OWNER + "（统一社会信用代码……）", scan=True)
    found = analyse(d)
    assert found["company"] == OWNER and found["project"] == OWNER + PROJECT
    assert any("封面转写" in note for note in found["warnings"])


def test_late_owner_declaration_needs_the_exact_project_and_separate_owner_documents():
    d = doc("D", "建设项目环境影响报告表", "项目名称：" + PROJECT, scan=True)
    d.n_pages = 200
    add(d, 2, "我单位（" + OWNER + "）委托贵司承担“橡胶制品生产线", scan=True)
    add(d, 10, "我单位" + OWNER + "（统一社会信用代码：123）", scan=True)
    add(d, 178, OWNER + "（以下简称“建设单位”）拟投资500万元。")
    add(d, 178, "建设“同名扩建项目”")
    assert not analyse(d)["company"]
    add(d, 178, "并建设“" + PROJECT + "”")
    assert analyse(d)["company"] == OWNER


def test_masked_owner_cannot_be_reconstructed_from_an_environmental_consultant():
    d = doc("S", "建设项目环境影响报告表", "项目名称：" + PROJECT, "建设单位（盖章）：某市新能", scan=True)
    add(d, 4, "本单位某地生态环境科技有限公司（统一社会信用代码……）", scan=True)
    add(d, 5, "建设单位应当为本项目承担责任。")
    assert not analyse(d)["company"]


def drainage(
    old="清洗废水和生活污水通过管道进入综合调节池。",
    quote=None,
    new="项目废水防治措施改为生活污水进入综合调节池，清洗废水、抛光废水进入预处理池。",
    phase="",
    second=None,
):
    d, s = eia(), acceptance(PROJECT + phase)
    cells(d, ["名称", "建设情况"], ["排水", old], ["其他", second])
    cells(
        s,
        ["项目", "环评建设内容", "实际建设内容"],
        ["排水", quote if quote is not None else old, "见变动说明"],
        ["变动说明", "", new],
    )
    return d, s


def test_route_requires_two_document_three_place_match():
    row, refs, docs = finding("wastewater_route", *drainage())
    assert [e["scope"] for e in row["evidence"]] == ["清洗废水"] * 3
    assert [e["value"] for e in row["evidence"]] == ["综合调节池", "综合调节池", "预处理池"]
    assert verify(row, refs, docs, {})["checks"]["scope"] is True
    row["evidence"][2]["scope"] = "生活污水"
    assert verify(row, refs, docs, {})["status"] == "拒绝"


@pytest.mark.parametrize(
    "overrides",
    [
        {"new": "清洗废水进入预处理池。"},
        {"new": "项目废水防治措施拟改为清洗废水进入预处理池。"},
        {"new": "项目废水防治措施改为清洗废水进入综合调节池。"},
        {"new": "项目废水防治措施改为喷淋废水进入预处理池。"},
        {"new": "项目废水防治措施改为清洗废水进入调节池，清洗废水进入预处理池。"},
        {"quote": "清洗废水排至另一调节池。"},
        {"second": "清洗废水排至沉淀池。"},
        {"old": "原有工程清洗废水排至综合调节池。"},
        {"phase": "（一期）"},
    ],
)
def test_no_route_conflict_on_design_only_plans_other_wastewater_or_multiple_destinations(overrides):
    projects, *_ = run(*drainage(**overrides))
    assert not any(row.get("kind") == "wastewater_route" for p in projects for row in p["checks"])


def solid_tables(
    *, second="2022年3月至5月实际产生量（t）", material="废滤芯", step="废气处理", value="0.035", dup=False
):
    d = acceptance()
    for table, scope, item, process, head, actual in [
        ("5-4", "本项目", "废滤芯", "废气处理", "2022年3-5月实际产生量（kg）", "35"),
        ("6-1", "全厂", material, step, second, value),
    ]:
        add(d, 8, "表" + table + " " + scope + "固体废物统计", "TBL", table=table)
        add(d, 8, "序号 固废名称", "TBL", table=table)
        headers = ["固废名称", "产生工序", "环评预测产生量(t/a)", head, "预计达产时年产生量（t/a）"]
        values = [item, process, "35", actual, "0.035"]
        for r, line in enumerate([headers, values] + ([values] if dup and table == "6-1" else []), 1):
            for c, field in enumerate(line, 1):
                add(d, 8, field, "CELL", table=table, row=r, col=c)
    return d


@pytest.mark.parametrize("amount,equal", [("0.035", True), ("0.0351", False)])
def test_dated_actual_type_and_scope_preserved(amount, equal):
    row, refs, docs = finding("period_repeat", solid_tables(value=amount))
    assert row["period_replay"]["same"] is equal
    assert "本项目" in row["text"] and "全厂" in row["text"] and "不能直接相加" in row["text"]
    assert [e["unit"] for e in row["evidence"]] == ["kg", "t"]
    assert verify(row, refs, docs, {})["checks"]["calculation"] is True
    row["period_replay"]["same"] = not equal
    assert verify(row, refs, docs, {})["status"] == "拒绝"


@pytest.mark.parametrize(
    "override",
    [
        {"second": "年产生量(t/a)"},
        {"second": "2022年3-5月预测产生量(t)"},
        {"second": "2022年3-5月实际产生量(t/a)"},
        {"second": "2022年4-5月实际产生量(t)"},
        {"second": "2021年3-5月实际产生量(t)"},
        {"second": "2022年5-3月实际产生量(t)"},
        {"material": "废滤袋"},
        {"step": "污水处理"},
        {"value": "/"},
        {"dup": True},
    ],
)
def test_do_not_compare_forecasts_annual_rates_periods_or_duplicate_scopes(override):
    groups, *_ = run(solid_tables(**override))
    assert not any(r.get("kind") == "period_repeat" for p in groups for r in p["checks"])


def incomplete_cover(*, citation=PROJECT, body_owner=OWNER, conclusion=True, declaration=True):
    d = doc("B", OWNER)
    add(d, 2, "建设单位：" + OWNER)
    add(d, 3, "目录")
    add(d, 3, "表六 验收监测内容……16")
    add(d, 3, "表七 生产工况及验收监测结果……18")
    if conclusion:
        add(d, 3, "表八 验收监测结论及建议……19")
    add(d, 3, "附件1 竣工环境保护验收监测报告")
    add(d, 4, PROJECT)
    add(d, 4, body_owner)
    add(d, 6, "企业委托编制《" + OWNER + citation[:3])
    add(d, 6, citation[3:] + "环境影响报告表》，2022年经审批。")
    if declaration:
        add(d, 6, "本次竣工环保设施验收为先行阶段验收。")
    return analyse(d)


def test_sparse_cover_acceptance_uses_both_body_and_exact_eia_citation():
    d = incomplete_cover()
    assert (d["company"], d["project"], d["stage"], d["kind"], d["phase"]) == (
        OWNER,
        PROJECT,
        "acceptance",
        "验收报告",
        "先行",
    )
    assert d["year"] is None
    assert {"B_7", "B_8", "B_9", "B_10", "B_11"} <= set(d["identity_ids"])
    assert "B_6" not in d["identity_ids"]


@pytest.mark.parametrize(
    "settings",
    [
        {"body_owner": "别家实业有限公司"},
        {"citation": "另一个改造项目"},
        {"conclusion": False},
        {"declaration": False},
    ],
)
def test_sparse_cover_never_uses_attachments_or_another_project_as_identity(settings):
    d = incomplete_cover(**settings)
    assert d["stage"] == "unknown" and not d["project"] and not d["phase"]


def annual_report(
    *,
    scope="全厂",
    period="2022年3-5月",
    item="废滤芯",
    month="3-5月",
    actual="0.035",
    annual="0.041",
    connect="折算达产时年产生量为",
    distance=1,
    other=False,
    dup=False,
):
    d = solid_tables(dup=dup)
    if other:
        add(d, 8, "表6-2 其他项目", "TBL", table="6-2")
    add(d, 8 + distance, "注：" + period + "期间，" + scope + "产量为5吨。①" + item + "：据现场调查，")
    add(d, 8 + distance, month + "企业产生" + item + actual + "吨，" + connect)
    add(d, 8 + distance, annual + "吨。")
    return d


def test_annual_note_only_contrasts_explicit_annual_statements():
    row, refs, docs = finding("annual_note", annual_report())
    assert [e["page"] for e in row["evidence"]] == [8, 9]
    assert [e["value"] for e in row["evidence"]] == ["0.035", "0.041"]
    assert all("全厂" in e["scope"] and "达产年" in e["scope"] for e in row["evidence"])
    checked = verify(row, refs, docs, {})
    assert checked["checks"] == dict(version=True, quote=True, scope=True, calculation=None, standard=None)
    assert checked["status"] == "原文已核，判断待补证" and checked["legal_determination"] is None
    row["evidence"][1]["value"] = "0.042"
    assert verify(row, refs, docs, {})["status"] == "拒绝"


@pytest.mark.parametrize(
    "change",
    [
        {"scope": "本项目"},
        {"scope": ""},
        {"period": "2021年3-5月"},
        {"month": "4-5月"},
        {"month": "2020年3-5月"},
        {"item": "废滤布"},
        {"actual": "0.03"},
        {"annual": "0.0350"},
        {"connect": "环评预测产生量为"},
        {"connect": "期间实际产生量为"},
        {"distance": 2},
        {"other": True},
        {"dup": True},
    ],
)
def test_ignore_unbound_or_nonannual_footnotes(change):
    projects, *_ = run(annual_report(**change))
    assert not any(r.get("kind") == "annual_note" for p in projects for r in p["checks"])
