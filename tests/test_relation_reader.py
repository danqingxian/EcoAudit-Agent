"""Metamorphic tests. No target company, table number or evaluation value."""

import json
import pytest
from ecoaudit.parser.assets import AssetIndex, Asset
from ecoaudit.parser.evidence_grid import inventory, scale, numeric
from ecoaudit.parser.relation_reader import discover, candidates, observations
from ecoaudit.parser.relation_experience import learn, validate


def make(rows, code="A", title="实测记录", sparse=False):
    idx = AssetIndex(code, code + ".pdf", 1, source_sha256=("a" if code == "A" else "b") * 64)
    for i, vals in enumerate(rows, 1):
        for j, t in enumerate(vals, 1):
            if t:
                idx.add(
                    Asset(
                        f"{code}_P001_R{i}C{j}",
                        1,
                        "GRID",
                        t,
                        [50 * j, 20 * i, 50 * j + 50, 20 * i + 20],
                        "T",
                        title,
                        i * 3 if sparse else i,
                        j,
                    )
                )
    return idx


def doc(idx):
    return dict(company=idx.project_code, sha256=idx.source_sha256)


def table(unit="mg/m3", stat="均值", values=("1", "2", "3", "15")):
    return [["项目", "单位", "第一次", "第二次", "第三次", stat], ["实测浓度", unit, *values]]


def paired(code="B"):
    return make(
        [
            ["", "", "2026-02-01", "", "", "2026-02-02", "", "", ""],
            ["项目", "单位", *(["1", "2", "3"] * 2), "平均值"],
            ["实测浓度", "mg/m³", "7", "9", "8", "10", "12", "11", "9.5"],
        ],
        code,
    )


@pytest.mark.parametrize("text", ["mg/kg", "kg/t", "元/件", "吨/年", "ug/m3", "kg/h/m3", "mg/kg/h"])
def test_do_not_inherit_denominator(text):
    assert scale(text) is None
    assert not candidates(make(table(text)))


@pytest.mark.parametrize(
    "summary",
    [
        "加权平均值",
        "累计平均值",
        "最高日均值",
        "设计平均值",
        "平均值（μg/m³）",
        "均值[kg/h]",
        "均值（kg/h）",
        "区域平均值",
        "去除率平均值",
    ],
)
def test_reject_other_statistical_basis(summary):
    assert not candidates(make(table(stat=summary)))


@pytest.mark.parametrize("title", ["历史项目预测值", "废气排放设计指标", "处理效率估算"])
def test_exclude_wrong_scope_in_title(title):
    assert not candidates(make(table(), title=title))


@pytest.mark.parametrize("unit", ["mg/m3", "[mg/m³]", "（mg/m³）"])
@pytest.mark.parametrize("sparse", [True, False])
def test_equivalent_quantity_spelling(unit, sparse):
    idx = make(table(unit), sparse=sparse)
    d = doc(idx)
    assert discover(idx, d)["available"] == 1
    assert [r["value"] for r in observations(d, idx)] == [1, 2, 3, 15]
    assert inventory(idx)["pages_without_text"] == []


@pytest.mark.parametrize("bad", ["<0.05", "ND", "—", "", "2~5", "10±1", "1×10⁻³ kg"])
def test_never_impute_missing_reading(bad):
    assert numeric(bad) is None
    assert not candidates(make(table(values=("1", bad, "5", "3"))))


def test_no_cross_stack_product():
    idx = make(
        [
            table()[0],
            ["DA001 标干风量", "m3/h", "1000", "2000", "3000", "2000"],
            ["DA002 二氧化硫", "mg/m3", "10", "15", "20", "15"],
            ["DA003 二氧化硫", "kg/h", "0.1", "0.2", "0.3", "0.2"],
        ]
    )
    assert all(r["op"] != "rate" for r in candidates(idx))


def test_disjoint_groups_cannot_be_one_period():
    idx = paired()
    for col, site in [(3, "DA001"), (6, "DA002")]:
        idx.add(
            Asset(f"site{col}", 1, "GRID", site, [50 * col, 1, 50 * col + 150, 19], "T", "", 0 + 4, col)
        )
    # Place the two superheaders above the dates, retaining distinct cell IDs.
    for a in idx.assets:
        a.row = (a.row % 4) + 1
    assert not candidates(idx)


