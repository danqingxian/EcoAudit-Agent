"""Local Nexent 2.8.5 worker sent over docker exec stdin, no login data."""

import asyncio
import base64
import hashlib
import io
import json
import re
import time
import traceback
import uuid
import zipfile


PAIR = {
    "child": {
        "name": "ecoaudit_v21_probe_ledger",
        "display_name": "EcoAudit v2.1 联调 · 账本核查",
        "description": "专门核对 DEMO 和 SPEC 中 DA001 的装填量和更换次数。",
        "skill": "coating-engineering-balance-auditor",
        "tool": "reconcile_carbon_documents",
        "prompt": (
            "只做合成档案只读联调。先调用 read_skill_md 读取 "
            "coating-engineering-balance-auditor，再调用 reconcile_carbon_documents，"
            "report_codes 为 [\"DEMO\",\"SPEC\"]，facility_id 为 DA001。"
            "只依据工具返回列出全部装填量（kg）和每一条对应的原始 asset_id、更换次数、"
            "冲突项及待核实事项。不得推测或擅自采信。用 final_answer 交还结果。"
        ),
    },
    "parent": {
        "name": "ecoaudit_v21_probe_chief",
        "display_name": "EcoAudit v2.1 联调 · 主控",
        "description": "仅在合成档案中验证主控检索与账本子代理调度。",
        "skill": "coating-multimodal-asset-indexer",
        "tool": "search_assets",
        "prompt": (
            "按顺序完成只读联调，禁止跳步。先调用 read_skill_md 读取 "
            "coating-multimodal-asset-indexer，调用 search_assets，"
            "project_code 为 SPEC，keyword 为 DA001。然后必须调用唯一的账本核查子代理，"
            "委托其读取工程核算技能并用工具核对 DEMO 与 SPEC 的 DA001。"
            "最后用 final_answer 汇总所有装填量（kg）、每条对应的原始 asset_id、"
            "更换次数与待核实问题。保留冲突，不裁决。"
        ),
    },
}

QUESTION = (
    "请按联调流程读技能、检索 SPEC，再委托账本子代理核查 DEMO、SPEC 的 DA001。"
    "逐条给出所有装填量的 kg 值与原始证据 ID，说明更换次数和需要复核的问题。"
)
ASSETS = {"DEMO_P001_TXT_L004", "DEMO_P002_TXT_L003", "SPEC_P001_TXT_L003"}


class CheckError(Exception):
    """A static diagnostic, never backend exception text."""


def check(condition, code):
    if not condition:
        raise CheckError(code)


def digest(value):
    return hashlib.sha256(value.encode("utf8")).hexdigest()


def check_bindings(tools, skills, relations, expected_tools, expected_skills, child):
    # Never let a draft lookup stand in for a versioned read.
    for records, key, expected in ((tools, "tool_id", expected_tools),
                                   (skills, "skill_id", expected_skills)):
        check(all(r["enabled"] and not r.get("params") for r in records),
              "disabled_or_parameterized_binding")
        check(sorted(r[key] for r in records) == sorted(expected), "wrong_" + key)
    pins = [(r["selected_agent_id"], r["selected_agent_version_no"]) for r in relations]
    check(pins == ([(child["id"], child["version"])] if child else []), "wrong_child_pin")


def read_bindings(agent, tenant, version, tools, skills, child=None):
    from database.agent_db import query_sub_agent_relations
    from database.skill_db import query_skill_instances_by_agent_id
    from database.tool_db import query_tool_instances_by_agent_id

    check_bindings(query_tool_instances_by_agent_id(agent, tenant, version_no=version),
                   query_skill_instances_by_agent_id(agent, tenant, version_no=version),
                   query_sub_agent_relations(agent, tenant, version_no=version),
                   tools, skills, child)


