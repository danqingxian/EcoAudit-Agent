import json

import pytest

from ecoaudit.ontology.graph_store import build_graph
from ecoaudit.ontology.mining import mine_candidates
from ecoaudit.ontology.governance import stage_candidates
from ecoaudit.parser.loader import index_any


class Model:
    def __init__(self):
        self.batches = []

    def chat_json(self, system, user):
        rows = json.loads(user)["evidence"]
        self.batches.append(rows)
        out = []
        for r in rows:
            item = dict(asset_id=r["asset_id"], source="磨削", target="旋流净化柜", relation="TREATED_BY")
            out += [item, dict(item, target="不存在"), dict(item,source="水帘",target="水喷淋")]
        return {"candidates":out}


def fixture(tmp_path, code, raw):
    p = tmp_path/(code+".txt")
    p.write_text(raw,encoding="utf8")
    return index_any(p,code)[0]


@pytest.mark.parametrize("budget",[6,8,10])
def test_residual_budget_is_per_document_and_filters_types(tmp_path,budget):
    a = "稀释剂含有二甲苯。\n"
    docs = {code:fixture(tmp_path,code,a+"\n".join(
        f"{code}{i}磨削废气转送旋流净化柜及水帘和水喷淋。" for i in range(90))) for code in ("X","Y")}
    g = build_graph({"eia":docs["X"]})
    g.add_node("doc:Y",kind="Document",stage="acceptance",sha256=docs["Y"].source_sha256)
    model = Model()
    result = mine_candidates(docs,g,llm=model,max_chunks=budget)
    s = result["stats"]
    assert s["rule_only"] == 2 and s["net_new"] == 2
    assert s["llm_calls"] == 2*budget
    assert s["llm_returned"] == s["llm_rejected"] + s["duplicates"] + s["net_new"]
    assert s["type_rejected"] > 0 and s["duplicates"] > 0
    sent = [row["text"] for rows in model.batches for row in rows]
    assert not any("稀释剂" in text for text in sent) and len(sent)==len(set(sent))
    assert all(v["calls"]==budget for v in s["routing"].values())
    candidates = [r for r in result["candidates"] if r["channel"]=="llm"]
    assert stage_candidates(g,docs,candidates) == {"pending":2}
    with pytest.raises(ValueError,match="阈值"):
        stage_candidates(g,docs,candidates,auto_threshold=.8)


def test_no_covered_or_negated_padding_for_large_budget(tmp_path):
    d = fixture(tmp_path,"D","稀释剂含有二甲苯。\n磨削废气未设置旋流净化柜。")
    g = build_graph({"eia":d})
    assert mine_candidates({"D":d},g,llm=Model(),max_chunks=8)["stats"]["llm_calls"] == 0
    with pytest.raises(ValueError):
        mine_candidates({"D":d},g,llm=Model(),max_chunks=11)


def test_unseen_header_is_context_not_evidence(tmp_path):
    p = tmp_path/"declaration.html"
    p.write_text("<html><body><table><tr><th>来源特殊码</th><th>末端净化工艺</th></tr>"
                 "<tr><td>磨削</td><td>旋流净化柜</td></tr></table></body></html>",encoding="utf8")
    d = index_any(p,"Z")[0]
    g = build_graph({"eia":d})
    m = Model()
    r = mine_candidates({"Z":d},g,llm=m,max_chunks=6)
    assert any("末端净化工艺" in item.get("column_hint","") for b in m.batches for item in b)
    assert r["stats"]["net_new"] == 1
