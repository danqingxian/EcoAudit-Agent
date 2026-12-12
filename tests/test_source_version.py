from pathlib import Path
import hashlib
import io
import json
from zipfile import ZipFile

import pytest

from ecoaudit.parser.assets import AssetIndex
from examples.demo import generate
from mcp_servers import ecoaudit_mcp as api
from scripts.build_skills import build
from scripts import nexent_health


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(api, "OUT", tmp_path / "out")
    source = api.REPORTS / "synthetic.pdf"
    generate(source)
    record = api.t_parse_report(source.name, "P")
    return source, record


def test_asset_source_binding(archive):
    path, info = archive
    fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
    assert info["sha256"] == fingerprint
    assert AssetIndex.from_json(api.OUT / "P_assets.json").source_sha256 == fingerprint
    assert api.t_search_assets("P", "1080")[0]["sha256"] == fingerprint
    results = api.t_search_assets("P", "", page=2, carbon_candidates=True)
    assert {r["value"] for r in results if r["field"] == "fill"} == {"300"}
    assert all(r["sha256"] == fingerprint and r["requires_confirmation"] for r in results)
    with pytest.raises(ValueError, match="页码"):
        api.t_search_assets("P", "kg", page=3)
    (path.parent / "secret.key").write_text("ignored", encoding="utf-8")
    assert api.t_list_reports() == [path.name]


def test_replaced_file_does_not_inherit_evidence(archive):
    path, old = archive
    generate(path, fill=400)
    for read in [lambda: api.t_search_assets("P", "kg"), lambda: api.t_parse_report(path.name, "P"),
                 lambda: api.t_graph(path.name, "P", [1])]:
        with pytest.raises(ValueError, match="原件内容已变更"):
            read()
    assert api.t_backscan()["skipped_documents"] == ["P"]
    assert api.t_parse_report(path.name, "P2")["sha256"] != old["sha256"]


def test_legacy_index_can_be_read(tmp_path):
    path = tmp_path / "old.json"
    path.write_text(json.dumps(dict(project_code="L", source_pdf="old.pdf", n_pages=1, assets=[])))
    assert AssetIndex.from_json(path).source_sha256 is None


def test_nexent_expects_exact_sse_suffix():
    archive = build("http://example.test:8900/sse/")["EcoAudit-Agent.zip"]
    with ZipFile(io.BytesIO(archive)) as z:
        assert json.loads(z.read("agent.json"))["mcp_info"][0]["mcp_url"] == "http://example.test:8900/sse"
    for url in ["http://example.test/other", "http://example.test/sse?key=x", "http://x@y/sse"]:
        with pytest.raises(ValueError):
            build(url)


def test_local_health_helper_starts_only_existing_stopped_services(monkeypatch):
    calls = []
    def mock(*args):
        calls.append(args)
        return "exited" if args[-1] == "nexent-config" else "running"
    monkeypatch.setattr(nexent_health, "docker", mock)
    assert nexent_health.start_existing(None) == {}
    state = {"nexent-web": "running", "nexent-config": "exited", "other": "exited",
             "nexent-mcp": "paused", "nexent-runtime": "exited"}
    assert nexent_health.start_existing(state) == {"nexent-config": "started"}
    assert [a for a in calls if a[0] != "inspect"] == [("start", "nexent-config")]
