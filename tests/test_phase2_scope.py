"""Synthetic park tasks: verify isolation before storage, not just in output."""
from dataclasses import asdict, replace
import hashlib
import json

import pytest

from ecoaudit.evolve import rules
from ecoaudit.scope import DocumentScope
from mcp_servers import ecoaudit_mcp as host
from mcp_servers.v2_tools import V2Tools
from test_approval import SRC, _index
from test_evidence_gate import _docs


def _doc(code):
    digest = hashlib.sha256(code.encode()).hexdigest()
    return replace(_index(code, complete=code == "B"), source_sha256=digest)


@pytest.fixture
def documents():
    return {c: _doc(c) for c in ("A", "B", "PRIVATE")}


@pytest.fixture
def scope(documents):
    return DocumentScope({c: documents[c].source_sha256 for c in ("B", "A")})


@pytest.fixture
def rule(documents):
    hypothesis = rules.propose_hypotheses(SRC["quote"], SRC)[0]
    rules.verify([hypothesis], documents["A"], [documents["B"]])
    return dict(asdict(hypothesis), status="active")


@pytest.mark.parametrize("manifest", [
    {"../A": "a"*64}, {"A": ""}, {"A": "g"*64}, {"A": None},
    {"A": "0"*64, "a": "1"*64}, None,
])
def test_invalid_manifest_rejected(manifest):
    with pytest.raises(ValueError):
        DocumentScope(manifest)


def test_permissions_do_not_drift_with_input_manifest(documents):
    manifest = {"A": documents["A"].source_sha256.upper()}
    allowed = DocumentScope(manifest)
    manifest.update(PRIVATE="a"*64)
    assert allowed.codes == ("A",)
    assert allowed.require("A") == "A"
    assert allowed.load("A", documents.get) == documents["A"]
    with pytest.raises(TypeError):
        allowed.digests["PRIVATE"] = "a"*64
    for code in ("PRIVATE", "a", " A", "../A", "", None):
        with pytest.raises(ValueError, match="授权") as err:
            allowed.require(code)
        assert "PRIVATE" not in str(err.value)


def test_mixed_requests_never_read_partial_data(scope, rule):
    def loader(code):
        pytest.fail("loader called before checking the complete selection")
    codes = ["A", "PRIVATE"]
    calls = [
        lambda: scope.load("PRIVATE", loader),
        lambda: scope.indexes(loader, iter(codes)),
        lambda: scope.cite("PRIVATE", "PRIVATE_2", loader),
        lambda: scope.export([("A", "A_2"), ("PRIVATE", "PRIVATE_2")], loader),
        lambda: scope.search("活性炭", loader, codes=codes),
        lambda: scope.backscan(loader, [rule], codes=codes),
    ]
    for call in calls:
        with pytest.raises(ValueError, match="授权"):
            call()
    with pytest.raises(ValueError):
        scope.indexes(loader, "A")
    assert scope.indexes(loader, []) == {}
    assert DocumentScope({}).indexes(loader) == {}
    assert scope.backscan(loader, [rule], codes=[])["scanned"] == 0
    assert scope.backscan(loader, [])["scanned"] == 0
    assert scope.search("活性炭", loader, codes=[])["items"] == []


def test_wrong_cache_or_document_version_is_not_reusable(scope, documents, rule):
    for wrong in (documents["PRIVATE"], replace(documents["A"], source_sha256=None),
                  replace(documents["A"], source_sha256=documents["B"].source_sha256)):
        def stale(code):
            return wrong if code == "A" else documents[code]
        with pytest.raises(ValueError, match="版本"):
            scope.search("活性炭", stale)
        with pytest.raises(ValueError, match="版本"):
            scope.export([("A", "A_1")], stale)
        result = scope.backscan(stale, [rule])
        assert result["skipped"] == ["A"]
        assert result["scanned"] == 1
        assert result["review_reports"] == []
        assert result["counts"] == {"PASS": 1, "NOT_APPLICABLE": 0}


def test_search_export_are_ordered_and_cannot_join_other_documents(scope, documents):
    reads = []

    def loader(code):
        reads.append(code)
        return documents[code]

    first = scope.search("活 性炭", loader, codes=["B", "A", "A"], limit=1)
    assert reads == ["A", "B"]
    assert first["total"] == 5 and first["next_offset"] == 1
    second = scope.search("活性炭", loader, offset=first["next_offset"])
    together = first["items"] + second["items"]
    assert second["next_offset"] is None
    assert [r["project_code"] for r in together] == ["A", "A", "B", "B", "B"]
    assert scope.cite("A", "A_2", loader) == first["items"][0]
    assert scope.export([(r["project_code"], r["asset_id"]) for r in together], loader) == together
    assert together[-1]["sha256"] == documents["B"].source_sha256
    assert "PRIVATE" not in json.dumps(together)
    with pytest.raises(ValueError, match="引文"):
        scope.cite("A", "B_2", loader)
    for kwargs in (dict(offset=-1), dict(limit=True), dict(limit=11)):
        with pytest.raises(ValueError):
            scope.search("活性炭", loader, **kwargs)


def test_scope_distinguishes_checked_rules_from_reports(scope, documents, rule):
    for untrusted in (dict(rule, status="proposed"), dict(rule, statement="changed")):
        with pytest.raises(ValueError, match="生效"):
            scope.backscan(documents.get, [untrusted])
    scan = scope.backscan(documents.get, [rule])
    assert scan["scanned"] == 2
    assert len(scan["records"]) == 2
    assert scan["review_reports"] == ["A"]
    assert scan["counts"] == {"PASS": 1, "VIOLATION": 1, "NOT_APPLICABLE": 0}
    assert "PRIVATE" not in json.dumps(scan)


@pytest.mark.parametrize("pinned", [True, False])
def test_v2_backscan_never_discovers_other_projects(tmp_path, monkeypatch, rule, pinned):
    monkeypatch.setattr(host, "REPORTS", tmp_path)
    monkeypatch.setattr(host, "OUT", tmp_path / "out")
    api = V2Tools(host)
    _, paths = _docs(tmp_path)
    api.v2_archive({code: file.name for code, file in paths.items()})
    built = api.v2_build("AEIA")
    # This is a valid document in the same storage root, outside this project.
    (tmp_path / "PRIVATE.txt").write_text("环境影响报告表\n无关企业\n", encoding="utf8")
    api.v2_archive({"PRIVATE": "PRIVATE.txt"})
    monkeypatch.setattr(rules, "current_version", lambda: "KG_v1.2")
    monkeypatch.setattr(rules, "active_rules", lambda: [rule])
    if pinned:
        monkeypatch.setattr(rules, "SNAP_DIR", tmp_path)
        path = tmp_path / "KG_v1.1" / "rules__active.json"
        path.parent.mkdir()
        path.write_text(json.dumps([rule]), encoding="utf8")
    read = []
    original = host._index

    def load(code):
        read.append(code)
        assert code in paths
        return original(code)

    monkeypatch.setattr(host, "_index", load)
    response = api.v2_backscan("AEIA", built["version"], "KG_v1.1" if pinned else "", limit=1)
    assert read == ["AEIA", "ASPEC"]
    assert response["scanned"] == response["document_count"] == 2
    assert not response["skipped_count"]
    assert sum(response["check_counts"].values()) == 2
    assert response["review_report_count"] <= response["hits"]["total"]
    assert "PRIVATE" not in json.dumps(response)
