"""Conservative count extraction from synthetic engineering tables."""
import pytest

from ecoaudit.equipment_prose import prose_inventory
from ecoaudit.parser.assets import Asset, AssetIndex


def _table(*rows, page=3, key="overview", idx=None, top=100, shift=0):
    idx = idx or AssetIndex("DOC", "doc.pdf", 10)
    for r, row in enumerate(rows, 1):
        for c, value in enumerate(row, 1):
            if value is not None:
                x = 80 * c + shift
                y = top + 42 * (r - 1)
                idx.add(Asset(f"{key}.{r}.{c}", page, "CELL", value, [x, y, x + 80, y + 42],
                              table=key, row=r, col=c))
    return idx


TITLE = ["项目名称", "包装技改项目", "备注"]
HEADER = ["类别", "环评审批情况", "实际建设情况"]
LINES = "生产区占地1600平方米，技改后一共布置３条封装生产线、6条印刷生产线。"


def test_after_project_totals_exclude_change_note():
    doc = _table(TITLE, ["主体工程", LINES, "新增1条封装生产线，淘汰1条印刷生产线。"])
    rows = prose_inventory(doc, False)
    assert [(r["name"], r["value"], r["unit"]) for r in rows] == [
        ("封装生产线", 3, "条"), ("印刷生产线", 6, "条")]
    assert all(r["quantity_id"] == "overview.2.2" and "overview.2.3" not in r["ids"] for r in rows)
    assert not prose_inventory(doc, True)


@pytest.mark.parametrize("detail", [
    "新增1条封装生产线", "技改后共新增2条封装生产线", "扩建前设置3条封装生产线",
    "扩建后共设置3至5条封装生产线", "扩建后共设置3条封装生产线、减少2条印刷生产线",
    "扩建后共设置3条封装生产线。实际仅建设1条。", "本项目一期建成后共设有3条封装生产线",
])
def test_reject_increment_range_or_partial_total(detail):
    assert not prose_inventory(_table(TITLE, ["主体工程", detail, LINES]), False)


@pytest.mark.parametrize("statement", [
    "一致", "与环评审批基本一致", "与审批不一致", "其余与审批一致", "与审批一致，数量有调整", None,
])
def test_agreement_must_be_exact_and_on_the_same_row(statement):
    doc = _table(HEADER, ["给水", "市政", "与审批一致"], ["主体工程", LINES, statement])
    assert not prose_inventory(doc, True)


def test_link_approval_number_to_agreement_and_keep_direct_quantity_separate():
    doc = _table(HEADER, ["主体工程", LINES, "与环评审批一致。"])
    first, second = prose_inventory(doc, True)
    for item in (first, second):
        assert item["quantity_id"] == "overview.2.2"
        assert item["agreement_id"] == "overview.2.3"
        assert {item["quantity_id"], item["agreement_id"], "overview.1.2", "overview.1.3"} <= set(item["ids"])
        assert "沿用" in item["record_basis"] and item["design"] == item["value"]
    different = _table(HEADER, ["主体工程", LINES, "扩建后共设置2条印刷生产线。"])
    row, = prose_inventory(different, True)
    assert (row["value"], row["design"]) == (2, 6)
    assert "agreement_id" not in row and row["quantity_id"] == "overview.2.3"


def test_split_category_cell_shifts_columns_but_not_coordinates_on_continuation():
    def build(**kw):
        doc = _table(HEADER, ["项目名称", "技改", "与审批一致"], top=630)
        doc = _table(["主体工程", LINES, "与审批一致"], key="p4-1", page=4, idx=doc, **kw)
        for a in doc.assets:
            if a.page == 4 and a.col > 1:
                a.col += 1
        return doc

    doc = build()
    first, second = prose_inventory(doc, True)
    assert first["page"] == 4 and second["table"] == "p4-1"
    assert all(doc.exists(k) for k in first["ids"])
    assert {"overview.1.2", "overview.1.3", "p4-1.1.2", "p4-1.1.3"} <= set(first["ids"])
    assert not prose_inventory(build(shift=12), True)
    assert not prose_inventory(build(top=210), True)


def test_count_control_systems_in_actual_measures_not_money_or_design():
    planned = "清洗工序设置“喷淋+过滤”处理装置2套；涂布间安装除尘系统1套。"
    stated = planned.replace("2套", "5套")
    design = _table(["项目", "内容", "投资(万元)"], ["废气治理", planned, "60"])
    report = _table(["项目", "环评设计", None, "实际投资", None],
                    [None, "处理措施", "投资(万元)", "处理措施", "投资(万元)"],
                    ["废气", planned, "60", stated, "35"])
    assert [row["value"] for row in prose_inventory(design, False)] == [2, 1]
    a, b = prose_inventory(report, True)
    assert (a["name"], a["process"], a["value"], a["unit"]) == ("喷淋+过滤处理装置", "清洗工序", 5, "套")
    assert (b["name"], b["process"], b["value"]) == ("除尘系统", "涂布间", 1)
    assert a["design"] == 2 and a["quantity_id"] == "overview.3.4"
    assert {"overview.1.4", "overview.2.4", "overview.3.4"} <= set(a["ids"])
    assert "overview.3.5" not in a["ids"]
    assert not prose_inventory(design, True)


@pytest.mark.parametrize("detail", [
    "涂装工序未设置除尘装置1套", "涂装工序设置除尘装置1套以上", "拟设置除尘装置2套",
    "每个车间设置除尘装置1套", "新增设置除尘装置1套", "设置除尘装置1套；暂未建成。",
])
def test_refuse_qualified_or_missing_measure_counts(detail):
    assert not prose_inventory(_table(["项目", "内容"], ["废气处理", detail]), False)
