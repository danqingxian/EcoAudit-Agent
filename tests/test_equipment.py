"""Equipment contracts from wholly synthetic ledgers. No reports, network or models."""
import pytest

from ecoaudit.equipment import compare_equipment
from ecoaudit.parser.assets import Asset, AssetIndex

PROJECT = "青云机电设备制造项目"


def _document(code, columns, *rows, headings=None, caption="主要设备一览表", prose=()):
    idx = AssetIndex(code, f"{code}.pdf", 12, source_sha256=("a" if code == "EIA" else "b") * 64)
    if headings is None:
        headings = [("TXT", "项目名称：" + PROJECT)]
    for i, (kind, text) in enumerate(headings):
        idx.add(Asset(f"{code}_TITLE_{i}", 1, kind, text, [10, 30 + 15*i, 260, 44 + 15*i]))
    page = 8 if code == "EIA" else 6
    for i, text in enumerate(prose):
        idx.add(Asset(f"{code}_NOTE_{i}", page - 1, "TXT", text, []))
    idx.add(Asset(f"{code}_CAP", page, "TXT", "表 2-1 " + caption, [],
                  table="2-1", table_title=caption))
    for r, values in enumerate([columns, *rows], 1):
        for c, value in enumerate(values, 1):
            if value is not None:  # merged or absent cells have no independent asset
                idx.add(Asset(f"{code}_R{r}C{c}", page, "CELL", str(value), [],
                              table="2-1", row=r, col=c))
    return idx


def _eia(**kwargs):
    return _document("EIA", ["设备名称", "数量（台）"], ["磨床", 3], **kwargs)


def _spec(**kwargs):
    return _document("ACC", ["设备名称", "环评数量", "实际数量"], ["磨床", 3, "3台"], **kwargs)


def _only(eia, spec):
    row, = compare_equipment(eia, spec)["rows"]
    return row


@pytest.mark.parametrize("owner", ["蓝湖通用机械厂", "其他通用机械厂", ""])
def test_exact_factory_prefix(owner):
    eia = _eia(headings=[("TXT", "项目名称：" + PROJECT), ("ROW", "建设单位 " + owner)])
    spec = _spec(headings=[("TXT", "项目名称：蓝湖通用机械厂" + PROJECT), ("TXT", "建设单位：蓝湖通用机械厂")])
    assert bool(compare_equipment(eia, spec)["rows"]) == (owner == "蓝湖通用机械厂")


@pytest.mark.parametrize("second,expected", [("M2", "consistent"), ("M1", "insufficient"), ("合计", "insufficient")])
def test_vertically_merged_name_needs_distinct_model_subrows_and_unit_witness(second, expected):
    eia = _document("EIA", ["设备名称", "型号", "数量(台/套)"], ["循环泵", "M1、M2", 3])
    acc = _document("ACC", ["设备名称", "设备型号/规格", "环评数量(台套)", "实际数量(台套)"],
                    ["循环泵", "M1", 1, 1], [None, second, 2, 2])
    for cell in acc.assets:
        if cell.kind == "CELL":
            cell.bbox = [cell.col*10, cell.row*10, cell.col*10+10, 40 if cell.text == "循环泵" else cell.row*10+10]
    row = _only(eia, acc)
    assert row["status"] == expected
    if expected == "consistent":
        assert row["spec"]["value"] == 3 and row["spec"]["quantity_ids"] == ["ACC_R2C4", "ACC_R3C4"]
    else:
        assert row["spec"]["value"] is None


def test_model_mismatch_preserves_acceptance_change_without_joining():
    eia = _document("EIA", ["设备名称", "型号", "数量(台)"], ["折边机", "M1", 2])
    acc = _document("ACC", ["设备名称", "型号", "环评数量", "实际数量(台)", "备注"], ["折边机", "M2", 2, 3, "多1台"])
    row = _only(eia, acc)
    assert row["status"] == "insufficient" and row["delta"] is None and "+1 台" in row["reason"]


@pytest.mark.parametrize("serial,shift,missing,expected", [(1, 0, False, 2), (2, 0, False, 0),
                                                          (1, 6, False, 0), (1, 0, True, 0)])
