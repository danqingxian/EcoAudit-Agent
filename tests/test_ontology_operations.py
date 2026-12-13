"""Contract and safety checks for granular agent steps on an isolated local project."""
import json

import pytest

from ecoaudit.ontology.efficiency import compare_effort
from ecoaudit.ontology.governance import proposal_rows, stage_candidates
from ecoaudit.ontology.graph_store import build_graph, compile_ledger
from ecoaudit.ontology.operations import ProjectSession
from ecoaudit.ontology.snapshots import SnapshotStore
from ecoaudit.parser.loader import index_any


@pytest.fixture()
def project(tmp_path):
    p = tmp_path / "notice.txt"
    p.write_text("企业核查通报\n喷粉工序又称喷塑。\n喷漆废气经干式过滤器处理。\n稀释剂含有二甲苯。", "utf8")
    idx, _ = index_any(p, "LAB")
    store = SnapshotStore(tmp_path / "history")
    version = store.save(build_graph({"eia": idx}))
    return ProjectSession(store, {"LAB": idx}), version


def test_json_steps_are_paged_versioned_and_replayable(project):
    s, v = project
    first = s.mine(v, limit=1)
    assert first["total"] == 3 and first["next_offset"] == 1
    assert s.mine(v, offset=1)["items"][0] != first["items"][0]
    assert s.store.head() == v and s.inspect(v)["review"]["status_counts"] == {}
    result = s.expand(v)
    w = result["version"]
    assert result["changes"] == {"auto": 1, "pending": 2}
    assert w != v and s.proposals(w)["total"] == 2 and s.proposals(v)["total"] == 0
    g = s.store.load(w)
    assert len(compile_ledger(g).lifecycle["semantic"]) == 1
    for pending in s.proposals(w)["items"]:
        assert all(endpoint not in g for endpoint in pending["endpoints"])
    for data in [s.inspect(w), s.checks(w), s.align(w), s.diagnose(w), s.match(w, {}), first, result]:
        assert json.loads(json.dumps(data, allow_nan=False)) == data
    assert s.expand(w)["version"] == w
    with pytest.raises(ValueError, match="当前版本"):
        s.expand(v)
    assert s.store.rollback(v, actor="测试复核", reason="重放") == v
    assert s.inspect()["review"]["status_counts"] == {}


def test_repeated_cross_batch_relation_preserves_additional_anchor(project):
    s, v = project
    g = s.store.load(v)
    row = s.mine(v)["items"][0]
    other = next(a.asset_id for a in s.indexes["LAB"].assets if a.asset_id not in row["ids"])
    original = dict(row, channel="llm", confidence=1)
    assert stage_candidates(g,s.indexes,[original]) == {"pending":1}
    more = dict(original,ids=[other])
    assert stage_candidates(g,s.indexes,[more,more]) == {"reused":2}
    entry, = proposal_rows(g)
    assert entry["ids"] == row["ids"] + [other]
    assert not compile_ledger(g).lifecycle["semantic"]
    with pytest.raises(ValueError, match="原件锚点"):
        stage_candidates(g,s.indexes,[dict(more,ids=["LAB_missing"])])


def test_session_blocks_wrong_sources_and_invalid_budgets(project):
    s,v = project
    with pytest.raises(ValueError, match="原件不匹配"):
        ProjectSession(s.store,{}).inspect(v)
    with pytest.raises(ValueError, match="模型"):
        s.mine(v,max_chunks=1)
    with pytest.raises(ValueError, match="分页"):
        s.align(v,limit=200)
    with pytest.raises(ValueError):
        s.expand(v,auto_threshold=1.1)
    assert s.store.head() == v


def test_efficiency_excludes_incomplete_or_wrong_outcomes():
    a = dict(task="sample", reviewer="X", arm="manual", elapsed_ms=800, clicks=12, gold="g1", result="g1")
    b = dict(a,arm="assisted",elapsed_ms=600,clicks=15)
    assert compare_effort([b])["savings_fraction"] is None
    stats = compare_effort([a,b,dict(a,task="new"),dict(b,task="new",result="wrong"),dict(a,task="third")])
    assert stats["pairs"] == stats["incomplete"] == stats["outcome_mismatches"] == 1
    assert stats["savings_fraction"] == {"elapsed_ms":.25, "clicks":-.25}
    with pytest.raises(ValueError):
        compare_effort([a,a])