def baseline(p):
    from database.client import get_db_session
    from database.db_models import AgentInfo, McpRecord, ModelRecord, ToolInfo
    from database.skill_db import get_skill_by_name

    with get_db_session() as db:
        base = db.query(AgentInfo).filter_by(agent_id=p["baseline_id"], version_no=0,
                                            delete_flag="N").one()
        owner, tenant, models = base.created_by, base.tenant_id, base.model_ids
        check(owner and tenant and models and base.agent_origin == "USER"
              and base.name == "ecoaudit_coating_review" and base.ingroup_permission == "PRIVATE"
              and base.current_version_no is None and not base.is_a2a, "unexpected_baseline")
        model_rows = db.query(ModelRecord.model_id).filter_by(
            tenant_id=tenant, model_type="llm", delete_flag="N", connect_status="available"
        ).filter(ModelRecord.model_id.in_(models))
        check({r.model_id for r in model_rows} == set(models), "model_not_ready")
        mcp = db.query(McpRecord).filter_by(mcp_name="ecoaudit", tenant_id=tenant,
                                            delete_flag="N", enabled=True).one()
        check(mcp.user_id == owner and mcp.mcp_server == p["mcp"] and not mcp.market_id,
              "unexpected_mcp")
        settings = dict(group_ids=base.group_ids, model_ids=models,
                        model_params_override=base.model_params_override)
        rows = db.query(ToolInfo).filter_by(author=tenant, usage="ecoaudit", source="mcp",
                                             delete_flag="N", is_available=True)
        selected = [r for r in rows if r.name in p["tools"]]
        tools = {r.name: r.tool_id for r in selected}
        check(len(selected) == len(tools) == len(p["tools"]) == 23, "tool_set")
    skills = {}
    for name, expected in p["skills"].items():
        skill = get_skill_by_name(name, tenant)
        check(skill and skill["created_by"] == owner and skill["ingroup_permission"] == "PRIVATE"
              and not skill["tool_ids"] and digest(skill["content"].strip()) == expected,
              "unexpected_skill")
        skills[name] = skill["skill_id"]
    check(len(skills) == 4, "skill_set")
    read_bindings(p["baseline_id"], tenant, 0, tools.values(), skills.values())
    return owner, tenant, settings, tools, skills


def backup(p, owner, tenant):
    from consts.model import ExportAndImportDataFormat
    from management.services.agent.transfer import (
        collect_skill_zip_entries, export_agent_dict_for_repository_impl,
    )

    aid = p["baseline_id"]
    raw = asyncio.run(export_agent_dict_for_repository_impl(aid, tenant, owner, 0))
    data = ExportAndImportDataFormat.model_validate(raw).model_dump(mode="json")
    check(list(data["agent_info"]) == [str(aid)], "unexpected_agents")
    agent = data["agent_info"][str(aid)]
    check(sorted(t["name"] for t in agent["tools"]) == sorted(p["tools"])
          and not any(t.get("params") for t in agent["tools"])
          and sorted(agent["skill_names"]) == sorted(p["skills"])
          and [r["mcp_url"] for r in data["mcp_info"]] == [p["mcp"]], "export_mismatch")
    entries = collect_skill_zip_entries(agent_id=aid, tenant_id=tenant, version_no=0)
    check(sorted(e.skill_name for e in entries) == sorted(p["skills"]), "missing_skill_archives")
    # Compare actual contents, independent of ZIP timestamps and DB iteration order.
    agent["tools"].sort(key=lambda t: t["name"])
    agent["skill_names"].sort()
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False)
    fingerprints = {}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("agent.json", canonical)
        for e in entries:
            blob = base64.b64decode(e.skill_zip_base64, validate=True)
            with zipfile.ZipFile(io.BytesIO(blob)) as nested:
                fingerprints[e.skill_name] = {
                    k: hashlib.sha256(nested.read(k)).hexdigest() for k in nested.namelist()
                }
            z.writestr("skills/" + e.skill_name + ".zip", blob)
    if p["mode"] == "backup":
        print("ARCHIVE " + base64.b64encode(out.getvalue()).decode("ascii"), flush=True)
    return digest(canonical + json.dumps(fingerprints, sort_keys=True))