class Reader:
    def __init__(self, decision):
        self.decision = decision

    def chat_json(self, system, user):
        assert json.loads(user)["series"][0]["readings"][0] == [1, 3, 3]
        return {"choices": [{"summary": 21, **self.decision}]}


@pytest.mark.parametrize(
    "decision",
    [
        {"id": 1, "summary": 22, "op": "mean", "basis": "measured"},
        {"id": True, "op": "mean", "basis": "measured"},
        {"id": 1, "op": "sum", "basis": "measured"},
        {"id": 1, "op": "mean", "basis": "converted"},
        {"id": 1, "op": "mean", "basis": "measured", "value": 7},
        {"id": 999, "op": "mean", "basis": "measured"},
    ],
)
def test_model_may_not_change_equation_or_propose_value(decision):
    idx = paired()
    assert discover(idx, doc(idx), Reader(decision))["unresolved"] == 1


def test_only_locally_bound_decisions_transfer():
    source = make(table())
    profile = learn(doc(source), source, [candidates(source)[0]["key"]], reviewer="review")
    validate(profile, expected=profile["version"])
    assert not validate(profile, doc(source))
    with pytest.raises(ValueError):
        validate(dict(profile, source="f" * 64))
    assert "实测浓度" not in json.dumps(profile, ensure_ascii=False)
    idx = paired()
    reader = Reader({"id": 1, "op": "mean", "basis": "measured"})
    for knowledge, client, source_name, count in [
        (None, None, None, 0),
        (None, reader, "model", 1),
        (profile, None, "knowledge", 0),
        (profile, reader, "knowledge", 0),
    ]:
        d = doc(idx)
        x = discover(idx, d, client, experience=knowledge)
        assert x["calls"] == count
        facts = list(observations(d, idx))
        if source_name:
            assert {f["series_origin"] for f in facts} == {source_name}
            assert facts[-1]["value"] == 9.5 and all(i.startswith("B") for f in facts for i in f["ids"])
        else:
            assert not facts
    idx.assets[-1].text = "99"
    with pytest.raises(ValueError):
        list(observations(d, idx))


def span(unit="mg/m³", heading="平均浓度", readings=("7", "4"), *, short=False):
    idx = make(
        [
            ["指标", "2026-03-04", "", "2026-03-05", ""],
            ["轮次", "第1次", "第2次", "第1次", "第2次"],
            ["实测浓度(mg/m³)", *readings, "11", "13"],
            [heading + "(" + unit + ")", "5", "", "12", ""],
        ]
    )
    for a in idx.assets:
        if a.row in (1, 4) and a.col > 1:
            a.bbox[2] += 30 if short else 50
    return idx


def test_two_intervals_never_merge():
    idx = span()
    rows = candidates(idx)
    assert [r["mode"] for r in rows] == ["spanning_summary"] * 2
    assert [[idx.get(i).text for i in r["ids"]] for r in rows] == [["7", "4", "5"], ["11", "13", "12"]]
    assert all(("03-04" in r["label"]) != ("03-05" in r["label"]) for r in rows)
    assert discover(idx, doc(idx))["unresolved"] == 2


@pytest.mark.parametrize(
    "args",
    [
        dict(short=True),
        dict(unit="kg/h"),
        dict(heading="加权平均浓度"),
        dict(heading="平均排放速率"),
        dict(heading="最高平均浓度"),
    ],
)
def test_geometry_dimensions_and_aggregation_are_all_required(args):
    assert not candidates(span(**args))


def test_no_imputation_in_merged_summary():
    assert len(candidates(span(readings=("未检出", "5")))) == 1


@pytest.mark.parametrize(
    "code,expected", [("DA002进口B2", 2), ("DA002和DA003进口", 0), ("DA001进口DA002", 0)]
)
def test_numbered_runs_after_intermediate_total(code, expected):
    idx = make(
        [
            ["点位", "指标", "单位", "第1次", "第2次", "小时均值", "第3次", "第4次", "小时均值"],
            [code, "浓度", "mg/m³", "5", "7", "6", "1", "2", "1.5"],
        ]
    )
    assert len(candidates(idx)) == expected


