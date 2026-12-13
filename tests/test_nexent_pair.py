"""The live Nexent call is opt-in. These tests exercise its offline guards."""

import io
import json
import zipfile

import pytest

from scripts.nexent_pair_worker import ASSETS, PAIR, CheckError, check_bindings, digest, proof
from scripts.verify_nexent_pair import verify_archive


ROLES = {"parent": {"id": 7, "version": 3}, "child": {"id": 8, "version": 2}}


def test_binding_rejects_imported_stale_child_and_draft_only_skills():
    tools = [{"tool_id": 1, "enabled": True}]
    skills = [{"skill_id": 2, "enabled": True}]
    pin = [{"selected_agent_id": 8, "selected_agent_version_no": 2}]
    check_bindings(tools, skills, pin, [1], [2], ROLES["child"])
    with pytest.raises(CheckError, match="skill_id"):
        check_bindings(tools, [], pin, [1], [2], ROLES["child"])
    for wrong in (None, 0, 1):
        pin[0]["selected_agent_version_no"] = wrong
        with pytest.raises(CheckError, match="child_pin"):
            check_bindings(tools, skills, pin, [1], [2], ROLES["child"])


def trace():
    detail = dict(agent_id=8, version_no=2, invocation_id="test", runtime_ref="agent:8:v2")
    def skill(role):
        return dict(type="tool", tool_name="read_skill_md",
                    tool_arguments={"skill_name": PAIR[role]["skill"]})

    return [
        skill("parent"),
        dict(type="tool", tool_name="search_assets",
             tool_arguments={"project_code": "SPEC", "keyword": "DA001"}),
        dict(type="execution_logs", content="先确认查的是哪套设施 SPEC_P001_TXT_L003 1.08 t"),
        dict(type="subagent_start", content=json.dumps(detail)),
        dict(skill("child"), invocation_id="test"),
        dict(type="tool", tool_name="reconcile_carbon_documents", invocation_id="test",
             tool_arguments={"report_codes": ["DEMO", "SPEC"], "facility_id": "DA001"}),
        dict(type="execution_logs", invocation_id="test",
             content="固定设施与核算范围 review fill_kg 1080 300 " + " ".join(ASSETS)),
        dict(type="subagent_end", content=json.dumps(detail)),
        dict(type="final_answer", content="需复核 1080 kg 300 kg 4 次 " + " ".join(ASSETS)),
    ]


def test_proof_requires_runtime_evidence_and_omits_raw_text():
    events = trace()
    events.insert(0, {"type": "other", "content": "private test string"})
    result = proof(events, ROLES)
    assert result["passed"] and result["child_invocations"] == 1
    assert "private test string" not in json.dumps(result)
    assert not proof([events[-1]], ROLES)["passed"]


@pytest.mark.parametrize("missing", [0, 1, 2, 4, 5, 6, 8])
def test_requested_calls_or_prompt_text_are_insufficient(missing):
    events = trace()
    del events[missing]
    assert not proof(events, ROLES)["passed"]


def test_proof_rejects_draft_fallback_and_misattribution():
    events = trace()
    events[3]["content"] = events[3]["content"].replace("v2", "v0")
    with pytest.raises(CheckError, match="unexpected_child_runtime"):
        proof(events, ROLES)
    events = trace()
    events[5]["invocation_id"] = "other"
    with pytest.raises(CheckError, match="unattributed_event"):
        proof(events, ROLES)


def test_child_summary_does_not_count_as_parent_retrieval():
    events = trace()
    events.insert(-1, events.pop(2))
    assert not proof(events, ROLES)["passed"]


@pytest.mark.parametrize("changed", ["tool_params", "skill_body"])
def test_archive_rejects_unexpected_configuration_before_install(changed):
    config = dict(baseline_id=1, mcp="local", tools=["read"], skills={"skill": digest("ok")})
    item = dict(name="ecoaudit_coating_review", managed_agents=[], skill_names=["skill"],
                tools=[dict(name="read", params={"extra": True} if changed == "tool_params" else {})])
    data = dict(agent_id=1, agent_info={"1": item}, mcp_info=[{"mcp_url": "local"}])
    inner, outer = io.BytesIO(), io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        body = "changed" if changed == "skill_body" else "ok"
        z.writestr("skill/SKILL.md", "---\nname: skill\n---\n" + body)
    with zipfile.ZipFile(outer, "w") as z:
        z.writestr("agent.json", json.dumps(data))
        z.writestr("skills/skill.zip", inner.getvalue())
    with pytest.raises(ValueError, match="baseline"):
        verify_archive(outer.getvalue(), config)
