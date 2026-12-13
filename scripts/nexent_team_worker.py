"""Runs inside the pinned Nexent image via verify_nexent_team.py, using only native services."""
import asyncio
import json
import time
import uuid

if __package__:
    from .nexent_pair_worker import backup, baseline, check, ref
else:
    from nexent_pair_worker import backup, baseline, check, ref


def catalog(p, owner, tenant, tools, apply):
    from database.client import get_db_session
    from database.db_models import KnowledgeRecord, McpRecord, ToolInfo
    from management.services.mcp.registration import add_mcp_service
    from management.services.tool.discovery import get_tool_from_remote_mcp_server

    service = p["service"]
    with get_db_session() as db:
        kb = db.query(KnowledgeRecord).filter_by(
            knowledge_id=p["knowledge_id"], tenant_id=tenant, created_by=owner,
            ingroup_permission="PRIVATE", delete_flag="N").one()
        index = kb.index_name
        check(index and kb.knowledge_name.startswith("EcoAudit v2"), "unrelated_index")
        row = db.query(McpRecord).filter_by(mcp_name=service, tenant_id=tenant,
                                            delete_flag="N").one_or_none()
        new = row is None
        if not new:
            check(row.user_id == owner and row.enabled and row.mcp_server == p["url"]
                  and row.ingroup_permission == "PRIVATE", "other_service")
    if new:
        check(apply, "service_not_registered")
        asyncio.run(add_mcp_service(
            tenant_id=tenant, user_id=owner, name=service, description="EcoAudit v2",
            source="local", server_url=p["url"], tags=None, authorization_token=None,
            container_config=None, registry_json=None, enabled=True,
            group_ids="", ingroup_permission="PRIVATE"))
    expected = {name for role in p["team"].values() for name in role["tools"]
                if name.startswith("v2_")}

    def scan():
        with get_db_session() as db:
            rows = db.query(ToolInfo).filter_by(author=tenant, usage=service, source="mcp",
                                                 delete_flag="N", is_available=True).all()
            check(len({r.name for r in rows}) == len(rows), "duplicate_mcp")
            return {r.name: r.tool_id for r in rows}

    found = scan()
    if apply:
        # The platform-wide scan also rewrites other MCP descriptions and schemas.
        # Use its discovery service but only add missing rows on this private MCP and sync its descriptions.
        from database.client import filter_property
        discovered = asyncio.run(get_tool_from_remote_mcp_server(service, p["url"], tenant))
        check(len(discovered) == len(expected) and {t.name for t in discovered} == expected
              and set(found) <= expected, "discovery_mismatch")
        with get_db_session() as db:
            for t in discovered:
                check(t.source == "mcp" and t.usage == service and t.name.isidentifier(),
                      "unexpected_mcp_tool")
                if t.name in found:
                    record = db.query(ToolInfo).filter_by(
                        tool_id=found[t.name], author=tenant, usage=service, source="mcp",
                        name=t.name, delete_flag="N", is_available=True).one()
                    check(record.inputs == t.inputs, "schema_drift_" + t.name)
                    if record.description != t.description:
                        record.description = t.description
                    continue
                row = filter_property(t.__dict__, ToolInfo)
                row.update(created_by=owner, updated_by=owner, author=tenant, is_available=True)
                db.add(ToolInfo(**row))
        found = scan()
    check(set(found) == expected, "catalog_mismatch_" + str(len(found)))
    tools.update(found)
    with get_db_session() as db:
        native = db.query(ToolInfo).filter_by(name="knowledge_base_search", source="local",
                                               class_name="KnowledgeBaseSearchTool",
                                               delete_flag="N", is_available=True).one()
        tools[native.name] = native.tool_id
    return dict(index_names=[index], top_k=3, search_mode="accurate", rerank=False)


def bind_skills(p, owner, tenant, apply):
    from database.skill_db import get_skill_by_name
    from management.services.skill.service import SkillService

    result = {}
    for name, props in p["new_skills"].items():
        row = get_skill_by_name(name, tenant)
        if not row and apply:
            SkillService(tenant_id=tenant).create_skill(dict(props), tenant, owner)
            row = get_skill_by_name(name, tenant)
        check(row and row["created_by"] == owner and not row["tool_ids"]
              and row["ingroup_permission"] == "PRIVATE"
              and row["description"] == props["description"]
              and row["content"].strip() == props["content"], "skill_drift_" + name)
        result[name] = row["skill_id"]
    return result


