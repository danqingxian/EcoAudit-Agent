"""Alternative labels, order, units and negative controls for report-based checks."""

from ecoaudit.intake import analyse
from ecoaudit.ontology.intake_graph import compile_review
from ecoaudit.intake_plans import calendar_plan, labelled_equations, replacement_plans
from ecoaudit.parser.assets import Asset, AssetIndex


def text_index(*entries):
    idx = AssetIndex("CASE", "example.pdf", 17, source_sha256="e" * 64)
    idx.add(Asset("CASE_P001_TXT_L001", 1, "TXT", "建设项目环境影响报告表", []))
    for i, (page, text) in enumerate(entries):
        idx.add(Asset(f"CASE_P{page:03d}_TXT_L{i + 2:03d}", page, "TXT", text, []))
    return idx


def compiled(idx):
    doc = analyse(idx)
    _, view = compile_review([doc], {idx.project_code: idx})
    return view["checks"]


def test_adopted_calendar_plan_across_pages_conflict_not_suppressed():
    idx = text_index(
        (6, "本工程选用活性炭吸附系统总填装量为0.35吨，按设计测算可用200天。"),
        (7, "依据运行方案，本工程计划每6个月更换1次活性炭，"),
        (7, "全年需用活性炭720kg/年。"),
    )
    checks = compiled(idx)
    assert len(checks) == 1
    row = checks[0]
    assert row["status"] == "conflict"
    assert row["formula"]["values"] == [350, 2, 720]
    assert row["formula"]["result"] == 700
    assert {e["page"] for e in row["evidence"]} == {6, 7}


def test_calendar_rejects_second_device_or_gap_or_only_limit():
    fill = (2, "本工程采用活性炭吸附设施的装填量为250kg。")
    adopted = (3, "本工程每2个月更换一次活性炭，共需活性炭1.5t/a。")
    assert len(list(calendar_plan(text_index(fill, adopted)))) == 3
    for rows in [
        (fill, (3, "参考文件要求活性炭更换周期不超过2个月。")),
        (fill, (3, "另有TA008治理废气。"), adopted),
        (fill, (2, "本工程采用活性炭吸附设施的装填量为180kg。"), adopted),
        (fill, (9, adopted[1])),
    ]:
        assert not list(calendar_plan(text_index(*rows)))


def test_annotated_equation_requires_mass_unit_and_keeps_inconsistent_result():
    first = (8, "本工程废活性炭年产生量=300kg（活性炭填装量）")
    second = (8, "×2（活性炭年更换次数）+0.052（有机物吸附量）=0.666吨/年。")
    assert not list(labelled_equations(text_index(first, second)))
    assert not list(labelled_equations(text_index(first, second, (8, "0.050吨/年（有机物吸附量）。"))))
    assert not list(labelled_equations(text_index(first, second, (9, "0.052吨/年（有机物吸附量）。"))))
    idx = text_index(first, second, (8, "校核原文为0.052吨/年（有机物吸附量）。"))
    row = compiled(idx)[0]
    assert row["status"] == "conflict"
    assert row["formula"]["values"] == [300, 2, 52, 666]
    assert row["formula"]["result"] == 652
    assert all(not e["outlet"] for e in row["evidence"])


def plan_table(title, headers, values):
    idx = text_index()
    base = "CASE_P008_TBL3-9"
    idx.add(Asset(base + "_CAP", 8, "TBL", title, [], "3-9", title, 0))
    for row, fields in enumerate((headers, values), 1):
        for col, txt in enumerate(fields, 1):
            idx.add(Asset(f"{base}_R{row}C{col}", 8, "CELL", txt, [], "3-9", title, row, col))
    return idx


def test_named_columns_in_other_orders_do_not_treat_volume_as_mass():
    headers = ["年用炭量（kg）", "排口编号", "年更换次数（次）", "单级装填量m³", "活性炭总重量（吨）"]
    vals = ["1500", "DA017", "6", "0.7", "0.25"]
    title = "活性炭年度计划"
    idx = plan_table(title, headers, vals)
    row = compiled(idx)[0]
    assert row["formula"]["values"] == [250, 6, 1500]
    assert row["status"] == "consistent"
    assert all(e["outlet"] == "DA017" for e in row["evidence"])
    assert not list(replacement_plans(plan_table(title, headers[:-1], vals[:-1])))
    assert not list(replacement_plans(plan_table("原有活性炭用量", headers, vals)))
    assert not list(replacement_plans(plan_table(title, headers, ["1500", "FQ-8-", "6", "0.7", "0.25"])))
    assert not list(
        replacement_plans(plan_table(title, [*headers[:2], "年新增更换次数", *headers[3:]], vals))
    )