def install_pair(owner, tenant, settings, tools, skills, allow_create):
    """Import the constrained two-role manifest via native services, child first."""
    from consts.model import SkillInstanceInfoRequest, ToolInstanceInfoRequest
    from database.agent_db import create_agent, insert_related_agent, search_agent_info_by_agent_id
    from database.client import get_db_session
    from database.db_models import AgentInfo
    from database.tool_db import create_or_update_tool_by_tool_info
    from management.services.agent.versions import publish_version_impl
    from management.services.skill.service import SkillService

    existing = {}
    with get_db_session() as db:
        for role, spec in PAIR.items():
            item = db.query(AgentInfo).filter_by(
                name=spec["name"], tenant_id=tenant, version_no=0, delete_flag="N"
            ).one_or_none()
            if item:
                check(item.created_by == owner and item.current_version_no, "name_collision")
                existing[role] = (item.agent_id, item.current_version_no)
    check(len(existing) == 2 or (allow_create and not existing), "missing_or_partial_pair")
    pair = {}
    for role in ("child", "parent"):
        spec = PAIR[role]
        child = pair.get("child")
        tid, sid = tools[spec["tool"]], skills[spec["skill"]]
        info = {k: spec[k] for k in ("name", "prompt", "display_name", "description")}
        info.update(settings, ingroup_permission="PRIVATE", is_a2a=False,
                    is_main_agent=role == "parent", max_steps=8, enabled=True,
                    enable_protocol_repair_retry=True, allow_chat_metadata=False,
                    provide_run_summary=False)

        if existing:
            aid, version = existing[role]
        else:
            aid = create_agent(info, tenant, owner)["agent_id"]
            create_or_update_tool_by_tool_info(
                ToolInstanceInfoRequest(tool_id=tid, agent_id=aid, params={}, enabled=True),
                tenant, owner)
            SkillService(tenant_id=tenant).create_or_update_skill_instance(
                SkillInstanceInfoRequest(skill_id=sid, agent_id=aid, enabled=True), tenant, owner)
            if child:
                check(insert_related_agent(aid, child["id"], tenant, owner, version_no=0,
                                           selected_agent_version_no=child["version"]),
                      "relation_not_saved")
            read_bindings(aid, tenant, 0, [tid], [sid], child)
            draft = search_agent_info_by_agent_id(aid, tenant, version_no=0)
            check(draft["ingroup_permission"] == "PRIVATE" and not draft["is_a2a"]
                  and draft["current_version_no"] is None, "unsafe_publication")
            version = publish_version_impl(aid, tenant, owner, version_name="EcoAudit v2.1 1+1",
                                           release_note="DEMO + SPEC private probe")["version_no"]
        check(version > 0, "unpublished")
        for v in (0, version):
            row = search_agent_info_by_agent_id(aid, tenant, version_no=v)
            check(row["version_no"] == v and row["created_by"] == owner
                  and row["agent_origin"] == "USER"
                  and (v or row["current_version_no"] == version)
                  and all(row.get(k) == value for k, value in info.items()), "pair_drift")
            read_bindings(aid, tenant, v, [tid], [sid], child)
        pair[role] = dict(id=aid, version=version, skill=spec["skill"], tool=spec["tool"],
                          checked_versions=[0, version], pinned_child=(
                              [child["id"], child["version"]] if child else None))
    return pair


def ref(role):
    return f"agent:{role['id']}:v{role['version']}"


def proof(events, pair):
    """Keep only expected evidence. A tool request alone is not a successful run."""
    child = pair["child"]
    starts, ends, calls, answer = [], [], [], []
    logs = {"parent": [], "child": []}
    active = None
    errors = 0
    for e in events:
        kind, text = e.get("type"), e.get("content") or ""
        if kind in {"subagent_start", "subagent_end"}:
            detail = json.loads(text)
            invocation = detail.get("invocation_id")
            check(invocation and str(detail["agent_id"]) == str(child["id"])
                  and detail["version_no"] == child["version"]
                  and detail["runtime_ref"] == ref(child), "unexpected_child_runtime")
            if kind == "subagent_start":
                check(not active, "nested_child")
                active = invocation
                starts.append(invocation)
            else:
                check(active == invocation, "bad_child_end")
                ends.append(invocation)
                active = None
            continue
        role = "child" if active else "parent"
        if kind in {"tool", "execution_logs", "final_answer"}:
            check((e.get("invocation_id") or None) == active, "unattributed_event")
        if kind == "tool":
            name, args = e.get("tool_name"), e.get("tool_arguments") or {}
            if name == "read_skill_md" and args.get("skill_name") == PAIR[role]["skill"]:
                calls.append([role, "read_skill_md", args["skill_name"]])
            if (role == "parent" and name == "search_assets"
                    and args.get("project_code") == "SPEC" and args.get("keyword") == "DA001"):
                calls.append([role, name, "SPEC/DA001"])
            if (role == "child" and name == "reconcile_carbon_documents"
                    and sorted(args.get("report_codes", [])) == ["DEMO", "SPEC"]
                    and args.get("facility_id") == "DA001"):
                calls.append([role, name, "DEMO+SPEC/DA001"])
        # The parent's delegation result can repeat its child's evidence.
        # Only count the parent's own retrieval before delegation.
        if kind == "execution_logs" and (active or not starts):
            logs[role].append(text)
        if kind == "final_answer" and ends and not active:
            answer.append(text)
        if kind == "error":
            errors += 1
    parent_log, child_log = ("".join(logs[r]) for r in ("parent", "child"))
    final = "".join(answer).replace("\\_", "_")
    ids = sorted(ASSETS.intersection(
        re.findall(r"(?<![A-Za-z0-9_])[A-Z]+_P\d+_TXT_L\d+(?![A-Za-z0-9_])", final)))
    cleaned = final.replace("*", "").replace(",", "")
    checks = {
        "child_invoked": len(starts) == 1 and starts == ends,
        "calls": [(r, tool) for r, tool, _ in calls] == [
            (r, t) for r in ("parent", "child") for t in ("read_skill_md", PAIR[r]["tool"])],
        "parent_skill_read": "先确认查的是哪套设施" in parent_log,
        "child_skill_read": "固定设施与核算范围" in child_log,
        "search_result": "SPEC_P001_TXT_L003" in parent_log and "1.08 t" in parent_log,
        "reconcile_result": all(k in child_log for k in ASSETS | {"review", "fill_kg", "1080", "300"}),
        "citations": len(ids) == 3,
        "quantities": all(re.search(r"(?<![\d.])" + v + r"(?:\.0+)?\s*(kg|千克)(?![A-Za-z])",
                                    cleaned, re.I)
                          for v in ("1080", "300")),
        "replacement": bool(re.search(r"(?<![\d.])4\s*次", cleaned)),
        "review": any(w in final for w in ("复核", "冲突", "需核", "核实", "待核", "差异")),
        "no_errors": errors == 0,
    }
    return dict(passed=all(checks.values()), checks=checks, calls=calls,
                runtime_refs={r: ref(item) for r, item in pair.items()},
                child_invocations=len(starts), final_evidence_ids=ids,
                final_sha256=digest(final), tool_output_sha256={
                    "parent": digest(parent_log), "child": digest(child_log)})


