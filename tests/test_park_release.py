"""Offline release integrity tests. No deployment or original documents are needed."""
import io
import json
import zipfile

import pytest

from scripts import export_park_release as ex


def test_checked_in_bundle_has_only_public_entries_and_matches_supported_roles():
    team = ex.read(ex.PUBLIC / "agent.json")
    summary = ex.read(ex.PUBLIC / "release.json")
    for filename, expected in summary["sha256"].items():
        assert ex.digest((ex.PUBLIC / filename).read_bytes()) == expected
    assert summary["portable_unbound"] is True
    assert team["mcp_info"] == [ex.MCP]
    rows = team["agent_info"]
    root = rows[str(team["agent_id"])]
    assert root["name"] == ex.spec.CHIEF
    assert set(root["managed_agents"]) == {r["agent_id"] for r in rows.values() if r is not root}
    assert {r["name"] for r in rows.values()} == set(ex.spec.TEAM)
    assert all("tenant_id" not in r and "author" not in r and "model_ids" not in r for r in rows.values())
    assert [t["params"] for r in rows.values() for t in r["tools"] if t["source"] == "local"] == [
        dict(ex.SEARCH, index_names=[ex.UNBOUND])
    ]
    skills = ex.read(ex.PUBLIC / "skills.json")
    assert set(skills) == set(ex.spec.skill_manifest())
    with zipfile.ZipFile(ex.PUBLIC / "team.zip") as z:
        assert z.testzip() is None
        assert sorted(z.namelist()) == sorted(["agent.json", *(v["member"] for v in skills.values())])
        assert json.loads(z.read("agent.json")) == team
        for name, skill in skills.items():
            payload = z.read(skill["member"])
            assert ex.digest(payload) == skill["sha256"]
            assert payload == ex.skill_export(payload, name, ex.spec.skill_manifest()[name])
    mcp = ex.read(ex.PUBLIC / "mcp.json")["tools"]
    assert set(mcp) == ex.spec.MCP_TOOLS
    for name in mcp:
        schema, doc = ex.mcp_schema(name)
        assert schema == mcp[name]["inputs"]
        assert doc == mcp[name]["description"]
    notes = ex.read(ex.PUBLIC / "knowledge.json")["files"]
    assert set(notes) == set(ex.nexent_kb.corpus(park=True))
    for item in notes.values():
        assert ex.digest((ex.PUBLIC.parent / item["source"]).read_bytes()) == item["sha256"]


def fixture():
    """Inject synthetic private fields into the checked-in template, never read the operator's archive."""
    team = ex.read(ex.PUBLIC / "agent.json")
    version = ex.read(ex.PUBLIC / "release.json")["source_version"]
    cfg = ex.release.config(101, {}, routing=version, park_knowledge_id=102)
    report = ex.read(ex.ROOT / "docs/phase34-kb.json")
    report["index_sha256"] = ex.digest(b"private-index")
    kb = dict(ex.SEARCH, index_names=["private-index"])
    entries = ex.unpack((ex.PUBLIC / "team.zip").read_bytes(), [
        "agent.json", *("skills/" + n + ".zip" for n in cfg["new_skills"])
    ])
    team["mcp_info"][0]["mcp_url"] = ex.spec.URL
    roles = {}
    for row in team["agent_info"].values():
        row.update(tenant_id="private-tenant", author="private-user", model_ids=[301, 302],
                   model_params_override={str(i): {"extra_params": {"enable_thinking": False}} for i in (301, 302)})
        for tool in row["tools"]:
            tool.update(metadata={"file_id": "private-file"}, description="private-description")
            if tool["source"] == "local":
                tool["params"] = kb
        roles[row["name"]] = dict(
            id=row["agent_id"], version=version, checked_versions=[0, version],
            pins=[[c, version] for c in row["managed_agents"]], skills=row["skill_names"],
            tools=[t["name"] for t in row["tools"]],
        )
    entries["agent.json"] = ex.encode(team)
    return version, cfg, dict(roles=roles, kb=kb), entries, report


def test_export_strips_unapproved_fields_and_preserves_native_copy():
    version, cfg, state, entries, report = fixture()
    native = ex.archive(entries)
    public, private = ex.build(version, cfg, state, native, report)
    assert private == {"team.zip": native, "agent.json": entries["agent.json"]}
    for name, data in public.items():
        assert data == (ex.PUBLIC / name).read_bytes()
        assert b"private-" not in data
    with zipfile.ZipFile(io.BytesIO(public["team.zip"])) as z:
        assert b"private-" not in z.read("agent.json")


@pytest.mark.parametrize("fault", ["unknown_entry", "changed_skill", "wrong_kb", "stale_pin", "unexpected_tool"])
def test_release_rejects_drift_before_export(fault):
    version, cfg, state, entries, report = fixture()
    if fault == "unknown_entry":
        entries["../secret"] = b"secret"
    elif fault == "changed_skill":
        entries["skills/review-standards.zip"] = ex.archive({"other/SKILL.md": b"secret"})
    elif fault == "wrong_kb":
        report["index_sha256"] = "0" * 64
    elif fault == "stale_pin":
        state["roles"][ex.spec.CHIEF]["pins"][0][1] = version - 1
    else:
        team = json.loads(entries["agent.json"])
        team["agent_info"][str(team["agent_id"])]["tools"][0]["params"] = {"api_key": "private-key"}
        entries["agent.json"] = ex.encode(team)
    with pytest.raises(ValueError):
        ex.build(version, cfg, state, ex.archive(entries), report)
