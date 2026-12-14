"""Counterexamples for positional parsing, routing and unsupported scope."""

from copy import deepcopy
import json

import pytest

from ecoaudit.intake_facts import _split_edges
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.parser.loader import fingerprint
from ecoaudit.parser.semantic_cells import _windows, enrich


def lines(texts):
    return [Asset(f"table_{i}", 27, "TBL", s, [], table="sample", row=i) for i, s in enumerate(texts)]


def split(head, units, values):
    return list(
        _split_edges(
            lines(["过滤设备表", head, "工序 更换频率", units, "前端混料、", values, "塑形"]), "环评设计"
        )
    )


@pytest.mark.parametrize("layer", ["单级", "一级", "二级", "两级", "3级", "整套", ""])
def test_scope_comes_from_header_not_number_of_dimensions(layer):
    fs = split(
        f"风量 {layer}装填量 净化废气 最少需要炭量 废活性炭产",
        "m3/h m3（t） 气t/a 量t/a 生量t/a",
        "3000 4（1.2） 0.3 0.5 2 次/年 2.7",
    )
    assert {f["field"]: f["value"] for f in fs} == dict(fill_kg=1200, times_per_year=2, waste_kg_y=2700)
    assert fs[0]["scope"] == f"前端混料、塑形 · {layer or '装填'}质量"


def test_reordered_columns_swapped_mass_volume_and_an_extra_column():
    rows = split(
        "废活性炭产 风量 总装填量 温度", "生量kg/a m3/h kg（m³） 摄氏度", "1640 4次/a 2000 400（0.75） 23"
    )
    assert {f["field"]: f["value"] for f in rows} == dict(waste_kg_y=1640, fill_kg=400, times_per_year=4)


def test_flat_header_and_variable_width():
    fs = list(
        _split_edges(
            lines(["工序 废活性炭产生量(t/a) 单级装填量m³(t) 更换频次(次/年)", "混料 6.2 2（1.5） 4"]),
            "环评设计",
        )
    )
    assert [f["value"] for f in fs] == [6200, 1500, 4]
    assert all("混料" in f["scope"] for f in fs)


def test_no_positional_waste_after_swap_or_broken_row():
    rows = split(
        "风量 单级装填量 废活性炭产生量 最少活性炭 净化废气",
        "m3/h m3（t） t/a 量t/a 生量t/a",
        "7000 5（2.4） 5.1 0.5 2次/年 0.3",
    )
    assert [x["value"] for x in rows if x["field"] == "waste_kg_y"] == [5100]
    assert not split("风量 单级装填量 废活性炭产生量", "m3/h m3(t) t/a", "7000 5 2次/年 5.1")


@pytest.mark.parametrize("units", ["m3(m³)", "kg(t)", "m³(吨/年)", "m3"])
def test_conflicting_or_missing_units_cannot_produce_mass(units):
    fs = split("风量 装填量 废活性炭产", "m3/h " + units + " 生量kg/a", "200 2(1) 2次/年 2600")
    assert not [x for x in fs if x["field"] == "fill_kg"]


def test_cells_restore_both_clipped_outer_columns():
    idx = AssetIndex("U", "sample.pdf", 27)
    for a in lines(
        [
            "表1 活性炭装置",
            "最小炭量 一级装填量 废活性炭产",
            "工序 更换频次",
            "t/a m3(t) 生量t/a",
            "混炼",
            "0.1 3（1.5） 4次/年 6.15",
            "合计 6.15",
        ]
    ):
        idx.add(a)
    page, cells = next(_windows(idx))
    assert cells["R2C1"].text == "混炼" and cells["R2C5"].text == "6.15"
    assert cells["R1C5"].text == "废活性炭产生量t/a"
    assert all(idx.exists(c.asset_id) for c in cells.values())


class Reader:
    def __init__(self, *choices):
        self.sent = []
        self.choices = choices

    def chat_json(self, system, user):
        self.sent.append(json.loads(user))
        return {"choices": list(self.choices)}


def table(tmp_path, header="单台活性炭铺设量(吨)", value="0.84", devices=("TA102",), pages=1):
    path = tmp_path / "fixture"
    path.write_text("text", encoding="utf8")
    idx = AssetIndex("U", path.name, pages)
    idx.source_sha256 = fingerprint(path)
    for p in range(1, pages + 1):
        for r, row in enumerate([["设施", header], [devices[p - 1], value]], 1):
            for c, s in enumerate(row, 1):
                idx.add(Asset(f"P{p}_{r}_{c}", p, "CELL", s, [], "A", row=r, col=c))
    return idx, path, dict(stage="eia", code="U", sha256=idx.source_sha256, facts=[], candidates=[])


LOAD = dict(field="fill_kg", value_id="R2C2", header_id="R1C2", facility_id="R2C1")


def test_verified_pointer_enters_facts_only_once_without_mutation(tmp_path):
    idx, path, d = table(tmp_path)
    assets = deepcopy(idx.assets)
    c = Reader(LOAD, LOAD, {**LOAD, "number": 1})
    assert enrich(idx, path, c, d) is d
    (f,) = d["facts"]
    assert f["field"] == "fill_kg" and f["value"] == 840 and f["unit"] == "kg"
    assert set(f["ids"]) == {"P1_1_2", "P1_2_1", "P1_2_2"}
    assert f["facility"] == "TA102" and f["provenance"] == "semantic_verified"
    assert d["semantic"]["duplicate"] == d["semantic"]["invalid"] == 1
    enrich(idx, path, c, d)
    assert len(c.sent) == 1 and len(d["facts"]) == 1
    assert idx.assets == assets


