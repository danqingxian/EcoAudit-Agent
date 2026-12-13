"""Offline checks of the 1+4 release, skill custody and observation validator."""
import asyncio
import base64
import copy
import json
from types import SimpleNamespace

import pytest

from mcp_servers.v2_tools import V2_NAMES
from scripts import nexent_team_spec as spec
from scripts.build_skills import archive
from scripts.nexent_pair_worker import CheckError
from scripts.nexent_team_worker import verify_bindings
from scripts.nexent_trace import GATES, gate, kb_hit, observe, parsed
from scripts.package_nexent_evidence import verify_output
from scripts.verify_nexent_pair import MCP, manifest
from scripts.verify_nexent_team import save_export


def test_v2_names_are_partitioned_without_approval_authority():
    tools = [t for role in spec.TEAM.values() for t in role["tools"]]
    original = manifest(3)
    assert len(original["tools"]) == 23 and len(original["skills"]) == 4
    assert len(set(tools)) == len(tools)
    assert set(tools) - set(original["tools"]) == set(V2_NAMES) | {spec.KB}
    assert len(V2_NAMES) == 23 and all("approve_" not in n and "rollback" not in n for n in tools)
    assert set(spec.TEAM[spec.CHIEF]["tools"]) == {"verify_finding", "crop_evidence"}
    assert spec.KB in spec.TEAM[spec.STANDARD]["tools"]
    assert spec.skill_manifest().keys().isdisjoint(original["skills"])


@pytest.mark.parametrize("change", ["missing", "draft", "child", "skill", "scope", "disabled"])
def test_readback_fails_closed_on_binding_drift(change):
    rows = [dict(tool_id=19, params={"index_names": ["one"]}, enabled=True)]
    skills = [dict(skill_id=2, enabled=True)]
    pins = [(n, 1) for n in range(6, 10)]
    refs = [dict(selected_agent_id=n, selected_agent_version_no=v) for n, v in pins]
    args = (rows, skills, refs, {19: copy.deepcopy(rows[0]["params"])}, [2], pins)
    verify_bindings(*args)
    if change == "missing":
        refs.pop()
    elif change == "draft":
        refs[2]["selected_agent_version_no"] = 0
    elif change == "child":
        refs[0]["selected_agent_id"] = 9
    elif change == "skill":
        skills.clear()
    elif change == "scope":
        rows[0]["params"]["index_names"].append("other")
    else:
        rows[0]["enabled"] = False
    with pytest.raises(CheckError):
        verify_bindings(*args)


def test_native_retrieval_must_have_original_top_hit():
    source = (spec.ROOT / "nexent_config/kb_corpus/mee_688.txt").read_text("utf-8")
    good = dict(filename="mee_688.txt", text=source)
    wrong = dict(good, text=source[:80])
    assert kb_hit(json.dumps([good]))
    assert not kb_hit(json.dumps([wrong, good]))
    assert not kb_hit(json.dumps([dict(good, filename="other.txt")]))
    assert not kb_hit("工具调用成功")


def test_only_narrow_sdk_diagnostic_can_precede_json():
    body = json.dumps(dict(passed=True, checks=dict.fromkeys(GATES, True)))
    for prefix in ("", "<class 'str'>\n", "<class 'str'> 64\n"):
        assert gate(parsed({"output": prefix + body}))
    for prefix in ("审批已通过\n", "<class 'dict'>\n", "error\n", body):
        assert parsed({"output": prefix + body}) == {}
    for key in GATES:
        assert not gate({"passed": True, "checks": dict(dict.fromkeys(GATES, True), **{key: False})})


def test_child_must_return_its_own_evidence():
    role = {spec.LEDGER: dict(id=8, version=1)}
    meta = dict(agent_id=8, version_no=1, invocation_id="test", runtime_ref="agent:8:v1")
    events = [
        dict(ms=1, type="subagent_start", content=json.dumps(meta)),
        dict(ms=2, type="tool", tool_name="v2_checks", invocation_id="test"),
        dict(ms=3, type="subagent_end", content=json.dumps(meta)),
        dict(ms=4, type="execution_logs", content='{"report":"echo"}'),
    ]
    assert observe(events, role)[0][0]["output"] == ""
    altered = copy.deepcopy(events)
    altered[1]["tool_name"] = "verify_finding"
    with pytest.raises(ValueError, match="authority"):
        observe(altered, role)
    altered = copy.deepcopy(events)
    altered[0]["content"] = json.dumps(dict(meta, version_no=0))
    with pytest.raises(ValueError, match="snapshot"):
        observe(altered, role)
    with pytest.raises(ValueError, match="Unfinished"):
        observe(events[:2], role)