def verify_bindings(actual, skills, relations, wanted, skill_ids, pins):
    check(all(t["enabled"] for t in actual) and len(actual) == len(wanted) and
          {t["tool_id"]: t["params"] for t in actual} == wanted, "tool_or_kb_drift")
    check(all(s["enabled"] for s in skills) and sorted(s["skill_id"] for s in skills)
          == sorted(skill_ids), "skills_drift")
    check(sorted((r["selected_agent_id"], r["selected_agent_version_no"]) for r in relations)
          == sorted(pins), "relation_drift")


def deploy(p, owner, tenant, settings, tools, kb, skills, apply):
    from consts.model import SkillInstanceInfoRequest, ToolInstanceInfoRequest
    from database.agent_db import (create_agent, insert_related_agent, query_sub_agent_relations,
                                   search_agent_info_by_agent_id)
    from database.client import get_db_session
    from database.db_models import AgentInfo
    from database.skill_db import query_skill_instances_by_agent_id
    from database.tool_db import create_or_update_tool_by_tool_info, query_tool_instances_by_agent_id
    from management.services.agent.versions import publish_version_impl
    from management.services.skill.service import SkillService

    roles = {}

    def install(name):
        spec = p["team"][name]
        main = name == p["chief"]
        pins = [(r["id"], r["version"]) for r in roles.values()] if main else []
        check(len(pins) == (4 if main else 0), "invalid_topology")
        params = {tools[t]: kb if t == "knowledge_base_search" else {} for t in spec["tools"]}
        sids = [skills[key] for key in spec["skills"]]
        info = {k: spec[k] for k in ("name", "display_name", "description", "prompt")}
        info.update(settings, ingroup_permission="PRIVATE", is_a2a=False, enabled=True,
                    is_main_agent=main, max_steps=18 if main else 13,
                    enable_protocol_repair_retry=True, allow_chat_metadata=False,
                    provide_run_summary=False)
        with get_db_session() as db:
            row = db.query(AgentInfo).filter_by(tenant_id=tenant, version_no=0,
                                                 delete_flag="N").filter(
                (AgentInfo.name == name) | (AgentInfo.display_name == info["display_name"])
            ).one_or_none()
            if row:
                check(row.created_by == owner and row.name == name
                      and row.agent_id != p["baseline_id"], "name_collision")
            aid, version = (row.agent_id, row.current_version_no) if row else (None, None)

        def inspect(v):
            draft = search_agent_info_by_agent_id(aid, tenant, version_no=v)
            check(draft["version_no"] == v and draft["created_by"] == owner
                  and draft["agent_origin"] == "USER"
                  and (v or draft["current_version_no"] == version), "unexpected_owner_or_version")
            for k, value in info.items():
                check(draft.get(k) == value, name + "_drift_" + k)

        def bindings(v):
            verify_bindings(query_tool_instances_by_agent_id(aid, tenant, version_no=v),
                            query_skill_instances_by_agent_id(aid, tenant, version_no=v),
                            query_sub_agent_relations(aid, tenant, version_no=v),
                            params, sids, pins)

        if aid is None:
            check(apply, "missing_agent")
            aid = create_agent(info, tenant, owner)["agent_id"]
        # Day 11 may have published a newer, differently bound natural-language release.
        # Historical replay still checks V1 itself, never the newer draft in its place.
        if version and version > 1:
            inspect(1)
            bindings(1)
            roles[name] = dict(id=aid, version=1, pins=pins, checked_versions=[1],
                               tools=spec["tools"], skills=spec["skills"])
            return
        inspect(0)
        if version is None:
            check(apply, "not_published")
            # Resume only an identical private draft. No updates to a released agent.
            for tid, args in params.items():
                create_or_update_tool_by_tool_info(ToolInstanceInfoRequest(
                    tool_id=tid, agent_id=aid, params=args, enabled=True), tenant, owner)
            for sid in sids:
                SkillService(tenant_id=tenant).create_or_update_skill_instance(
                    SkillInstanceInfoRequest(skill_id=sid, agent_id=aid), tenant, owner)
            linked = query_sub_agent_relations(aid, tenant, version_no=0)
            for cid, ver in pins:
                if not any(r["selected_agent_id"] == cid for r in linked):
                    check(insert_related_agent(aid, cid, tenant, owner, version_no=0,
                                               selected_agent_version_no=ver), "pin_failed")
            bindings(0)
            version = publish_version_impl(aid, tenant, owner, version_name="EcoAudit v2.1 1+4",
                                           release_note=spec["display_name"])["version_no"]
        check(version == 1, "unexpected_release")
        for v in (0, version):
            inspect(v)
            bindings(v)
        roles[name] = dict(id=aid, version=version, pins=pins, checked_versions=[0, version],
                           tools=spec["tools"], skills=spec["skills"])

    for name in p["team"]:
        if name != p["chief"]:
            install(name)
    install(p["chief"])
    return roles