def test_residual_budget_prefers_uncovered_equal_value(tmp_path):
    idx, path, d = table(tmp_path, devices=("TA101", "TA102"), pages=2)
    d["facts"].append(
        dict(page=1, unit="kg", field="fill_kg", value=840, facility="TA101", ids=["P1_2_2"])
    )
    client = Reader(LOAD)
    enrich(idx, path, client, d, max_pages=1)
    assert d["semantic"]["selected"] == [dict(page=2, unresolved=1)]
    assert len(client.sent) == 1 and client.sent[0]["R2C1"] == "TA102"
    assert {x["facility"] for x in d["facts"]} == {"TA101", "TA102"}


def test_model_cannot_release_unidentified_or_measured_capacity(tmp_path):
    idx, path, d = table(tmp_path, devices=("未给编号",))
    client = Reader({k: v for k, v in LOAD.items() if k != "facility_id"})
    enrich(idx, path, client, d)
    assert not d["facts"] and d["candidates"][0]["role"] == "语义候选待核"
    idx, path, d = table(tmp_path)
    d["stage"] = "acceptance"
    enrich(idx, path, Reader(LOAD), d)
    assert not d["facts"] and d["semantic"]["review"] == 1


@pytest.mark.parametrize(
    "header", ["活性炭吸附量(t)", "活性炭投放量(kg/年)", "活性炭贮存上限(t)", "上期活性炭铺设量(t)"]
)
def test_no_false_upgrade(tmp_path, header):
    idx, path, d = table(tmp_path, header=header)
    enrich(idx, path, Reader(LOAD), d)
    assert not d["facts"]


def test_none_and_changed_original_never_sent_or_released(tmp_path):
    idx, path, d = table(tmp_path)
    enrich(idx, path, None, d)
    assert not d["facts"] and d["model_calls"] == 0
    c = Reader(LOAD)
    path.write_text("other", encoding="utf8")
    enrich(idx, path, c, d)
    assert not c.sent and not d["facts"] and d["warnings"]
    idx, path, d = table(tmp_path)

    class MutatingReader(Reader):
        def chat_json(self, system, user):
            path.write_text("other", encoding="utf8")
            return super().chat_json(system, user)

    enrich(idx, path, MutatingReader(LOAD), d)
    assert d["semantic"]["invalid"] == 1 and not d["facts"]


def test_same_amount_other_scope_is_new_evidence_not_new_tonnage(tmp_path):
    path = tmp_path / "table.txt"
    path.write_text("same amounts in two different columns", encoding="utf8")
    idx = AssetIndex("U", path.name, 1)
    idx.source_sha256 = fingerprint(path)
    for r, row in enumerate(
        [["名称", "本项目产生量（t/a）", "项目建成后全厂产生量（t/a）"], ["废活性炭", "2.35", "2.35"]], 1
    ):
        for col, text in enumerate(row, 1):
            idx.add(Asset(f"U_{r}_{col}", 1, "CELL", text, [], "A", row=r, col=col))
    d = dict(
        stage="eia",
        code="U",
        sha256=idx.source_sha256,
        facts=[
            dict(
                field="waste_kg_y",
                value=2350,
                unit="kg/年",
                page=1,
                facility="",
                scope="本项目",
                ids=["U_2_2"],
            )
        ],
    )

    def select(column):
        return dict(
            field="waste_kg_y", label_id="R2C1", value_id=f"R2C{column}", header_id=f"R1C{column}"
        )

    class ScopedReader(Reader):
        def chat_json(self, system, user):
            assert '["R2C3"]' in system and "2350" not in system
            return super().chat_json(system, user)

    enrich(idx, path, ScopedReader(select(2), select(3)), d)
    assert d["semantic"]["outside_target"] == 1
    assert d["semantic"]["retained"] == 1 and len(d["facts"]) == 2
    assert d["facts"][1]["ids"][0] == "U_2_3" and "全厂" in d["facts"][1]["scope"]
    assert d["facts"][0]["value"] == d["facts"][1]["value"]


def test_verified_model_selection_changes_a_real_graph_computation(tmp_path):
    from ecoaudit.intake import analyse
    from ecoaudit.ontology.intake_graph import compile_review

    idx, path, _ = table(tmp_path)
    idx.n_pages = 6
    for page, text in enumerate(
        [
            "环境影响报告表",
            "项目名称：试验涂胶线改建项目",
            "建设单位：试验胶带有限公司",
            "TA102 活性炭每年更换次数4次。",
            "TA102 动态吸附比例为20%",
            "TA102 年削减目标为700kg/年",
        ],
        1,
    ):
        idx.add(Asset(f"U_P{page:03}_TXT_L001", page, "TXT", text, [1, 1, 20, 20]))
    doc = analyse(idx)
    _, before = compile_review([doc], {"U": idx})
    assert before["metrics"]["checks"] == 0
    enrich(idx, path, Reader(LOAD), doc)
    assert doc["semantic"]["retained"] == 1
    graph, after = compile_review([doc], {"U": idx})
    assert {d["layer"] for _, d in graph.nodes(data=True)} == {"L1", "L2", "L3", "L4"}
    assert after["metrics"]["conflicts"] == 1
    assert after["checks"][0]["formula"]["result"] == 672