def test_reject_cross_group_joins_even_if_they_balance():
    class SamePage:
        def chat_json(self, system, user):
            payload = json.loads(user)
            assert "summary" not in payload["series"][0]
            return {
                "choices": [
                    dict(id=n, summary=target["summary"], op="mean", basis="measured")
                    for n, target in enumerate(
                        sorted(payload["summaries"], key=lambda x: x["at"], reverse=True), 1
                    )
                ]
            }

    idx = span()
    assert discover(idx, doc(idx), SamePage())["unresolved"] == 2


@pytest.mark.parametrize("outer,expected", [("Q3进口Q4出口", 1), ("Q5出口", 0)])
def test_nested_phantom_border_requires_actual_glyph_containment(outer, expected):
    idx = make(
        [
            ["点位", "指标", "单位", "第1次", "第2次", "均值"],
            ["Q3进口", "颗粒物浓度", "mg/m³", "1", "3", "2"],
        ]
    )
    for a in idx.assets:
        a.col += 1
    idx.add(Asset("outer", 1, "GRID", outer, [45, 12, 100, 95], "T", "", 1, 1))
    found = candidates(idx)
    assert len(found) == expected
    assert all("outer" not in c["context"] for c in found)


def unknown(code="A", prefix="AB", second="复测乙"):
    return make(
        [
            ["指标", "单位", prefix + "123456789101甲", prefix + "123456789101" + second, "平均值"],
            ["实测浓度", "mg/m³", "4.3", "7.7", "6.0"],
        ],
        code,
    )


class AxisReader:
    def __init__(self, **changes):
        self.changes = changes

    def chat_json(self, system, user):
        assert "123456" not in user and "4.3" not in user and "7.7" not in user
        plan = dict(id=1, readings=[1, 2], summary=3, op="mean")
        return {"choices": [{**plan, **self.changes}]}


def test_discovery_beyond_proposals_and_bound_reuse():
    from ecoaudit.parser.header_inference import learn_layout

    a = unknown()
    assert not candidates(a)
    d = doc(a)
    assert not discover(a, d)["decisions"]
    result = discover(a, d, AxisReader())
    assert result["header_rows"] == 1
    profile = learn_layout(d, a, list(result["decisions"]), reviewer="check")
    assert not validate(profile, d)
    b = unknown("B", "CD")
    b.assets[-1].text = "6.2"
    target = doc(b)
    receipt = discover(b, target, experience=profile)
    assert receipt["calls"] == 0 and list(receipt["decisions"].values()) == ["knowledge"]
    assert [x["value"] for x in observations(target, b)] == [4.3, 7.7, 6.2]
    assert "123456" not in json.dumps(profile)
    bad = unknown("B", "CD", "对照乙")
    assert not discover(bad, doc(bad), experience=profile)["decisions"]
    next(iter(receipt["header_plans"].values()))["summary"] = 1
    with pytest.raises(ValueError):
        list(observations(target, b))


@pytest.mark.parametrize(
    "bad",
    [
        dict(summary=1),
        dict(readings=[1]),
        dict(readings=[2, 1]),
        dict(op="sum"),
        dict(readings=[True, 2]),
        dict(id=0),
        dict(value=4),
        dict(readings=[1, 1]),
    ],
)
def test_model_layout_is_only_a_proposal(bad):
    a = unknown()
    assert not discover(a, doc(a), AxisReader(**bad))["decisions"]


def test_repeated_header_band_owns_its_date():
    rows = []
    for day in ("2026.01.10", "2026.02.20"):
        rows.extend(
            [
                ["检测", "次数", "检测结果(" + day + ")"],
                ["", "", "浓度(mg/m³)"],
                ["气体", "第一次", "7.1"],
                ["", "第二次", "7.3"],
                ["", "均值", "7.2"],
            ]
        )
    idx = make(rows)
    labels = [r["label"] for r in candidates(idx)]
    assert len(labels) == 2
    assert "01.10" in labels[0] and "02.20" not in labels[0]
    assert "01.10" not in labels[1] and "02.20" in labels[1]