def test_header_alone_at_page_foot(serial, shift, missing, expected):
    eia = _document("EIA", ["序号", "设备名称", "型号", "数量（台/套）"])
    for c in eia.assets:
        if c.kind == "CELL":
            c.bbox = [c.col*30, 730, c.col*30+30, 748]
    for r, name in enumerate(["折边机", "卷板机"], 1):
        for col, text in enumerate([str(serial+r-1), name, "/", "3"], 1):
            if missing and col == 3:
                continue
            x = col*30+shift
            eia.add(Asset(f"EIA_P009_R{r}C{col}", 9, "CELL", text, [x, 50+20*r, x+30, 70+20*r],
                          "p9-1", row=r, col=col))
    acc = _document("ACC", ["序号", "设备名称", "环评数量(台)", "实际数量(台)"],
                    [1, "折边机", 3, 2], [2, "卷板机", 3, 3],
                    ["序号", "原料名称", "环评用量", "现场耗量"], [1, "钢材", 200, 220],
                    headings=[("TXT", "项目名称：" + PROJECT + "（先行）")])
    result = compare_equipment(eia, acc)
    assert len(result["rows"]) == expected
    if expected:
        assert result["counts"] == {"different": 1, "consistent": 1} and "部分建设阶段" in result["note"]
        assert all(row["eia"]["page"] == 9 for row in result["rows"])
        assert {"EIA_R1C4", "EIA_P009_R1C4"} <= set(result["rows"][0]["eia"]["ids"])


@pytest.mark.parametrize("headings", [
    [("TXT", PROJECT + "竣工环境保护验收监测报告表")],
    [("TXT", "青云机电"), ("TXT", "设备制造项目"), ("TXT", "竣工环境保护验收监测报告表")],
    [("ROW", "建设项目名称 " + PROJECT)],
])
def test_title_and_evidence_are_grounded_in_each_file(headings):
    eia = _eia(headings=[("TXT", "项目名称：青云 机电"), ("TXT", "设备制造项目")])
    spec = _spec(headings=headings)
    result = compare_equipment(eia, spec)
    assert result["status"] == "consistent" and result["project"] == PROJECT
    for idx, ids in zip((eia, spec), result["project_evidence"], strict=True):
        assert ids and all(idx.exists(aid) for aid in ids)


@pytest.mark.parametrize("headings", [
    [],
    [("TXT", "项目名称：青云机电设备扩建项目")],
    [("TXT", "项目名称：" + PROJECT), ("TXT", "项目名称：另一制造项目")],
    [("TXT", "类比资料见《" + PROJECT + "竣工环境保护验收报告》")],
])
def test_missing_ambiguous_or_unrelated_title_does_not_join(headings):
    result = compare_equipment(_eia(), _spec(headings=headings))
    assert result["status"] == "insufficient" and not result["rows"] and result["reason"]


@pytest.mark.parametrize("field,value", [
    ("project_code", "EIA"), ("source_sha256", "a" * 64), ("source_sha256", None),
])
def test_distinct_archive_and_file_identities_are_required(field, value):
    spec = _spec()
    setattr(spec, field, value)
    result = compare_equipment(_eia(), spec)
    assert result["status"] == "insufficient" and not result["rows"]


def test_planned_after_move_and_observed_zero_take_precedence():
    eia = _document("EIA", ["设备名称", "原有", "增减量", "迁建后", "单位"],
                    ["磨床", 5, -2, 3, "台"])
    spec = _document("ACC", ["设备名称", "环评数量", "实际数量", "备注"],
                     ["磨床", 3, "０ 台", "与环评一致"])
    row = _only(eia, spec)
    assert row["status"] == "different" and row["delta"] == -3
    assert row["eia"]["value"] == 3 and row["spec"]["value"] == 0
    assert row["spec"]["design"] == 3 and not row["design_conflict"]
    for key, doc, page, col in (("eia", eia, 8, 4), ("spec", spec, 6, 3)):
        item = row[key]
        assert (item["page"], item["table"], item["row"]) == (page, "2-1", 2)
        assert f"{doc.project_code}_R2C{col}" in item["ids"]
        assert all(doc.exists(aid) for aid in item["ids"])


def test_change_clause_keeps_separate_evidence_and_does_not_rescore_the_row():
    spec = _document("ACC", ["设备名称", "型号", "实际数量", "备注"],
                     ["磨床", "配备4台风机", "3台", "与环评基本一致，风机数量减少至 ２ 台。联系人张某，12345678900"])
    result = compare_equipment(_eia(), spec)
    row, = result["rows"]
    note = row["spec"].pop("change_note")
    assert note["excerpt"] == "风机数量减少至2台" and "核实" in note["reminder"]
    assert note["id"] == "ACC_R2C4" and note["id"] not in row["spec"]["ids"]
    assert "张某" not in str(note) and "12345678900" not in str(note)
    assert result["counts"] == {"consistent": 1} and row["delta"] == 0
    spec.get(note["id"]).text = "一致"
    assert result == compare_equipment(_eia(), spec)