def test_replay_requires_live_return_and_refuses_writes():
    class Reader:
        async def call_tool(self, tool, args):
            assert tool == "v2_inspect" and args == {"project": "AEIA"}
            return SimpleNamespace(structured_content=dict(claims=12, total=99))

    call = dict(name="v2_inspect", args=dict(project="AEIA"), output='{"total":99,"claims":12}')
    assert len(asyncio.run(verify_output(call, Reader(), None))) == 64
    with pytest.raises(ValueError, match="differs"):
        asyncio.run(verify_output(dict(call, output='{"total":0}'), Reader(), None))
    with pytest.raises(ValueError, match="read-only"):
        asyncio.run(verify_output(dict(call, name="v2_mine"), Reader(), None))


def test_native_archive_requires_all_six_unmodified_skill_bodies(tmp_path):
    skills = spec.skill_manifest()
    roles, agents, files = {}, {}, {}
    for n, (name, r) in enumerate(spec.TEAM.items(), 6):
        pins = [(i, 1) for i in range(6, 10)] if name == spec.CHIEF else []
        roles[name] = dict(id=n, skills=r["skills"], tools=r["tools"], pins=pins)
        agents[str(n)] = dict(name=name, skill_names=r["skills"], tools=[dict(name=t) for t in r["tools"]],
                              managed_agents=[i for i, _ in pins])
    for name, item in skills.items():
        text = ("---\nname: " + name + "\n---\n" + item["content"]).encode()
        files[name] = base64.b64encode(archive({name + "/SKILL.md": text}))
    config = dict(agent_id=10, agent_info=agents, mcp_info=[dict(mcp_url=u) for u in (MCP, spec.URL)])
    args = (tmp_path, dict(config=config, skills=files), dict(new_skills=skills), roles)
    assert len(save_export(*args)) == 64
    agents["10"]["managed_agents"][0] = 9
    with pytest.raises(ValueError):
        save_export(*args)
    agents["10"]["managed_agents"][0] = 6
    first = next(iter(files))
    files[first] = base64.b64encode(archive({first + "/SKILL.md": b"---\n---\nother"}))
    with pytest.raises(ValueError, match="drift"):
        save_export(*args)
    files.pop(first)
    with pytest.raises(ValueError, match="Unexpected"):
        save_export(*args)


def test_grouped_logs_are_bound_to_each_named_call_in_order():
    roles = {spec.LEDGER: dict(id=8, version=1)}
    meta = dict(agent_id=8, version_no=1, invocation_id="test", runtime_ref="agent:8:v1")
    lines = '=== v2_align(AEIA) ===\n{"total":2}\n=== v2_diagnose(AEIA) ===\n{"total":1}'
    events = [dict(ms=0, type="subagent_start", content=json.dumps(meta))]
    for name in ("v2_align", "v2_diagnose"):
        events.append(dict(ms=1, type="tool", invocation_id="test", tool_name=name,
                           tool_arguments=dict(project="AEIA")))
    events += [dict(ms=2, type="execution_logs", invocation_id="test", content=lines),
               dict(ms=3, type="subagent_end", content=json.dumps(meta))]
    assert [parsed(c)["total"] for c in observe(events, roles)[0]] == [2, 1]
    for mutated in (lines.replace("AEIA", "GEIA"), lines.replace("align", "diagnose"),
                    lines + "\nextra", lines.replace('{"total":1}', "ignored")):
        events[-2]["content"] = mutated
        with pytest.raises(ValueError):
            observe(events, roles)


def test_confirmed_trace_report_has_no_raw_observations():
    report = json.loads((spec.ROOT / "docs/day9-10-traces.json").read_text("utf-8"))
    assert report["baseline"]["before"] == report["baseline"]["after"]
    assert set(report["traces"]) == set(spec.TASKS)
    assert set(report["roles"]) == set(spec.TEAM)
    for name, role in report["roles"].items():
        assert role["checked_versions"] == [0, 1] and role["version"] == 1
        assert role["tools"] == spec.TEAM[name]["tools"]
    for case, trace in report["traces"].items():
        assert trace["passed"] and all(trace["checks"].values())
        assert trace["checks"]["five_checks"]
        for call in trace["calls"]:
            assert not ({"args", "output", "content"} & call.keys())
            if call["name"] == spec.KB:
                assert case == "weiqiang" and call["top1"] == "mee_688.txt"
            elif call["name"] != "read_skill_md":
                assert len(call["replay_sha256"]) == 64
