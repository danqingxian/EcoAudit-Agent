"""Offline safety properties. These fixtures do not count as Nexent runs."""

import inspect
import json
import re

import pytest

from mcp_servers.review_mcp import ReviewTools
from scripts import phase2_nexent as review, phase2_nexent_spec as spec
from scripts.nexent_team_spec import TEAM, skill_manifest


def test_private_team_only_has_review_capabilities():
    spec.check_spec()
    tools = {
        name
        for name, _ in inspect.getmembers(ReviewTools, inspect.isfunction)
        if name.startswith("review_")
    }
    assert tools == spec.MCP_TOOLS
    assert set(spec.TEAM).isdisjoint(TEAM)
    assert set(spec.skill_manifest()).isdisjoint(skill_manifest())
    assert set(spec.TEAM[spec.CHIEF]["tools"]) == {"review_projects", "review_verify"}
    kb = [key for key, r in spec.TEAM.items() if spec.KB in r["tools"]]
    assert kb == ["eco_review_standard"]
    assert all(props["ingroup_permission"] == "PRIVATE" for props in spec.skill_manifest().values())


def test_questions_do_not_leak_the_execution_path_or_answers():
    for question in review.QUESTIONS.values():
        assert not re.search(r"review_|knowledge_base_search|第\d+页|\d+|offset|智能体", question)
        assert len(question) > 12


@pytest.mark.parametrize(
    "hashes,rev",
    [
        ([], 1),
        (["a" * 64], 0),
        (["a" * 64], True),
        (["f" * 64, "f" * 64], 1),
        (["A" * 64], 1),
        (["a" * 65], 1),
        (["a" * 63], 1),
        ("a" * 64, 1),
    ],
)
def test_reject_unscoped_inputs(hashes, rev):
    with pytest.raises(ValueError):
        review.approved(hashes, rev)


def test_authority_is_local_and_matches_before_docker(tmp_path, monkeypatch):
    doc = tmp_path / "manifest.json"
    doc.write_text(json.dumps([dict(sha256="b" * 64), dict(sha256="a" * 64)]))
    grant = review.read_scope(doc, 3)
    assert grant["sha256"] == ["a" * 64, "b" * 64]
    monkeypatch.setattr(review, "load_config", lambda: (grant, {}))
    monkeypatch.setattr(review, "worker", lambda *a, **k: pytest.fail("unexpected run"))
    for request in [dict(grant, revision=2), dict(grant, sha256=["a" * 64])]:
        with pytest.raises(ValueError, match="mismatch"):
            review.run_request("检查材料", request)


@pytest.mark.parametrize(
    "url",
    [
        "http://host.docker.internal:8913/" + "f" * 32 + "/sse",
        "http://host.docker.internal:8914/" + "A" * 32 + "/sse",
        "http://host.docker.internal:8914/" + "a" * 31 + "/sse",
        "http://host.docker.internal:8914/" + "a" * 32 + "/sse?user=x",
        "http://host.docker.internal:8914/" + "a" * 32 + "/sse\n",
        "http://other:8914/" + "a" * 32 + "/sse",
    ],
)
def test_block_unknown_ephemeral_target(url, monkeypatch):
    grant = review.approved(["a" * 64], 4)
    monkeypatch.setattr(review, "load_config", lambda: (grant, {}))
    monkeypatch.setattr(review, "worker", lambda *a, **k: pytest.fail("unexpected run"))
    with pytest.raises(ValueError, match="endpoint"):
        review.run_request("检查材料", grant, ephemeral_url=url)


def test_ephemeral_scope_does_not_touch_existing_grant_or_trace(monkeypatch, tmp_path):
    grant = review.approved(["a" * 64], 4)
    requested = review.approved(["b" * 64], 2)
    url = "http://host.docker.internal:8914/" + "e" * 32 + "/sse"
    monkeypatch.setattr(review, "WORK", tmp_path)
    monkeypatch.setattr(review, "load_config", lambda: (grant, {"frozen": 1}))

    def worker(mode, cfg, binding, question):
        assert mode == "run" and binding == {"frozen": 1}
        assert cfg == dict(requested, ephemeral_url=url)
        return dict(status="failed", tools=[], events=[])

    monkeypatch.setattr(review, "worker", worker)
    result = review.run_request("检查材料", requested, ephemeral_url=url)
    assert not result["checks"]["completed"]
    assert grant == review.approved(["a" * 64], 4)
    assert not list(tmp_path.iterdir())
    with pytest.raises(ValueError, match="endpoint"):
        review.run_request("检查材料", requested, label="equipment", ephemeral_url=url)


def test_activation_drift_rejected(tmp_path, monkeypatch):
    grant = review.approved(["a" * 64], 1)
    cfg = review.config(1, grant)
    active = tmp_path / "active.json"
    monkeypatch.setattr(review, "ACTIVE", active)
    data = dict(
        grant,
        knowledge_id=1,
        binding={},
        binding_digest=review.sha({}),
        service=spec.SERVICE,
        team_digest=review.sha(cfg),
    )
    review.write(active, data)
    assert review.load_config() == (cfg, {})
    active.write_text(json.dumps(dict(data, revision=7)))
    with pytest.raises(ValueError, match="drift"):
        review.load_config()


