"""Figure routes must be observed, directed, versioned and document-local."""
from copy import deepcopy

import networkx as nx
import pytest

from ecoaudit.ontology.flow import add_flow, extract_flow
from ecoaudit.parser.loader import index_any
from test_asset_graph import _pdf, _text


def drawing(tmp_path, outlet="DA003", arrows=True):
    data = (_text(20, 255, "图1-1 废气处理流程图")
            + "10 190 47 20 re S\n100 190 85 20 re S\n230 190 90 20 re S\n"
            + _text(16, 197, "注塑废气") + _text(110, 197, "TA003活性炭")
            + _text(240, 197, outlet + "排气筒"))
    if arrows:
        data += ("94 200 m 57 200 l S\n94 196 m 100 200 l 94 204 l h f\n"
                 "224 200 m 185 200 l S\n224 196 m 230 200 l 224 204 l h f\n")
    path = _pdf(tmp_path/"flow.pdf", data)
    idx, _ = index_any(path, "EIA")
    raw = extract_flow(idx, path)
    graph = nx.MultiDiGraph()
    graph.add_node("doc:EIA", layer="L1", kind="Document", sha256=idx.source_sha256, stage="eia")
    return graph, raw


def text(**overrides):
    return dict({"process": "注塑", "facility": "TA003", "outlet": "DA003",
                 "ids": ["EIA_P001_TXT_L007"], "document": "EIA", "status": "observed"}, **overrides)


def test_real_vector_arrows_replay_without_mutation(tmp_path):
    graph, raw = drawing(tmp_path)
    before = deepcopy(raw)
    result = add_flow(graph, raw, [text()])
    assert result["status"] == "consistent" and result["matched"] == 1
    assert (result["flow_edges"], result["nodes"]) == (2, 3)
    assert raw == before
    arrows = [d for _, _, d in graph.edges(data=True) if d["relation"] == "flow_to"]
    assert len(arrows) == 2
    assert all(a["status"] == "observed" and a["evidence"]["bbox"] for a in arrows)
    assert graph.nodes["facility:EIA:TA003"]["kind"] == "TreatmentFacility"
    route, = graph["process:EIA:注塑"]["outlet:EIA:DA003"].values()
    assert route["relation"] == "diagram_route" and route["status"] == "inferred"
    size = graph.number_of_edges()
    add_flow(graph, raw, [text()])
    assert graph.number_of_edges() == size


def test_missing_branches_and_text_conflict(tmp_path):
    graph, raw = drawing(tmp_path)
    wrong = text(outlet="DA004")
    result = add_flow(graph, raw, [wrong])
    assert result["status"] == "conflict" and result["findings"][0]["kind"] == "connection_conflict"
    assert result["findings"][0]["ids"] == wrong["ids"]
    assert len(result["findings"][0]["figure_ids"]) == 3
    missing = add_flow(graph, raw, [text(process="焊接", facility="TA002", outlet="DA002")])
    assert missing["status"] == "review" and missing["findings"][0]["kind"] == "missing_in_text"
    partial = add_flow(graph, raw, [text(), wrong])
    assert partial["status"] == "review" and partial["findings"][0]["kind"] == "missing_in_diagram"


def test_direction_and_codes_are_never_guessed(tmp_path):
    graph, raw = drawing(tmp_path)
    for row in (text(status="candidate"), text(document="OTHER"), text(ids=[])):
        assert add_flow(graph, raw, [row])["status"] == "insufficient"
    for edge in raw["edges"]:
        if edge["relation"] == "flow_to":
            edge["source"], edge["target"] = edge["target"], edge["source"]
    assert add_flow(graph, raw, [text()])["status"] == "insufficient"
    for kwargs in ({"arrows": False}, {"outlet": "3#"}):
        graph, raw = drawing(tmp_path, **kwargs)
        assert add_flow(graph, raw, [text()])["status"] == "insufficient"


def test_source_fingerprint_is_mandatory_before_writing_nodes(tmp_path):
    graph, raw = drawing(tmp_path)
    raw["document_sha256"] = "0"*64
    with pytest.raises(ValueError):
        add_flow(graph, raw, [text()])
    assert len(graph) == 1
    path = tmp_path/"flow.pdf"
    idx, _ = index_any(path, "EIA")
    path.write_text("replaced", encoding="utf8")
    with pytest.raises(ValueError):
        extract_flow(idx, path)
