"""Public patterns with invented IDs, quantities and table positions, no PDF downloads."""

from copy import deepcopy

import pytest

from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.review_emissions import assess
from ecoaudit import review_gate


def run(idx, stage="eia"):
    docs = [{"code": "report", "stage": stage, "sha256": idx.source_sha256}]
    refs = {"report": idx}
    issues, catalog, _ = assess(docs, refs)
    for i, row in enumerate(issues):
        row.update(
            id=f"F{i}",
            category="standards",
            quote_digest=review_gate.digest(list(review_gate.anchors(row, refs))),
        )
    return issues, refs, docs, catalog


def resin(industry, process):
    idx = AssetIndex("report", "scan.pdf", 15, source_sha256="f" * 64)
    idx.add(Asset("classification", 1, "TXT", "国民经济行业类别 " + industry, []))
    idx.add(Asset("route", 15, "ROW", f"{process}废气 DA107 非甲烷总烃 活性炭 GB31572-2015 表4", []))
    idx.add(Asset("table", 5, "ROW", "单位产品非甲烷总烃排放量 kg/t 0.5（有机硅树脂除外）", []))
    idx.add(Asset("rate", 7, "ROW", "单位产品有组织排放量 0.475 kg/t", [], table="Q", row=8))
    for i, cells in enumerate(
        [["排放浓度 (mg/m³)", "污染物", "排放口"], ["9.504", "非甲烷总烃", "DA107"]], 1
    ):
        for j, text in enumerate(cells, 1):
            idx.add(Asset(f"c{i}_{j}", 7, "CELL", text, [], table="Q", row=i, col=j))
    return idx


@pytest.mark.parametrize(
    "industry,process,scope",
    [
        ("C2929 其他塑料制品制造", "注塑", "excluded_plastics"),
        ("塑料制品业", "吹塑", "excluded_plastics"),
        ("C2651", "有机硅树脂聚合", "excluded_silicone"),
        ("C2651", "聚合", "unconfirmed"),
        ("C2651", "聚乙烯树脂挤塑", "unconfirmed"),
        ("C2929", "聚乙烯树脂聚合", "unconfirmed"),
        ("待核", "吸塑", "unconfirmed"),
        ("C2651", "聚丙烯树脂聚合", "resin_production"),
    ],
)
def test_unit_product_requires_positive_production_scope(industry, process, scope):
    rows, refs, docs, catalog = run(resin(industry, process))
    assert any("9.504 mg/m³" in x["text"] for x in rows)
    units = [r for r in rows if r.get("comparison", {}).get("unit") == "kg/t"]
    if scope == "resin_production":
        assert len(units) == 1 and units[0]["comparison"]["margin"] == "0.025"
        expected = units[0]
    else:
        assert units == []
        expected = next(r for r in rows if r.get("unit_scope") == scope)
        assert "0.475" in expected["text"] and "0.5 kg/t" not in expected["text"]
    result = review_gate.verify(expected, refs, docs, catalog)
    assert result["checks"]["standard"] is True and result["status"] != "拒绝"
    assert result["legal_determination"] is None


def test_mixed_plant_unit_product_not_attributed_to_one_process():
    idx = resin("C2651", "聚丙烯树脂聚合")
    idx.add(Asset("second", 3, "TXT", "本项目属于C2921 塑料薄膜制造", []))
    rows, *_ = run(idx)
    assert any(r.get("unit_scope") == "unconfirmed" for r in rows)
    assert not any("0.025" in r["text"] for r in rows)


def test_same_wrong_result_twice_does_not_verify_kg_t(monkeypatch):
    rows, refs, docs, catalog = run(resin("C2929", "注塑"))
    stale = next(r for r in rows if r.get("unit_scope"))
    stale["comparison"] = {
        "unit": "kg/t",
        "values": ["0.475"],
        "peak": "0.475",
        "limit": "0.5",
        "margin": "0.025",
        "over": False,
    }
    stale.update(text="错误提醒", screen="resin_reference")
    item = {k: v for k, v in stale.items() if k not in {"category", "quote_digest"}}
    monkeypatch.setattr(review_gate, "assess", lambda *_: ([item], catalog, []))
    result = review_gate.verify(stale, refs, docs, catalog)
    assert result["status"] == "拒绝"
    assert result["checks"]["calculation"] and result["checks"]["standard"] is False


