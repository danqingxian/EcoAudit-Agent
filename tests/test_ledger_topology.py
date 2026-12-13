"""Facility and outlet IDs must be co-located, not merely look alike."""
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.reason.topology import extract_topology


def _index(*assets):
    return AssetIndex("Z", "sample.pdf", 3, list(assets))


def _line(name, text, page=1, bbox=None):
    return Asset(name, page, "TXT", text, bbox or [])


def _cell(row, col, text, bbox=None):
    return Asset(f"r{row}c{col}", 1, "CELL", text, bbox or [], table="7", row=row, col=col)


def _links(index):
    edges = extract_topology(index)
    assert all(e["ids"] and all(index.exists(k) for k in e["ids"]) for e in edges)
    return {(e["process"], e["facility"], e["outlet"]): e for e in edges}


def test_two_outlets_per_process_and_shared_outlet():
    index = _index(
        _cell(1, 1, "ＤＡ０１５、ＤＡ０１６ 注塑废气"),
        _line("s", "滴漆、焊接废气共用治理设施TA008，经排气筒da-016排放。"),
    )
    links = _links(index)
    assert set(links) == {
        ("注塑", "", "DA015"), ("注塑", "", "DA016"),
        ("滴漆", "TA008", "DA016"), ("焊接", "TA008", "DA016"),
    }
    assert all(e["status"] == "observed" for e in links.values())


def test_wrapped_outlet_uses_row_geometry_and_spanning_process_not_suffix():
    index = _index(
        _cell(1, 1, "注塑", [0, 0, 40, 80]),
        _cell(1, 2, "TA017", [40, 0, 100, 40]),
        _cell(2, 2, "TA012", [40, 40, 100, 80]),
        _line("h1", "活性炭 DA", bbox=[0, 0, 121, 13]),
        _line("n1", "吸附 012", bbox=[0, 16, 120, 30]),
        _line("h2", "活性炭 DA", bbox=[0, 44, 121, 57]),
        _line("n2", "吸附 017", bbox=[0, 60, 120, 74]),
    )
    links = _links(index)
    assert set(links) == {("注塑", "TA017", "DA012"), ("注塑", "TA012", "DA017")}
    assert set(links["注塑", "TA012", "DA017"]["ids"]) == {"r1c1", "r2c2", "h2", "n2"}
    index.get("n2").bbox[2] += 18
    assert set(_links(index)) == {("注塑", "TA017", "DA012")}


def test_no_invented_mapping_across_rows_pages_or_ambiguous_groups():
    index = _index(
        _cell(1, 1, "注塑"), _cell(1, 2, "TA011"),
        _cell(2, 1, "焊接"), _cell(2, 2, "DA011"),
        _line("a", "滴漆废气经设施TA011处理后"),
        _line("b", "通过排气筒DA011排放。", page=2),
        _line("c", "注塑、焊接废气分别通过DA007、DA008排放。", page=2),
        _line("d", "涂装废气未接入DA003。", page=2),
        _line("e", "经排气筒排放（DA004），点胶废气加强车间通风。", page=2),
    )
    assert set(_links(index)) == {("焊接", "", "DA011")}


def test_distinguish_design_airflow_and_do_not_arbitrarily_choose_conflict():
    index = _index(
        _cell(1, 1, "排口"), _cell(1, 2, "工序"), _cell(1, 3, "风量（m³/h）"),
        _cell(2, 1, "DA003"), _cell(2, 2, "涂装"), _cell(2, 3, "35000"),
        _line("other", "理论计算所需风量为2592m3/h，焊接废气收集风量需3000m3/h，经DA002排放。"),
    )
    links = _links(index)
    assert links["涂装", "", "DA003"]["airflow_m3_h"] == 35000
    assert {"r1c3", "r2c3"}.issubset(links["涂装", "", "DA003"]["ids"])
    assert "airflow_m3_h" not in links["焊接", "", "DA002"]
    index.add(_line("conflict", "涂装废气风量为36000m³/h，经排口DA003排放。"))
    edge = _links(index)["涂装", "", "DA003"]
    assert "airflow_m3_h" not in edge
    assert {"r2c3", "conflict"}.issubset(edge["ids"])


def test_shared_group_without_explicit_common_outlet_is_candidate():
    index = _index(
        _line("a", "喷漆废气、彩绘废气经活性炭"),
        _line("b", "吸附处理后通过DA019排气筒排放。"),
    )
    links = _links(index)
    assert set(links) == {("喷漆", "", "DA019"), ("彩绘", "", "DA019")}
    assert all(e["status"] == "candidate" and e["ids"] == ["a", "b"] for e in links.values())


def test_corroborating_row_retained_and_joint_flow_not_assigned_to_two_facilities():
    index = _index(
        _cell(1, 1, "涂装"), _cell(1, 2, "TA029 DA031"),
        Asset("row2", 1, "ROW", "涂装废气经排气筒DA031排放，风量为17000m³/h。", [], table="7", row=2),
    )
    links = _links(index)
    assert set(links) == {("涂装", "TA029", "DA031")}
    assert set(links["涂装", "TA029", "DA031"]["ids"]) == {"r1c1", "r1c2", "row2"}
    index.add(_line("second", "涂装废气经TA030处理后通过DA031排放。"))
    links = _links(index)
    assert set(links) == {("涂装", "TA029", "DA031"), ("涂装", "TA030", "DA031")}
    assert all("airflow_m3_h" not in edge for edge in links.values())