@pytest.mark.parametrize("note", ["未减少至2台", "计划新增2台", "联系人张某改为1台", "新增12345678台", "与环评一致"])
def test_unconfirmed_or_personal_notes_are_not_copied(note):
    spec = _document("ACC", ["设备名称", "实际数量", "备注"], ["磨床", "3台", note])
    assert "change_note" not in _only(_eia(), spec)["spec"]


def test_acceptance_design_conflict_needs_review_even_if_actual_matches():
    spec = _document("ACC", ["设备名称", "设计数量", "实际数量"], ["磨床", 9, "3台"])
    result = compare_equipment(_eia(), spec)
    row, = result["rows"]
    assert row["design_conflict"] and row["delta"] == 0
    assert result["status"] == "review"


@pytest.mark.parametrize("titles", [
    ["环评数量", "设计数量"], ["环评数量", "实际型号"], ["验收功率", "生产能力"],
    ["实际数量", "实建数量"], ["设备编号", "验收备注"],
    ["实际运行时间", "验收日期"], ["环评数量", "实际新增数量"],
])
def test_no_fallback_to_design_or_ambiguous_fields(titles):
    spec = _document("ACC", ["设备名称", *titles], ["磨床", "3台", "3台"])
    result = compare_equipment(_eia(), spec)
    assert result["status"] == "insufficient" and not result["rows"]


def test_output_capacity_is_not_equipment_count():
    eia = _document("EIA", ["设备名称", "设计产能", "单位"], ["磨床", 3, "台"])
    assert not compare_equipment(eia, _spec())["rows"]


def test_split_observed_header_prefers_the_actual_name_and_count():
    acc = _document("ACC", ["设备名称", "环评数量（台）", "实际情况"],
                    [None, None, "设备名称", "数量（台）"], ["磨床", 3, "磨床", 4])
    acc.get("ACC_R1C3").bbox = [50, 40, 150, 60]
    acc.get("ACC_R2C3").bbox = [50, 60, 100, 80]
    acc.get("ACC_R2C4").bbox = [100, 60, 150, 80]
    row = _only(_eia(), acc)
    assert row["delta"] == 1 and row["spec"]["quantity_id"] == "ACC_R3C4"
    assert {"ACC_R1C3", "ACC_R2C4", "ACC_R3C3"} <= set(row["spec"]["ids"])
    acc.get("ACC_R3C3").text = "冲压机"
    assert compare_equipment(_eia(), acc)["counts"] == {"insufficient": 2}


@pytest.mark.parametrize("data,ok", [("1 磨床 台 3 2", True), ("1 磨床 台 3", False),
                                     ("1 磨床 套 3 2", False), ("2 磨床 台 3 2", False)])
def test_borderless_table(data, ok):
    acc = AssetIndex("ACC", "acc.pdf", 4, source_sha256="b"*64)
    for n, text in enumerate(["项目名称：《"+PROJECT+"》", "序号 生产设备名称 单位 环评设计 实际建设", data]):
        acc.add(Asset(str(n), 2, "TXT", text, []))
    result = compare_equipment(_eia(), acc)
    assert (result["status"] == "review") == ok
    if ok:
        assert result["rows"][0]["spec"]["quantity_id"] == "2"


def test_merged_column_headers_keep_parent_and_child_evidence():
    spec = _document("ACC", ["名称", "环评阶段", "验收阶段"],
                     [None, "数量", "数量"], ["磨床", "3台", "５.０ 台"])
    row = _only(_eia(), spec)
    assert row["delta"] == 2 and row["spec"]["design"] == 3
    assert {"ACC_R1C3", "ACC_R2C3", "ACC_R3C3"} <= set(row["spec"]["ids"])


@pytest.mark.parametrize("caption", ["原有设备一览表", "监测仪器设备表", "设备噪声源强表"])
def test_old_or_unrelated_schedule_rejected(caption):
    assert not compare_equipment(_eia(caption=caption), _spec())["rows"]


@pytest.mark.parametrize("value", [None, "—", "1~3台", "1 2台", "1.2台", "约3台", "3套", "3"])
def test_unknown_count_or_incompatible_units_do_not_create_a_delta(value):
    spec = _document("ACC", ["设备名称", "环评数量", "实际数量"], ["磨床", "3台", value])
    row = _only(_eia(), spec)
    assert row["status"] == "insufficient" and row["delta"] is None


def test_conflicting_inline_and_column_units_are_not_substituted():
    spec = _document("ACC", ["设备名称", "实际数量（台）"], ["磨床", "3套"])
    row = _only(_eia(), spec)
    assert row["status"] == "insufficient" and row["delta"] is None


