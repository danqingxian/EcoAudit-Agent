"""Independent Studio grants become a single cumulative, operator-only history."""

import json

import pytest

from ecoaudit.intake import analyse
from ecoaudit.parser.loader import fingerprint, index_any
from mcp_servers.review_mcp import ReviewTools
from scripts import park_archive
from scripts.phase2_bind import bind, prepare


def _read(path):
    return json.loads(path.read_text("utf8"))


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), "utf8")


def _source(folder, text="环境影响报告表", *, code=None, proof=False, company="甲方塑料制品有限公司"):
    folder.mkdir()
    raw = folder / "in.txt"
    raw.write_text(
        f"{text}\n项目名称：塑料产品技改项目\n建设单位：{company}\nTA001 活性炭一次装填量120kg，年更换4次。",
        "utf8",
    )
    digest = fingerprint(raw)
    code = code or "U" + digest[:24]
    raw = raw.rename(folder / (code + ".txt"))
    idx = index_any(raw, code)[0]
    index = folder / (code + ".json")
    idx.to_json(index)
    doc = dict(analyse(idx), suffix=".txt", index_sha256=fingerprint(index), added=1)
    source = folder / ("proof-abc123.json" if proof else "r1.json")
    _write(
        source,
        dict(
            documents=[doc],
            revision=1,
            projects=[],
            issues=["有附件缺失"],
            inventory=[dict(added=1, name="扫描件", status="failed", detail="无法识别")],
        ),
    )
    return source


def test_join_revision_order_duplicates_and_provenance(tmp_path):
    earlier = _source(tmp_path / "first")
    acceptance = _source(tmp_path / "second", "竣工环境保护验收监测报告表", proof=True)
    repeat = _source(tmp_path / "repeat")
    original = {p: fingerprint(p) for s in (earlier, acceptance, repeat) for p in s.parent.iterdir()}
    out = tmp_path / "combined"
    last = park_archive.archive(out, [earlier, acceptance, repeat])
    assert last == out / "r3.json"
    states = [_read(out / f"r{i}.json") for i in (1, 2, 3)]
    assert [len(s["documents"]) for s in states] == [1, 2, 2]
    assert all(len(s["projects"]) == 1 for s in states)
    assert states[0]["documents"][0]["batches"] == [1]
    assert states[2]["documents"][0]["batches"] == [1, 3]
    assert [x["added"] for x in states[2]["documents"]] == [1, 2]
    assert [row["added"] for row in states[2]["inventory"] if row["status"] == "failed"] == [1, 2, 3]
    assert states[2]["batches"][2]["sources"][0]["duplicate"]
    assert str(tmp_path) not in last.read_text("utf8")
    assert all(fingerprint(p) == v for p, v in original.items())
    assert len(prepare(out / "r1.json")["documents"]) == 1
    access = tmp_path / "operator-binding.json"
    bind(prepare(last), access)
    project = ReviewTools(access).review_projects()["projects"][0]
    assert {d["kind"] for d in project["documents"]} == {"环评", "验收报告"}
    assert ReviewTools(access).review_learning(project["key"])["graph_verified"]


def test_same_filename_different_owner_never_forced_together(tmp_path):
    a, b = _source(tmp_path / "a"), _source(tmp_path / "b", company="乙方塑料制品有限公司")
    # Old display fields cannot override primary identity evidence.
    changed = _read(b)
    changed["documents"][0]["company"] = "甲方塑料制品有限公司"
    _write(b, changed)
    s = _read(park_archive.archive(tmp_path / "out", [a, b]))
    assert len(s["projects"]) == 2 and s["refused"] and s["companies"] == 2


@pytest.mark.parametrize("suffix", [".txt", ".json"])
def test_modified_duplicate_rejected_before_copy(tmp_path, suffix):
    a, b = _source(tmp_path / "a"), _source(tmp_path / "b")
    doc = _read(b)["documents"][0]
    (b.parent / (doc["code"] + suffix)).write_text("变动", "utf8")
    with pytest.raises(ValueError, match="索引"):
        park_archive.archive(tmp_path / "out", [a, b])
    assert not (tmp_path / "out").exists()


def test_same_code_cannot_alias_different_digest(tmp_path):
    a = _source(tmp_path / "a")
    b = _source(tmp_path / "b", text="验收报告", code=_read(a)["documents"][0]["code"])
    with pytest.raises(ValueError, match="不同内容"):
        park_archive.archive(tmp_path / "out", [a, b])
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("target", ["snapshot", "index", "raw"])
def test_source_changed_during_review_no_output(tmp_path, monkeypatch, target):
    a = _source(tmp_path / "a")
    b = _source(tmp_path / "b")
    code = _read(a)["documents"][0]["code"]
    path = {"snapshot": a, "index": a.parent / (code + ".json"), "raw": a.parent / (code + ".txt")}[
        target
    ]
    original = park_archive.prepare

    def simulate_mutation(snapshot):
        if snapshot.name == "r2.json":
            path.write_bytes(path.read_bytes() + b" ")
        return original(snapshot)

    monkeypatch.setattr(park_archive, "prepare", simulate_mutation)
    with pytest.raises(ValueError, match="变化"):
        park_archive.archive(tmp_path / "out", [a, b])
    assert not (tmp_path / "out").exists()


def test_never_discovers_siblings_or_replaces_previous(tmp_path):
    a = _source(tmp_path / "a")
    _source(tmp_path / "ungranted")
    alt = tmp_path / "archive"
    assert len(prepare(park_archive.archive(alt, [a]))["documents"]) == 1
    before = fingerprint(alt / "r1.json")
    with pytest.raises(ValueError):
        park_archive.archive(alt, [a])
    assert fingerprint(alt / "r1.json") == before
    with pytest.raises(ValueError):
        park_archive.archive(a.parent / "nested", [a])
    with pytest.raises(ValueError):
        park_archive.archive(tmp_path / "empty", [])
    with pytest.raises(ValueError):
        park_archive.archive(tmp_path / "invalid", [a.parent / "other.json"])


def test_failed_only_source_carries_forward_without_becoming_a_document(tmp_path):
    s = _source(tmp_path / "failed")
    data = _read(s)
    data["documents"] = []
    _write(s, data)
    good = _source(tmp_path / "received")
    latest = park_archive.archive(tmp_path / "archive", [s, good])
    assert _read(latest.parent / "r1.json")["projects"] == []
    result = _read(latest)
    assert result["documents"][0]["added"] == 2
    assert result["inventory"][0]["status"] == "failed"
    assert len(prepare(latest)["documents"]) == 1


def test_same_bytes_under_a_different_archive_alias_are_not_double_counted(tmp_path):
    a = _source(tmp_path / "a")
    b = _source(tmp_path / "b", code="U" + "1" * 24)
    out = park_archive.archive(tmp_path / "out", [a, b])
    assert len(prepare(out)["documents"]) == 1
    assert _read(out)["documents"][0]["batches"] == [1, 2]
