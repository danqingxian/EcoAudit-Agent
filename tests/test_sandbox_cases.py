"""Full local PDF-to-snapshot-to-proof regressions. All sources are generated in tmp_path."""
from copy import deepcopy
import json

import pytest

from examples.demo import generate
from ecoaudit.parser.loader import index_any
from ecoaudit.ontology.graph_store import workspace
from ecoaudit.reason import sandbox_cases as cases
from ecoaudit.studio.sandbox import render_sandbox


@pytest.fixture
def project(tmp_path):
    docs,originals = {},{}
    for stage,code in cases.CASES["demo"].items():
        path = tmp_path/(code+".pdf")
        generate(path,code=="SPEC")
        idx = index_any(path,code)[0]
        idx.to_json(tmp_path/(code+"_assets.json"))
        docs[stage] = idx
        originals[code] = path
    v = cases.prepare_case(tmp_path,tmp_path,"demo")
    return v, workspace(tmp_path,docs).load(v), {i.project_code:i for i in docs.values()},originals


def test_source_gate_and_chapter_cascade(project,tmp_path):
    v,g,idx,paths = project
    before = deepcopy(g.graph)
    d = cases.load_case(tmp_path,tmp_path,"demo","upgrade",v)
    assert d["snapshot_version"]==v and all(d["gate"]["checks"].values())
    assert d["original"]["values"]["W"] == 4847.4
    assert d["physical"]["values"]["W"] == 1380
    assert len(d["corrections"])==1 and not d["corrections"][0]["physical_effect"]
    assert [(p["values"]["m"],p["values"]["n"]) for p in sorted(d["pareto"],key=lambda x:x["values"]["m"])] == [(300,12),(600,6)]
    edits = [i for p in d["pareto"] for i in p["blast_radius"] if i["linked"]]
    assert {row["page"] for row in edits}=={1,2}
    assert any(row["table"]=="4-6" for row in edits)
    assert all(row["chapter"] and idx[row["document"]].exists(row["asset_id"]) for row in edits)
    assert g.graph == before
    assert "反事实修复沙盘" in render_sandbox(d)
    json.dumps(d,allow_nan=False)


@pytest.mark.parametrize("field,value",[("ratio",.99),("fill_kg",9999)])
def test_matching_quote_cannot_mask_changed_graph_number(project,field,value):
    v,g,idx,paths = project
    item, = [n for _,n in g.nodes(data=True) if n.get("kind")=="Observation" and n["field"]==field
             and (field!="fill_kg" or n["value"]==300)]
    item["value"]=value
    with pytest.raises(ValueError,match="quote"):
        cases.simulate(g,idx,paths,"demo")


@pytest.mark.parametrize("stage,key",[("original","m"),("physical","specified"),("repair","n")])
def test_changed_result_is_refused_even_with_valid_originals(project,monkeypatch,stage,key):
    v,g,idx,paths = project
    solve=cases.solve_counterfactual
    def altered(*args):
        r=solve(*args)
        if r.get(stage):
            r[stage]["values"][key]=10000
        return r
    monkeypatch.setattr(cases,"solve_counterfactual",altered)
    with pytest.raises(ValueError,match="calculation"):
        cases.simulate(g,idx,paths,"demo")


def test_modified_ocr_source_cannot_reuse_a_crop(project):
    from ecoaudit.parser.ocr import read_cell,ocr_index
    _,g,idx,paths=project
    def recognizer(image,**kwargs):
        if kwargs:
            return [["7",0.99]],None
        return [[[(10,20),(20,20),(20,40),(10,40)],"七",0.99]],None
    path = paths["DEMO"]
    res = ocr_index(path,"PDF",pages=[1],engine=recognizer)
    a, = res.assets
    assert a.page==1 and a.text=="七" and a.bbox[0]==pytest.approx(4,abs=.05)
    cell,score=read_cell(path,res,1,[1,2,20,40],engine=recognizer)
    assert cell.text=="7" and cell.bbox==[1,2,20,40] and score==.99
    with pytest.raises(ValueError,match="不匹配"):
        read_cell(paths["SPEC"],res,1,[1,2,3,4],engine=recognizer)
    with pytest.raises(ValueError,match="越界"):
        read_cell(path,res,1,[-1,2,3,4],engine=recognizer)


def test_plan_view_keeps_report_only_separate_and_paginated(project,tmp_path):
    v,g,idx,paths = project
    store = workspace(tmp_path,{"eia":idx["DEMO"],"procurement":idx["SPEC"]})
    sess = cases.ProjectSession(store,idx)
    page = sess.plan_page(v,"demo",paths,mode="upgrade",limit=1)
    assert len(page["choices"])==3 and page["edits"]["next_offset"]==1
    correction, = [r for r in page["choices"] if r["kind"]=="report_only"]
    assert correction["physical_effect"] is False
    other = sess.plan_page(v,"demo",paths,mode="upgrade",plan_id=correction["id"])
    assert other["selected"]!=page["selected"] and other["physical"]==page["physical"]
    legal = sess.change_page(v,layer="legal",limit=1)
    assert legal["determination"] is None and not legal["complete"] and len(legal["items"])<=1
    with pytest.raises(ValueError):
        sess.plan_page(v,"demo",paths,plan_id="not-a-plan")


def test_client_supplied_number_is_not_corroboration(project):
    v,g,idx,paths = project
    ledger=cases.compile_ledger(g)
    _,scenario,_=cases._case_inputs("demo",ledger,idx,cases._anchors(g,idx),"base")
    alt=scenario["variables"]["m"]["alternatives"][0]
    alt["asset_ids"]=["SPEC_P001_TXT_L004"]
    scenario["evidence"]=[dict(asset_id=alt["asset_ids"][0],variable="m",value=1080,unit="kg")]
    assert cases.solve_counterfactual(ledger,scenario)["corrections"]==[]
