import json
from concurrent.futures import ThreadPoolExecutor

import networkx as nx
import pytest

from ecoaudit.evolve import rules
from ecoaudit.ontology.snapshots import SnapshotStore, export_cypher, export_jsonld


def graph(project="A"):
    g = nx.MultiDiGraph(project=project)
    g.add_node("a", layer="L1", kind="Document", title="abc'; DROP TEST")
    g.add_node("n/1", layer="L2", kind="Process", detail={"aliases": ["成型"]})
    g.add_edge("a", "n/1", key=1, relation="SUPPORTS", status="observed")
    g.add_edge("a", "n/1", key="1", relation="CANDIDATE", status="inferred")
    return g


def test_save_load_replay_rollback_and_kg_isolation(tmp_path, monkeypatch):
    monkeypatch.setattr(rules, "current_version", lambda: "KG_test")
    store, original = SnapshotStore(tmp_path), graph()
    assert store.head() is None
    v1 = store.save(original)
    assert len(v1) == 64 and original.graph == {"project": "A"} and len(original) == 2
    loaded = store.load()
    assert loaded.graph["kg_version"] == "KG_test"
    assert len(loaded.edges) == 2 and loaded.edges["a", "n/1", "1"]["status"] == "inferred"
    assert v1 == store.save(loaded) == store.save(original, parent=v1)
    assert len(store.history()) == 1
    loaded.nodes["n/1"]["detail"]["aliases"].append("模塑")
    with pytest.raises(ValueError, match="父版本"):
        store.save(loaded)
    v2 = store.save(loaded, parent=v1, actor="reviewer", reason="approve")
    assert store.load(v1).nodes["n/1"]["detail"]["aliases"] == ["成型"]
    with pytest.raises(ValueError, match="父版本"):
        store.save(store.load(v1), parent=v2)
    result = store.load(v2)
    assert len([n for n, d in result.nodes(data=True) if d["kind"] == "SnapshotVersion"]) == 2
    assert any(d["relation"] == "PARENT_VERSION" for *_, d in result.edges(data=True))
    assert store.save(result, parent=v2) == v2
    monkeypatch.setattr(rules, "current_version", lambda: "KG_later")
    assert store.rollback(v1, actor="reviewer", reason="rollback") == v1 == store.head()
    assert store.history()[-1]["parent"] == v2 and store.history()[-1]["operation"] == "rollback"
    assert store.load(v2).graph["snapshot_version"] == v2
    assert store.load().graph["kg_version"] == "KG_test" and rules.current_version() == "KG_later"


def test_no_stale_or_foreign_writes(tmp_path):
    a, b = SnapshotStore(tmp_path / "a"), SnapshotStore(tmp_path / "b")
    first, other = a.save(graph()), b.save(graph("B"))
    with pytest.raises(ValueError):
        a.save(graph("B"), parent=first)
    for version in [other, "../file", "1"*64]:
        with pytest.raises(ValueError):
            a.rollback(version, actor="r", reason="x")
        with pytest.raises(ValueError):
            a.load(version)

    def update(n):
        submitted = a.load(first)
        submitted.nodes["n/1"]["approval"] = n
        try:
            return a.save(submitted, parent=first)
        except ValueError:
            return None

    with ThreadPoolExecutor(2) as writers:
        updated = list(writers.map(update, [1, 2]))
    assert updated.count(None) == 1 and a.head() in updated
    assert b.head() == other and len(a.history()) == 2


def test_graph_and_audit_tampering_is_detected(tmp_path):
    store = SnapshotStore(tmp_path)
    version = store.save(graph())
    path = tmp_path / (version + ".json")
    value = json.loads(path.read_text(encoding="utf8"))
    value["nodes"][0]["attrs"]["title"] = "rewritten"
    path.write_text(json.dumps(value), encoding="utf8")
    with pytest.raises(ValueError, match="快照内容"):
        store.load()
    events = store.history()
    events[0]["reason"] = "other"
    store.log.write_text(json.dumps(events), encoding="utf8")
    with pytest.raises(ValueError, match="审计"):
        store.head()


def test_exports_have_separate_edges_no_identifiers_as_cypher_code():
    g = graph()
    data = export_jsonld(g)
    assert len(data["@graph"]) == 4
    assert len({n["@id"] for n in data["@graph"]}) == 4
    assert data["@graph"][2]["target"] == data["@graph"][1]["@id"]
    export = export_cypher(g)
    assert "DROP TEST" not in export["query"] and "DROP TEST" in json.dumps(export["parameters"])
    assert len({e["key"] for e in export["parameters"]["edges"]}) == 2
    json.dumps([export, data], allow_nan=False)
