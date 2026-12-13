"""Major change triage does not certify regulatory compliance."""
from pathlib import Path

import pytest
import yaml

from ecoaudit.ontology.graph_store import build_graph, anchor_id
from ecoaudit.ontology.operations import ProjectSession
from ecoaudit.ontology.snapshots import SnapshotStore
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.reason import major_change as mc
from ecoaudit.studio.manual import _read


def _docs(actual=125, industry="金属家具制造"):
    docs = {}
    for stage, code, lines in [
        ("eia", "A", ["环境影响报告表（污染影响类）", "建设地点：浙江省宁波市", "行业类别：" + industry,
                      "治理设施数量：2套", "废气处理工艺：吸附", "产污工序：喷涂", "DA001排气筒高度20m"]),
        ("acceptance", "B", ["验收监测报告", "编制日期：2024年9月", f"实际生产能力：年产{actual}台风机",
                             "治理设施数量：1套", "废气处理工艺：焚烧", "产污工序：喷涂、烘干",
                             "DA001排气筒高度18m", "无新增污染物，不属于重大变动。"]),
    ]:
        d = AssetIndex(code, code+".pdf", 1, source_sha256=code.lower()*64)
        for n, text in enumerate(["项目名称：样品有限公司年产100台风机技改项目", *lines], 1):
            d.add(Asset(f"{code}_P001_TXT_L{n:03}", 1, "TXT", text, []))
        docs[stage] = d
    return docs


def _pair(result, category):
    return next((f, r) for f, r in zip(result["facts"], result["screening"]) if f["category"] == category)


@pytest.mark.parametrize("actual,expected", [(125, "已排除"), (130, "已满足要件")])
def test_engineering_threshold_is_not_the_law(actual, expected):
    docs = _docs(actual)
    g = mc.pin_major_change(build_graph(docs), docs)
    result = mc.assess_major_change(g, context={"sector_list": False})
    fact, risk = _pair(result, "capacity")
    assert risk["threshold"] == .2 and risk["status"] == "alert" and fact["delta"] == actual - 100
    assert _pair(result, "process")[0]["status"] == "changed"
    assert _pair(result, "treatment_count")[1]["relative_change"] == -.5
    assert _pair(result, "treatment_process")[0]["status"] == "changed"
    assert _pair(result, "stack_height")[1]["relative_change"] == -.10
    law = result["legal"]
    assert law["status"] == "applicable" and law["determination"] is None and law["unreviewed"]
    assert law["elements"][0]["status"] == expected
    assert len(law["applicability"]["candidates"][0]["steps"]) == 6
    for clause in ("第6条", "第8条"):
        elements = [e for e in law["elements"] if e["clause"] == clause]
        assert elements[0]["status"] == "已满足要件"
        outcomes = [e for e in elements if "变动导致" in e["requirement"]]
        assert len(outcomes) == 4 and all(e["status"] == "缺证待核要件" and e["missing"] for e in outcomes)
    assert any("DA001" in e["requirement"] and e["status"] == "缺证待核要件" for e in law["elements"])


def test_sector_screen_precedes_general_list():
    for industry, context in [("造纸", {"sector_list": False}), ("金属家具制造", {"sector_list": True})]:
        docs = _docs(industry=industry)
        law = mc.assess_major_change(build_graph(docs), docs, context=context)["legal"]
        assert law["status"] == "industry_checklist_required" and not law["elements"]
        assert law["missing"] and law["determination"] is None
        if industry == "造纸":
            assert law["sector_candidates"][0]["id"] == "环办环评〔2018〕6号"
    docs = _docs()
    law = mc.assess_major_change(build_graph(docs), docs)["legal"]
    assert law["conditional"] and law["status"] == "needs_evidence" and law["elements"]