@pytest.mark.parametrize("model,expected", [("A-5*2", "consistent"), ("A-5*3", "insufficient")])
def test_equipment_model_uses_exact_normalized_match(model, expected):
    eia = _document("EIA", ["设备名称", "规格型号", "数量"], ["磨床", "Ａ-５×２", "3台"])
    spec = _document("ACC", ["设备名称", "型号", "实际数量"], ["磨床", model, "3台"])
    assert _only(eia, spec)["status"] == expected


def test_one_sided_names_remain_separate_not_zero_filled():
    spec = _document("ACC", ["设备名称", "实际数量"], ["烘箱", "3台"])
    result = compare_equipment(_eia(), spec)
    assert result["counts"] == {"insufficient": 2}
    assert {r["name"] for r in result["rows"]} == {"烘箱", "磨床"}
    for row in result["rows"]:
        assert (row["eia"] is None) != (row["spec"] is None)
        assert row["delta"] is None


def test_duplicate_names_preserve_candidates_without_adding_quantities():
    spec = _document("ACC", ["设备名称", "实际数量"], ["磨床", "1台"], ["磨 床", "2台"])
    row = _only(_eia(), spec)
    assert row["status"] == "insufficient" and not row.get("delta")
    assert [r["value"] for r in row["candidates"][1]] == [1, 2]


def _phase(prose):
    eia = _document("EIA", ["设备名称", "单位", "现有工程", "本次技改增减", "技改后"],
                    ["风机", "套", 5, 2, 7], caption="技改前后主要设备表")
    spec = _document("ACC", ["设备名称", "环评数量", "实际数量"], ["风机", 2, "2台"], prose=prose)
    return _only(eia, spec)


def test_new_equipment_requires_a_positive_scope_witness():
    row = _phase(["本次新增2套风机。"])
    assert row["status"] == "consistent" and row["delta"] == 0
    assert row["eia"]["value"] == 2 and row["eia"]["scope"]["total"] == 7
    assert row["eia"]["quantity_id"] == row["eia"]["scope"]["increment_id"]
    assert row["eia"]["quantity_id"] != row["eia"]["scope"]["total_id"]
    assert row["spec"]["scope_ids"] == ["ACC_NOTE_0"]
    assert {"EIA_R2C3", "EIA_R2C4", "EIA_R2C5"} <= set(row["eia"]["ids"])


@pytest.mark.parametrize("prose", [[], ["原环评新增2套风机，后取消。"], ["本次新增12套风机。"],
                                  ["未新增2套风机。"], ["计划新增2套风机。"], ["未增加2套风机。"],
                                  ["本次新增2套风机控制柜。"], ["新增2套风机。", "另新增2套风机。"]])
def test_design_increment_alone_or_unrelated_witness_is_insufficient(prose):
    row = _phase(prose)
    assert row["status"] == "insufficient" and row["delta"] is None
    assert row["eia"]["value"] == 7 and not row["spec"].get("scope_ids")


def test_partial_acceptance_and_combined_unit_need_matching_design():
    eia = _document("EIA", ["设备名称", "数量（台/套）"], ["磨床", 3])
    headings = [("TXT", PROJECT + "（先行）"), ("TXT", "竣工环境保护验收监测报告表")]
    spec = _document("ACC", ["主要生产设备或设施名称", "环评数量（台）", "实际数量（台）"],
                     ["磨床", 3, 0], headings=headings)
    row = _only(eia, spec)
    assert row["status"] == "different" and row["delta"] == -3
    assert row["eia"]["unit"] == "台/套" and row["spec"]["unit"] == "台"
    spec.get("ACC_R2C2").text = "4"
    assert _only(eia, spec)["status"] == "insufficient"


def test_ignore_monitoring_table_and_ambiguous_cell_coordinates():
    assert not compare_equipment(_eia(), _spec(caption="监测期间设备运行情况"))["rows"]
    spec = _spec()
    spec.add(Asset("duplicate", 6, "CELL", "2台", [], "2-1", row=2, col=3))
    assert not compare_equipment(_eia(), spec)["rows"]


def test_room_heading_is_not_a_second_unit():
    spec = _document("ACC", ["设备名称", None, "实际数量（台）"], ["机加工间", "磨床", 2])
    spec.get("ACC_R1C1").bbox = [10, 10, 80, 30]
    spec.get("ACC_R2C2").bbox = [45, 30, 80, 50]
    assert _only(_eia(), spec)["delta"] == -1


def test_full_row_beats_midline_title_label():
    eia = _eia(headings=[("TXT", "青云机电"), ("TXT", "项目名称"), ("TXT", "设备制造项目"),
                         ("ROW", "项目名称 " + PROJECT)])
    assert _only(eia, _spec())["status"] == "consistent"