async def probe(owner, tenant, pair):
    from agents.agent_run_manager import agent_run_manager
    from consts.model import AgentRequest
    from infrastructure.concurrency import runtime_thread_manager
    from management.services.agent.service import prepare_agent_run
    from management.services.knowledge_base.mount import MANAGED_CLASSES
    from nexent.core.agents.run_agent import agent_run
    from nexent.core.concurrency import set_default_thread_manager

    runtime_thread_manager.start()
    set_default_thread_manager(runtime_thread_manager)
    run = None
    status = "failed"
    started = time.monotonic()
    cid = -int(uuid.uuid4().int % 2**48)
    try:
        req = AgentRequest(query=QUESTION, conversation_id=cid, history=[],
                           agent_id=pair["parent"]["id"], version_no=pair["parent"]["version"],
                           is_debug=True, enable_automation_tool=False)
        run, _ = await prepare_agent_run(agent_request=req, user_id=owner, tenant_id=tenant,
                                         allow_memory_search=False)
        parent = run.agent_config
        check(len(parent.worker_agents) == 1 and not parent.worker_agents[0].worker_agents,
              "runtime_topology")
        for role, config in (("parent", parent), ("child", parent.worker_agents[0])):
            check(config.runtime_ref == ref(pair[role]) and not config.external_a2a_agents,
                  "runtime_version")
            check(not any(t.class_name in MANAGED_CLASSES | {"IndependentAidpSearchTool"}
                          for t in config.tools), "unexpected_knowledge_base")
            check([(t.usage, t.name) for t in config.tools if t.source == "mcp"]
                  == [("ecoaudit", PAIR[role]["tool"])], "unexpected_runtime_mcp")
        events = []
        async for chunk in agent_run(run, thread_manager=runtime_thread_manager):
            events.append(json.loads(chunk))
        events.extend(json.loads(msg) for msg in run.observer.get_cached_message())
        result = proof(events, pair)
        status = "completed"
        return dict(result, knowledge_tools=[], seconds=round(time.monotonic() - started, 2))
    finally:
        if run:
            agent_run_manager.unregister_agent_run(cid, owner, status=status, agent_run_info=run)
        await runtime_thread_manager.shutdown(timeout=8)


def execute(p):
    owner, tenant, settings, tools, skills = baseline(p)
    if p["mode"] == "run":
        return asyncio.run(probe(owner, tenant, p["pair"]))
    checksum = backup(p, owner, tenant)
    report = dict(baseline_id=p["baseline_id"], tool_count=len(tools),
                  skill_count=len(skills), baseline_digest=checksum)
    if p["mode"] != "backup":
        check(checksum == p["checksum"], "baseline_changed")
        report["pair"] = install_pair(owner, tenant, settings, tools, skills,
                                      p["mode"] == "install")
    return report


if __name__ == "__main__":
    try:
        result = execute(payload)  # supplied on stdin by verify_nexent_pair.py
    except Exception as exc:
        frames = traceback.extract_tb(exc.__traceback__)
        detail = str(exc) if isinstance(exc, CheckError) else type(exc).__name__
        print("CHECK_FAILED", detail, [f.lineno - 1 for f in frames if f.filename == "<stdin>"])
        raise SystemExit(1)
    print("REPORT " + json.dumps(result), flush=True)