def test_snapshot_pins_threshold_and_rejects_drift(tmp_path, monkeypatch):
    docs = _docs()
    old = build_graph(docs)
    old.remove_node(mc._NODE)  # emulate a pre-review snapshot
    assert not mc.assess_major_change(old)["facts"]
    assert mc.assess_major_change(old, docs)["coverage"]["mode"] == "recomputed"
    assert mc._NODE not in old
    g = mc.pin_major_change(old, docs)
    store = SnapshotStore(tmp_path / "versions")
    version = store.save(g)
    policy = yaml.safe_load(mc._POLICY.read_text(encoding="utf-8"))
    policy["screening"]["capacity"]["threshold"] = .50
    override = tmp_path / "threshold.yaml"
    override.write_text(yaml.safe_dump(policy), encoding="utf-8")
    monkeypatch.setattr(mc, "_POLICY", override)
    saved = mc.assess_major_change(store.load(version))
    session = ProjectSession(store, {d.project_code: d for d in docs.values()})
    assert session.major_change(version) == saved
    fresh = mc.assess_major_change(build_graph(docs), docs)
    assert saved["version"] == version and saved["policy_hash"] != fresh["policy_hash"]
    assert _pair(saved, "capacity")[1]["status"] == "alert"
    assert _pair(fresh, "capacity")[1]["status"] == "below_threshold"
    assert saved["legal"] == fresh["legal"]
    g.nodes[mc._NODE]["payload"]["facts"].clear()
    with pytest.raises(ValueError, match="快照"):
        mc.assess_major_change(g)


def test_missing_stage_and_source_mismatch():
    docs = {"eia": _docs()["eia"]}
    g = build_graph(docs)
    result = mc.assess_major_change(g, docs)
    assert not result["facts"] and result["coverage"]["gaps"]
    assert result["legal"]["determination"] is None
    docs["eia"].source_sha256 = "c" * 64
    with pytest.raises(ValueError, match="原件"):
        mc.assess_major_change(g, docs)


@pytest.mark.parametrize("prefix", ["A", "G"])
def test_local_originals(prefix):
    docs = {}
    for stage, code in (("eia", prefix+"EIA"), ("acceptance", prefix+"SPEC")):
        p = Path("out", code+"_assets.json")
        if not p.exists():
            pytest.skip("requires local primary documents and index " + code)
        docs[stage] = _read(p, code, Path("reports"))[0]
    g = mc.pin_major_change(build_graph(docs), docs)
    result = mc.assess_major_change(g)
    assert result["legal"]["determination"] is None and result["legal"]["conditional"]
    for f, risk in zip(result["facts"], result["screening"], strict=True):
        assert risk["fact_id"] == f["id"]
        for key in ["before", "after"]:
            side = f[key]
            assert side["nature"] and side["scope"]
            assert side["value"] is None or side["ids"]
            for aid in side["ids"]:
                assert g.has_edge(mc._NODE, anchor_id(side["document"], aid))
    facts = {f["subject"]: f for f in result["facts"]}
    assert _pair(result, "capacity")[0]["delta"] == 0
    if prefix == "A":
        assert facts["冲床"]["delta"] == -8
        gun = _pair(result, "ancillary_count")[0]
        assert gun["before"]["value"] == 3 and gun["after"]["value"] == 1
        assert "ASPEC_P014_TBL2-4_R17C7" in gun["after"]["ids"]
        assert facts["DA001"]["delta"] == 20 and facts["DA002"]["delta"] == 13
        carbon = _pair(result, "fill_kg")[0]
        assert carbon["status"] == "record_difference" and carbon["after"]["nature"] == "转引设计"
        assert (carbon["before"]["value"], carbon["after"]["value"]) == (2700, 4332)
        assert _pair(result, "treatment_count")[0]["delta"] is None
        assert _pair(result, "treatment_count")[0]["after"]["reported_addition"] == 3
    else:
        assert _pair(result, "treatment_process")[0]["after"]["value"] == "车间整体抽风"
        assert "干式过滤器" in facts["滴漆废气处理工艺"]["after"]["value"]
        assert facts["滴漆废气处理工艺"]["status"] == "record_difference"
        assert "DA001" not in facts  # height was quoted only in the EIA paragraph
        assert facts["DA003"]["after"]["ids"] == ["GSPEC_P024_TXT_L009"]
        carbon = [f for f in result["facts"] if f["category"] == "fill_kg"]
        assert len(carbon) == 2 and all(f["delta"] is None and not f["comparable"] for f in carbon)
        assert {f["before"]["facility"] for f in carbon} == {"DA003", "DA004"}
