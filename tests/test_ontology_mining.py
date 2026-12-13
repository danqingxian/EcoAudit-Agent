"""Mining proposes versioned associations. Neither model nor rules mutate the ontology."""
import json
from copy import deepcopy

import networkx as nx
import pytest

from ecoaudit.ontology.flow import add_flow, extract_flow
from ecoaudit.ontology.mining import mine_candidates
from ecoaudit.parser.loader import index_any
from test_asset_graph import _fixture, _pdf


def _inputs(path, code="E"):
    idx, _ = index_any(path, code)
    g = nx.MultiDiGraph()
    g.add_node("doc:"+code, kind="Document", stage="eia", sha256=idx.source_sha256)
    return {code: idx}, g


def test_discover_unlabelled_notice_and_reject_negation(tmp_path):
    p = tmp_path/"notice.txt"
    p.write_text("企业核查通报\n喷粉工序又称喷塑。\n喷漆废气经干式过滤器处理。\n稀释剂含有二甲苯。\n"
                 "清洗剂不含乙醇。\n喷塑废气未设置除尘器。\n粉末状，又称光敏剂或光固化剂。\n"
                 "油墨含甲苯0%。\n微弧氧化工艺简称MAO。", "utf-8")
    docs, g = _inputs(p)
    before = deepcopy(docs["E"].assets)
    result = mine_candidates(docs, g)
    assert {(r["source"],r["target"],r["relation"]) for r in result["candidates"]} == {
        ("喷粉","喷塑","SYNONYM"), ("微弧氧化","MAO","SYNONYM"),
        ("喷漆","干式过滤器","TREATED_BY"), ("稀释剂","二甲苯","DERIVES_POLLUTANT")}
    assert len(g) == 1 and docs["E"].assets == before
    assert result["stats"]["llm_calls"] == 0
    assert json.loads(json.dumps(result,allow_nan=False)) == result
    g.nodes["doc:E"]["sha256"] = "0"*64
    with pytest.raises(ValueError):
        mine_candidates(docs, g)


def test_learn_cell_pairs_but_never_a_limit_or_zero(tmp_path):
    p = tmp_path/"components.html"
    p.write_text("""<html><body><p>表1-1 原料配方</p><table>
        <tr><td>原料名称</td><td>二甲苯含量</td><td>乙苯含量限值</td></tr>
        <tr><td>专用底剂</td><td>6%</td><td>20%</td></tr>
        <tr><td>面漆</td><td>0%</td><td>15%</td></tr></table>
        <p>表1-2 产污环节</p><table>
        <tr><td>产污工序</td><td>治理设施</td></tr>
        <tr><td>砂光</td><td>布袋除尘器</td></tr>
        <tr><td>喷粉</td><td>未设置布袋除尘器</td></tr></table></body></html>""","utf-8")
    docs, g = _inputs(p)
    records = mine_candidates(docs,g)["candidates"]
    assert [(r["source"],r["target"]) for r in records] == [("砂光","布袋除尘器"),("专用底剂","二甲苯")]
    assert all(r["channel"]=="table" and len(r["ids"])==4 for r in records)
    assert all(docs["E"].get(i).kind=="CELL" for r in records for i in r["ids"])


def test_llm_only_receives_bounded_anchors_and_cannot_self_approve(tmp_path):
    class Fake:
        def chat_json(self, system, user):
            assert all(k in system for k in ("SYNONYM","TREATED_BY","DERIVES_POLLUTANT"))
            rows = json.loads(user)["evidence"]
            assert 0 < len(rows) <= 12
            item = dict(asset_id=rows[0]["asset_id"], relation="TREATED_BY", source="磨削", target="旋流净化柜",
                        confidence=1)
            return dict(candidates=[item, dict(item,target="虚假设备"), dict(item,asset_id="other"),
                                    dict(item,relation="IGNORED"), "invalid"])

    p = tmp_path/"unseen.txt"
    p.write_text("\n".join(["通报记载，磨削工序尾气转送旋流净化柜。"] * 13), "utf-8")
    docs, g = _inputs(p)
    assert not mine_candidates(docs, g, llm=Fake(), max_chunks=0)["candidates"]
    result = mine_candidates(docs, g, llm=Fake(), max_chunks=1)
    row, = result["candidates"]
    assert row["channel"] == "llm" and row["confidence"] < .80
    assert result["stats"]["llm_calls"] == 1 and result["stats"]["llm_rejected"] == 4


def test_llm_failure_leaves_deterministic_channel_available(tmp_path):
    class Offline:
        def chat_json(self, system,user):
            raise TimeoutError("do not log provider details")

    p = tmp_path/"local.txt"
    p.write_text("稀释剂含有二甲苯。", "utf-8")
    docs, g = _inputs(p)
    result = mine_candidates(docs, g, llm=Offline())
    assert result["stats"]["llm_errors"]==1
    assert "provider" not in json.dumps(result)
    assert result["candidates"] == mine_candidates(docs,g)["candidates"]


def test_directed_figure_and_observed_route(tmp_path):
    p = _pdf(tmp_path/"process.pdf",_fixture())
    docs, g = _inputs(p)
    idx = docs["E"]
    add_flow(g,extract_flow(idx,p),[])
    rows = mine_candidates(docs,g)["candidates"]
    trace, = [r for r in rows if r["channel"]=="flow"]
    assert (trace["source"],trace["target"]) == ("喷漆","活性炭吸附")
    assert all(idx.exists(a) for a in trace["ids"]) and len(trace["figure_ids"])==2

    p = tmp_path/"ta.txt"
    p.write_text("注塑废气\nTA003\nTA004", "utf-8")
    docs, g = _inputs(p)
    ids = [a.asset_id for a in docs["E"].assets]
    for i,status in enumerate(["observed","candidate"],1):
        g.add_node(str(i),kind="Route",document="E",status=status,process="注塑",
                   facility=docs["E"].get(ids[i]).text, ids=[ids[0],ids[i]])
    trace, = mine_candidates(docs,g)["candidates"]
    assert (trace["source"],trace["target"],trace["channel"]) == ("注塑","TA003","topology")