def rubber():
    idx = AssetIndex("report", "unknown.pdf", 8, source_sha256="a" * 64)
    idx.add(Asset("standard", 1, "TXT", "GB 27632-2011", []))

    def row(i, entries):
        idx.add(Asset(f"r{i}", 8, "ROW", " ".join(entries.values()), [], table="7", row=i))
        for j, t in entries.items():
            idx.add(Asset(f"r{i}c{j}", 8, "CELL", t, [], table="7", row=i, col=j))

    row(
        4,
        {
            1: "排放口",
            2: "监测因子",
            3: "排放浓度（mg/m³）",
            5: "浓度折算后（mg/m³）",
            7: "排放浓度限值（mg/m³）",
        },
    )
    row(5, {3: "第一周期", 4: "第二周期", 5: "第一周期", 6: "第二周期"})
    row(
        6,
        {
            1: "DA097",
            2: "9/12基准排气量(m3/t胶)=8000m3/h×10h/10t=8000m3/t胶＞2000m3/t胶，需折算（甲胶料共7t，乙胶料共3t，合计10t）",
        },
    )
    row(
        7,
        {
            2: "9/13基准排气量(m³/t胶)=7.61×10³m³/h×8h/11.46t=5312.4m³/t胶＞2000m³/t胶，需折算（开炼胶料共10.5t，乙线共1960kg，合计11.46t）"
        },
    )
    row(8, {2: "非甲烷总烃", 3: "1", 4: "0.94", 5: "4.00", 6: "2.50", 7: "10", 8: "/", 9: "达标"})
    return idx


def test_mixed_units_second_period_replay_and_changing_conclusion():
    idx = rubber()
    rows, refs, docs, catalog = run(idx, "acceptance")
    (row,) = [r for r in rows if r["screen"] == "basis_conflict"]
    b = row["basis_replay"]
    assert (b["point"], b["period"], b["day"]) == ("DA097", "第二周期", "9/13")
    assert (b["sum_t"], b["reported_mg_m3"], b["trial_mg_m3"]) == ("12.46", "2.50", "2.30")
    assert not b["trial_over"] and not b["reported_over"]
    result = review_gate.verify(row, refs, docs, catalog)
    assert result["checks"]["calculation"] and result["checks"]["standard"] is None
    for key in ["reported_t", "trial_mg_m3", "sum_t", "reported_m3_t", "raw_mg_m3"]:
        tampered = deepcopy(row)
        tampered["basis_replay"][key] = "1.11"
        assert review_gate.verify(tampered, refs, docs, catalog)["checks"]["calculation"] is False
    idx.get("r8c7").text = "2.4"
    idx.get("r8").text = idx.get("r8").text.replace(" 10 ", " 2.4 ")
    changed = next(x for x in run(idx, "acceptance")[0] if x["screen"] == "basis_conflict")
    assert changed["basis_replay"]["reported_over"] and not changed["basis_replay"]["trial_over"]


@pytest.mark.parametrize(
    "asset,old,new",
    [
        ("r7c2", "共10.5", "分别为10.5"),
        ("r7c2", "乙线", "其中乙线"),
        ("r7c2", "11.46t=", "12.46t="),
        ("r7c2", "8h/", "0h/"),
        ("r7c2", "乙线共1960kg", "乙线共960kg"),
        ("r7c2", "5312.4", "5311.2"),
        ("r8c6", "2.50", "2.75"),
        ("r5c6", "第二周期", "第一周期"),
        ("r6c1", "DA097", "DA087"),
    ],
)
def test_no_false_replay_across_unbound_periods_or_quantities(asset, old, new):
    idx = rubber()
    target = idx.get(asset)
    target.text = target.text.replace(old, new)
    rows = run(idx, "acceptance")[0]
    assert not any(r.get("basis_replay") for r in rows)