def test_tool_output_never_implies_verification_or_native_kb_hit():
    trace = {
        "events": [
            {"type": "subagent_start", "ref": "child"},
            {"type": "final_answer", "text": "已通过核验"},
        ],
        "tools": [dict(name="review_verify", success=False), dict(name="legacy", success=True)],
        "status": "completed",
    }
    proof = review.evidence(trace)["checks"]
    assert not any(
        proof[k]
        for k in ("delegated", "located", "read", "verification_called", "scope", "knowledge_hits")
    )
    assert proof["invalid_calls"] == 1


def test_evidence_is_bound_to_a_finding_from_the_same_project():
    def call(name, project, **kwargs):
        return dict(name=name, success=True, args=dict(project=project, **kwargs))

    read = dict(call("review_graph", "p1"), data={"key": "p1", "findings": [{"id": "f1"}]})
    trace = dict(events=[], tools=[read, call("review_verify", "p2", finding="f1")], status="completed")
    assert review.evidence(trace)["checks"]["incomplete_finish"]
    trace["tools"].append(call("review_verify", "p1", finding="f1"))
    proof = review.evidence(trace)["checks"]
    assert not proof["incomplete_finish"] and proof["linked"] == 1


def test_rejected_standard_blocks_partially_verified_answer():
    tools = [
        dict(
            name="review_standards",
            success=True,
            args={"project": "p"},
            data=dict(key="p", findings=[dict(id="F1"), dict(id="F2")]),
        )
    ]
    for idx, passed in [(1, True), (2, False)]:
        tools.append(
            dict(
                name="review_verify",
                success=True,
                args=dict(project="p", finding=f"F{idx}"),
                data=dict(
                    id=f"F{idx}",
                    status="原文已核，判断待补证" if passed else "拒绝",
                    checks=dict(version=True, quote=True, scope=True, calculation=None, standard=passed),
                ),
            )
        )
    trace = dict(
        status="completed", tools=tools, events=[dict(type="final_answer", text="含失效标准限值")]
    )
    result = review.evidence(trace)
    assert result["checks"]["source_verified"] == 1
    assert result["checks"]["release_blocked"]
    assert not result["answer"]
    assert trace["events"][0]["text"]  # Retain the actual run for the authorized offline review.


def test_verified_items_only_keep_matching_successful_tool_text():
    gates = dict(version=True, quote=True, scope=True, calculation=None, standard=None)
    row = dict(id="F3", status="原文已核，判断待补证", text="原件记载尚需核实", pages=[7], checks=gates)
    trace = dict(
        status="completed",
        tools=[
            dict(
                name="review_materials",
                success=True,
                args=dict(project="a"),
                data=dict(key="a", findings=[dict(id="F3", text="未复核时内容")]),
            ),
            dict(
                name="review_verify",
                success=True,
                args=dict(project="a", finding="F3"),
                data=dict(result=dict(row, quotes=["不公开完整原件"])),
            ),
        ],
        events=[dict(type="final_answer", text="未经核实的自由文本")],
    )
    assert review.evidence(trace)["verified_items"] == [dict(row, project="a")]
    trace["tools"].append(
        dict(
            name="review_verify",
            success=True,
            args=dict(project="a", finding="F3"),
            data=dict(row, status="拒绝"),
        )
    )
    assert not review.evidence(trace)["verified_items"]
    assert review.evidence(trace)["checks"]["release_blocked"]


def test_preflight_enforces_complete_task_revision():
    from scripts.phase2_nexent_worker import verify_envelope
    from scripts.nexent_pair_worker import CheckError

    expected = review.approved(["e" * 64, "d" * 64], 4)
    verify_envelope({"result": dict(expected, projects=[])}, expected)
    for bad in (
        dict(expected, revision=3),
        dict(expected, sha256=["e" * 64]),
        {},
        dict(expected, revision=True),
    ):
        with pytest.raises(CheckError):
            verify_envelope(bad, expected)


@pytest.mark.parametrize("calc,standard,expected", [(None, None, 0), (True, None, 0), (True, True, 1)])
def test_record_only_executed_gate_checks(calc, standard, expected):
    trace = dict(
        status="completed",
        events=[],
        tools=[
            dict(
                name="review_materials",
                success=True,
                args=dict(project="p"),
                data=dict(key="p", findings=[dict(id="x")]),
            ),
            dict(
                name="review_verify",
                success=True,
                args=dict(project="p", finding="x"),
                data=dict(
                    id="x",
                    status="原文已核，判断待补证",
                    checks=dict(
                        version=True, quote=True, scope=True, calculation=calc, standard=standard
                    ),
                ),
            ),
        ],
    )
    checks = review.evidence(trace)["checks"]
    assert checks["source_verified"] == 1
    assert checks["five_applied_and_passed"] == expected