@pytest.mark.parametrize("serial,shift,unit,count", [(2, 0, "台", 2), (1, 0, "台", 1),
                                                     (2, 15, "台", 1), (2, 0, "吨", 1)])
def test_only_numbered_matching_page_continuation(serial, shift, unit, count):
    idx = _document("EIA", ["序号", "设备名称", "单位", "数量"], [1, "磨床", "台", 3])
    for cell in idx.assets:
        if cell.kind == "CELL":
            cell.bbox = [30*cell.col, 640, 30*(cell.col+1), 705]
    for col, value in enumerate([serial, "风机", unit, 2], 1):
        idx.add(Asset(f"EIA_P009_C{col}", 9, "CELL", str(value),
                      [30*col + shift, 80, 30*(col+1) + shift, 100], "p9-2", row=1, col=col))
    result = compare_equipment(idx, _spec())
    assert len(result["rows"]) == count
    if count == 2:
        assert result["rows"][1]["eia"]["source_table"] == "p9-2"
        item = result["rows"][1]["eia"]
        assert item["page"] == 9 and {"EIA_R1C4", "EIA_P009_C4"} <= set(item["ids"])
        assert item["quantity_id"] == "EIA_P009_C4"


def test_tool_exposes_per_page_change_notes_and_actual_quantity_id(monkeypatch):
    from mcp_servers import ecoaudit_mcp
    spec = _document("ACC", ["设备名称", "实际数量", "备注"],
                     ["磨床", "3台", "风机数量减少至2台"], ["水泵", "2台", ""])
    monkeypatch.setattr(ecoaudit_mcp, "_index", {"EIA": _eia(), "ACC": spec}.__getitem__)
    page = ecoaudit_mcp.t_equipment("EIA", "ACC", limit=1)
    note, = page["change_notes"]
    assert note["excerpt"] == "风机数量减少至2台" and note["id"] == "ACC_R2C3"
    assert page["rows"][0]["spec"]["quantity_id"] == "ACC_R2C2"
    other = ecoaudit_mcp.t_equipment("EIA", "ACC", offset=page["next_offset"], limit=1)
    assert not other["change_notes"] and other["counts"] == page["counts"]
    assert page["count_summary"] == other["count_summary"]
    assert "共 2 行" in page["count_summary"] and "不另计" in page["count_summary"]


@pytest.mark.parametrize("owner,ok", [("华东制造有限公司", True), ("华西制造有限公司", False), ("", False)])
def test_title_prefix_needs_the_same_declared_owner(owner, ok):
    full = "华东制造有限公司" + PROJECT
    eia = _eia(headings=[("TXT", "项目名称：" + PROJECT), ("TXT", "建设单位（盖章）：" + owner)])
    eia.add(Asset("FULL", 4, "ROW", "建设项目名称 " + full, []))
    result = compare_equipment(eia, _spec(headings=[("TXT", "项目名称：" + full)]))
    assert bool(result["rows"]) == ok


@pytest.mark.parametrize("statement,top,ok", [
    ("本项目设备实际试运行期情况与环评一致。", 410, True),
    ("本项目设备实际试运行期情况与环评一致。", 110, False),
    ("本项目设备实际试运行期情况与环评一致。", 530, False),
    ("本项目设备实际试运行期情况与环评不一致。", 410, False),
    ("计划本项目设备实际试运行期情况与环评一致。", 410, False),
    ("本项目设备实际试运行期情况与环评一致性待核实。", 410, False)])
def test_bare_trial_counts_are_only_records_and_need_local_evidence(statement, top, ok):
    header = ["序号", "设备名称", "数量（台套）", "备注", "技改后增减量"]
    data = [1, "整机生产线", 3, "现有", 0]
    eia = _document("EIA", header, data, caption="主要设备汇总及技改后增减量")
    spec = _document("ACC", header, data, caption="本项目主要设备统计表",
                     headings=[("TXT", PROJECT + "竣工环境保护验收监测报告表")])
    for cell in spec.assets:
        if cell.kind == "CELL":
            cell.bbox = [30*cell.col, 360, 30*(cell.col+1), 395]
    spec.add(Asset("WITNESS", 6, "TXT", statement, [10, top, 430, top+12]))
    result = compare_equipment(eia, spec)
    assert bool(result["rows"]) == ok
    if ok:
        assert result["basis"] == "trial_inventory" and "未设独立实建列" in result["note"]
        assert result["rows"][0]["spec"]["design"] is None
        assert "WITNESS" in result["rows"][0]["spec"]["ids"]
        assert not compare_equipment(_eia(), spec)["rows"]