def vertical_codes(header="试样编号", ids=("A", "B", "C"), first="6.5", code="B"):
    rows = [["位置", header, "质量(kg)"], ["同批", "RESOURCE-9913-" + ids[0], first]]
    rows.extend([["", "RESOURCE-9913-" + s, "5.0"] for s in ids[1:]])
    rows.append(["", "平均值", "5.5"])
    idx = make(rows, code)
    next(a for a in idx.assets if a.text == "同批").bbox[3] += 20 * len(ids)
    return idx


def test_approved_axis_transfer_needs_new_local_evidence_and_complete_positions():
    from ecoaudit.parser.header_inference import learn_layout

    old = make(
        [
            ["指标", "单位", "BATCH-066第一轮次", "BATCH-077第二轮次", "平均值"],
            ["实测质量", "kg", "1.2", "1.4", "1.3"],
        ]
    )
    base = doc(old)
    keys = list(discover(old, base, AxisReader())["decisions"])
    profile = learn_layout(base, old, keys, reviewer="local")
    current = vertical_codes()
    d = doc(current)
    assert list(discover(current, d, experience=profile)["decisions"].values()) == ["knowledge"]
    assert [a["value"] for a in observations(d, current)] == [6.5, 5, 5, 5.5]
    assert not discover(current, doc(current))["decisions"]


@pytest.mark.parametrize(
    "args",
    [
        dict(header="排口编号"),
        dict(ids=("A", "A", "C")),
        dict(ids=("A", "C", "D")),
        dict(ids=("C", "B", "A")),
        dict(first="ND"),
    ],
)
def test_serial_numbers_do_not_authorize_calculation(args):
    from ecoaudit.parser.header_inference import regions

    assert not regions(vertical_codes(**args))


def continuation(
    site="X12", previous=1, unit="mg/L", seq="04", shift=0, actual="氨氮", second="8", title=""
):
    idx = make(
        [
            ["X12", "采样时间", "", "2025.07.15", "", "2025.07.16", ""],
            ["", "负荷", "%", "84", "", "85", ""],
        ]
    )
    idx.n_pages = 3
    for a in idx.assets:
        a.page = previous
        if a.col >= 4:
            a.bbox[2] += 50
            a.bbox[0] += shift
        if a.col == 1:
            a.bbox[3] += 20
    data = make(
        [
            [site, "试样代码", "/", "LOT-55103", "LOT-551" + seq, "LOT-55811", "LOT-55812"],
            ["", actual, "mg/L", "6", second, "9", "7"],
            ["", "平均氨氮", unit, "7", "", "8", ""],
        ],
        "B",
        title=title,
    )
    for a in data.assets:
        a.page = 2
        if a.col == 1:
            a.bbox[3] += 40
        if a.row == 3 and a.col >= 4:
            a.bbox[2] += 50
        idx.add(a)
    return idx


def test_continuation_requires_local_cells_and_preserves_dated_evidence():
    idx = continuation()
    state = doc(idx)
    assert not discover(idx, state)["decisions"]
    result = discover(idx, state, AxisReader())
    assert result["header_rows"] == 2
    values = list(observations(state, idx))
    assert [x["value"] for x in values] == [6, 8, 7, 9, 7, 8]
    assert all("2025.07.15" in x["scope"] and "2025.07.16" not in x["scope"] for x in values[:3])
    assert all("2025.07.16" in x["scope"] for x in values[3:])
    assert {idx.get(i).page for i in values[0]["ids"]} == {1, 2}


@pytest.mark.parametrize(
    "changes",
    [
        dict(previous=0),
        dict(site="X64"),
        dict(unit="kg"),
        dict(shift=5),
        dict(actual="折算氨氮"),
        dict(title="表55 另一批样品"),
    ],
)
def test_continuation_ambiguous_does_not_learn(changes):
    idx = continuation(**changes)
    assert not discover(idx, doc(idx), AxisReader())["header_rows"]


@pytest.mark.parametrize("changes", [dict(second="ND"), dict(seq="06")])
def test_continuation_failure_is_local_to_one_day(changes):
    idx = continuation(**changes)
    state = doc(idx)
    assert discover(idx, state, AxisReader())["header_rows"] == 1
    assert all("2025.07.16" in x["scope"] for x in observations(state, idx))