def export(roles, chief, owner, tenant, *, count=5):
    from consts.model import ExportAndImportDataFormat
    from management.services.agent.transfer import (
        collect_skill_zip_entries, export_agent_dict_for_repository_impl)

    aid = roles[chief]["id"]
    version = roles[chief]["version"]
    raw = asyncio.run(export_agent_dict_for_repository_impl(aid, tenant, owner, version))
    data = ExportAndImportDataFormat.model_validate(raw).model_dump(mode="json")
    entries = collect_skill_zip_entries(agent_id=aid, tenant_id=tenant, version_no=version)
    check(len(entries) == 6 and len(data["agent_info"]) == count, "incomplete_native_export")
    return dict(config=data, skills={e.skill_name: e.skill_zip_base64 for e in entries})


def execute(p):
    owner, tenant, settings, tools, _ = baseline(p)
    install = p["mode"] == "install"
    if p["mode"] == "run":
        return asyncio.run(probe(p, owner, tenant))
    check(backup(p, owner, tenant) == p["checksum"], "baseline_changed_before")
    kb = catalog(p, owner, tenant, tools, install)
    skills = bind_skills(p, owner, tenant, install)
    roles = deploy(p, owner, tenant, settings, tools, kb, skills, install)
    result = dict(roles=roles, baseline_digest=p["checksum"], kb=kb)
    if p["mode"] in {"install", "export"}:
        result["export"] = export(roles, p["chief"], owner, tenant)
    check(backup(p, owner, tenant) == p["checksum"], "baseline_changed_after")
    return result

async def probe(p, owner, tenant):
    from agents.agent_run_manager import agent_run_manager
    from consts.model import AgentRequest
    from infrastructure.concurrency import runtime_thread_manager
    from management.services.agent.service import prepare_agent_run
    from management.services.knowledge_base.mount import MANAGED_CLASSES
    from nexent.core.agents.run_agent import agent_run
    from nexent.core.concurrency import set_default_thread_manager

    runtime_thread_manager.start()
    set_default_thread_manager(runtime_thread_manager)
    cid = -int(uuid.uuid4().int % 2**48)
    run, status = None, "failed"
    start = time.monotonic()
    events = []

    def observe(message):
        evt = json.loads(message)
        if evt["type"] in {"tool", "execution_logs", "subagent_start", "subagent_end",
                           "search_content", "error", "final_answer", "token_count", "warning"}:
            # Preserve tool observations, invocation boundaries, not model-private streams.
            entry = {k: evt[k] for k in ("type", "invocation_id", "tool_name", "tool_arguments",
                                        "content") if k in evt}
            entry["ms"] = round(1000 * (time.monotonic() - start))
            if evt["type"] == "tool":
                entry.pop("content", None)
            events.append(entry)

    try:
        roles = p["roles"]
        req = AgentRequest(query=p["question"], conversation_id=cid, history=[],
                           agent_id=roles[p["chief"]]["id"], version_no=1, is_debug=True,
                           enable_automation_tool=False)
        run, _ = await prepare_agent_run(agent_request=req, user_id=owner, tenant_id=tenant,
                                         allow_memory_search=False)
        root = run.agent_config
        configs = {cfg.runtime_ref: cfg for cfg in [root, *root.worker_agents]}
        check(len(configs) == 5 and len(root.worker_agents) == 4
              and not any(c.worker_agents for c in root.worker_agents), "runtime_topology")
        for name, role in roles.items():
            cfg = configs[ref(role)]
            check(not cfg.external_a2a_agents, "external_worker")
            expected = {("ecoaudit_v2" if t.startswith("v2_") else "ecoaudit", t)
                        for t in role["tools"] if t != "knowledge_base_search"}
            check({(t.usage, t.name) for t in cfg.tools if t.source == "mcp"} == expected,
                  "runtime_mcp_" + name)
            native = [t for t in cfg.tools if t.class_name in
                      MANAGED_CLASSES | {"IndependentAidpSearchTool"}]
            check(len(native) == int("knowledge_base_search" in role["tools"]), "runtime_kb_count")
            if native:
                check(native[0].name == "knowledge_base_search" and all(
                    native[0].params.get(k) == v for k, v in p["kb"].items()), "runtime_kb_scope")
        async for msg in agent_run(run, thread_manager=runtime_thread_manager):
            observe(msg)
        for msg in run.observer.get_cached_message():
            observe(msg)
        status = "completed"
        return dict(question=p["question"], events=events, runtime_refs=sorted(configs),
                    seconds=round(time.monotonic() - start, 2))
    finally:
        if run:
            agent_run_manager.unregister_agent_run(cid, owner, status=status, agent_run_info=run)
        await runtime_thread_manager.shutdown(timeout=8)
