"""Offline checks for the native Nexent publisher. Live replay is a separate command."""
import base64
import json
from types import SimpleNamespace

import pytest

from scripts import nexent_kb as kb, nexent_kb_worker as worker


def test_corpus_is_public_allowlisted_and_questions_are_not_titles(tmp_path):
    docs = kb.corpus()
    assert len(docs) == 9 and {"mfg_purchase.txt", "gov_budget.txt", "gov_contract.txt"} < set(docs)
    for name, item in docs.items():
        raw = base64.b64decode(item["body"])
        assert worker.sha(raw) == item["sha256"]
        assert item["question"] not in raw.decode("utf-8")
        (tmp_path/name).write_bytes(raw)
    (tmp_path/"unknown.txt").write_text("not approved", encoding="utf-8")
    assert kb.corpus(tmp_path) == docs
    (tmp_path/"mee_688.txt").write_text("missing source", encoding="utf-8")
    with pytest.raises(ValueError, match="sourced UTF-8"):
        kb.corpus(tmp_path)


def test_refuse_unknown_duplicate_failed_or_changed_minio_source():
    doc = {"note.txt": {"sha256": worker.sha(b"original")}}
    row = dict(original_filename="note.txt", status="COMPLETED")
    read = lambda _: b"original"
    assert worker.check_records([row], doc, read) == {"note.txt":row}
    for batch in ([row, row], [dict(row, original_filename="other.txt")], [dict(row, status="FAILED")]):
        with pytest.raises(worker.CheckError):
            worker.check_records(batch, doc, read)
    with pytest.raises(worker.CheckError, match="stored_source_changed"):
        worker.check_records([row], doc, lambda _: b"edited")


class Store:
    def __init__(self, text, vector=(0., 1.)):
        self.client = self
        self.updated = []
        self.row = dict(filename="note.txt", path_or_url="minio/path", source_type="minio",
                        content=text, embedding=vector)

    def search(self, **kwargs):
        return {"hits":{"total":{"value":1}, "hits":[{"_index":"kb", "_id":"id", "_source":self.row}]}}

    def update_chunk(self, index, uid, payload):
        assert (index, uid) == ("kb", "id")
        self.updated.append(payload)
        self.row.update(payload)


def _verify(store, publish):
    adapter = SimpleNamespace(embedding_dim=2, get_embeddings=lambda _: [[.6, .8]])
    raw = "分类 900-039-49".encode()
    return worker.verify_chunks(store, "kb", adapter, {"note.txt":{"object_name":"minio/path"}},
                                {"note.txt":{"body":base64.b64encode(raw)}}, publish=publish)


def test_restore_only_known_hyphen_loss_and_reembed_once():
    store = Store("分类90003949")
    with pytest.raises(worker.CheckError, match="chunk_text_changed"):
        _verify(store, False)
    assert not store.updated
    assert _verify(store, True) == ({"note.txt":["分类900-039-49"]}, ["note.txt"])
    assert store.updated == [dict(content="分类 900-039-49", embedding=[.6, .8])]
    assert _verify(store, True)[1] == [] and len(store.updated) == 1
    other = Store("分类90003948")
    with pytest.raises(worker.CheckError, match="chunk_text_changed"):
        _verify(other, True)
    assert not other.updated


@pytest.mark.parametrize("vector", [(1.,), (0.,0.), (float("nan"),1.), (float("inf"),0.)])
def test_reject_damaged_vectors(vector):
    with pytest.raises(worker.CheckError, match="invalid_vector"):
        _verify(Store("分类900-039-49", vector), True)


def test_retrieval_needs_both_document_name_and_exact_text():
    rows = [{"title":"a", "text":"行政"}, {"title":"b", "text":"采购"}]
    tool = SimpleNamespace(forward=lambda query: json.dumps({"results":rows}))
    args = (tool, {"question":"签收单"}, "b", {"a":["行政"], "b":["采购"]})
    assert worker.query_result(*args)["rank"] == 2
    rows.pop()
    assert worker.query_result(*args)["rank"] is None
    rows.append({"title":"b", "text":"采购虚构的义务"})
    with pytest.raises(worker.CheckError, match="retrieval_source_mismatch"):
        worker.query_result(*args)


def test_container_logs_and_provider_errors_are_not_repeated(monkeypatch):
    def fake(argv, **kw):
        if "inspect" in argv:
            return SimpleNamespace(stdout=b"registry/nexent:v2.8.5")
        return SimpleNamespace(stdout=b"unrelated log\nKB_ERROR RuntimeError\n", stderr=b"secret", returncode=1)

    monkeypatch.setattr(kb.subprocess, "run", fake)
    with pytest.raises(RuntimeError, match="^KB_ERROR RuntimeError$"):
        kb.execute({"timeout":1})


def test_cli_is_read_only_by_default(monkeypatch, tmp_path):
    def execute(args):
        assert args["publish"] is False and args["baseline"] == 3
        return dict(index="private", report=dict(passed=True, sources={}, submitted=0, dimension=2560, searches={}))

    report = tmp_path/"redacted.json"
    monkeypatch.setattr(kb, "execute", execute)
    monkeypatch.setattr("sys.argv", ["nexent_kb.py", "--report", str(report)])
    assert kb.main() == 0
    assert "private" not in report.read_text(encoding="utf-8")


def test_recorded_read_only_trace_matches_published_corpus():
    doc = kb.HERE.parent / "docs" / "day9-10-kb.json"
    trace = json.loads(doc.read_text(encoding="utf-8"))
    after, replay = trace["after_hyphen_restore"], trace["read_only_replay"]
    assert replay["sources"] == after["sources"] and replay["submitted"] == 0
    assert not replay["restored_hyphens"] and len(after["restored_hyphens"]) == 5
    docs = kb.corpus()
    assert replay["sources"] == {name:dict(status="COMPLETED", sha256=row["sha256"], chunks=1)
                                 for name, row in docs.items()}
    assert set(replay["searches"]) == {"accurate", "semantic", "hybrid"}
    for run in replay["searches"].values():
        assert len(run["checks"]) == run["queries"] == len(docs)
        assert {r["expected"]:r["question"] for r in run["checks"]} == kb.QUESTIONS
        for row in run["checks"]:
            assert row["expected"] == row["returned"][0] and row["rank"] == 1
            assert set(row["returned"]) <= docs.keys()
