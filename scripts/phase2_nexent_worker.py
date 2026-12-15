"""Executed only inside the local pinned Nexent image. No access to the host file tree."""

import asyncio
import hashlib
import json
import re
import time
import uuid

if __package__:
    from . import nexent_team_worker as team, nexent_natural_worker as natural
    from .nexent_pair_worker import baseline, backup, check, ref
else:
    import nexent_team_worker as team
    import nexent_natural_worker as natural
    from nexent_pair_worker import baseline, backup, check, ref


def hash_json(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def snapshot(p, owner, tenant):
    """Fingerprint the previous team (draft + release) and native export of the single."""
    from database.agent_db import query_sub_agent_relations, search_agent_info_by_agent_id
    from database.tool_db import query_tool_instances_by_agent_id
    from database.skill_db import query_skill_instances_by_agent_id
    from database.client import get_db_session
    from database.db_models import AgentInfo

    with get_db_session() as db:
        previous = [
            (r.agent_id, r.current_version_no)
            for r in db.query(AgentInfo)
            .filter_by(tenant_id=tenant, created_by=owner, version_no=0, delete_flag="N")
            .filter(AgentInfo.name.in_(p["protected"]))
        ]
    check(len(previous) == len(p["protected"]), "missing_previous_agents")
    protected = {}
    for aid, ver in previous:
        for v in {0, ver}:
            row = search_agent_info_by_agent_id(aid, tenant, version_no=v)
            detail = {
                name: row.get(name)
                for name in (
                    "name",
                    "display_name",
                    "description",
                    "prompt",
                    "model_ids",
                    "model_params_override",
                    "enabled",
                    "ingroup_permission",
                    "current_version_no",
                    "version_no",
                )
            }
            args = (aid, tenant)
            tools = query_tool_instances_by_agent_id(*args, version_no=v)
            skills = query_skill_instances_by_agent_id(*args, version_no=v)
            links = query_sub_agent_relations(*args, version_no=v)
            detail.update(
                tools=sorted((t["tool_id"], t["enabled"], t["params"]) for t in tools),
                skills=sorted((s["skill_id"], s["enabled"]) for s in skills),
                pins=sorted((x["selected_agent_id"], x["selected_agent_version_no"]) for x in links),
            )
            protected[f"{aid}:{v}"] = hash_json(detail)
    return dict(single=backup(p, owner, tenant), team=hash_json(protected), versions=len(protected))


def verify_envelope(data, p):
    if isinstance(data, dict) and set(data) == {"result"}:
        data = data["result"]
    check(
        isinstance(data, dict)
        and type(data.get("revision")) is int
        and data["revision"] == p["revision"]
        and isinstance(data.get("sha256"), list)
        and sorted(data["sha256"]) == p["sha256"],
        "scope_changed",
    )


def bound_arguments(arguments, envelope):
    """Recover an exactly labelled project key from a copied handoff; never fuzzy-match a name."""
    value = (arguments or {}).get("project")
    if not isinstance(value, str) or len(value) > 500:
        return arguments
    parts = re.fullmatch(r"([^；;\n]+)[；;]项目key[：:](P[0-9a-f]{12})[；;].*", value)
    if not parts or len(re.findall(r"P[0-9a-f]{12}", value)) != 1:
        return arguments
    title, key = parts.groups()
    records = envelope.get("result", envelope).get("projects", [])
    if sum(r.get("key") == key and r.get("project") == title for r in records) != 1:
        return arguments
    return dict(arguments, project=key)


def priority_postcheck(calls):
    """One explicit MCP postcheck if the agent returned a queue without submitting any item."""
    if any(t["name"] == "review_verify" for t in calls):
        return
    for call in calls:
        if call["name"] != "review_priorities" or not call["success"]:
            continue
        data = call.get("data") or {}
        for r in data.get("result", data).get("items", []):
            if r.get("verification") and r.get("key") and r.get("id"):
                return dict(project=r["key"], finding=r["id"])


async def preflight(p):
    """Inspect only the task envelope. Abort a mismatched release before model initialization."""
    from mcp import ClientSession
    from mcp.client.sse import sse_client

    target = p.get("ephemeral_url", p["url"])
    if "ephemeral_url" in p:
        check(
            p["mode"] == "run"
            and re.fullmatch(r"http://host\.docker\.internal:891[457]/[0-9a-f]{32}/sse", target),
            "invalid_ephemeral_server",
        )
    async with sse_client(target, timeout=15, sse_read_timeout=45) as pair:
        async with ClientSession(*pair) as s:
            await s.initialize()
            names = sorted(t.name for t in (await s.list_tools()).tools)
            check(names == p["mcp_tools"], "service_tools_mismatch")
            reply = await s.call_tool("review_projects", {})
            check(not reply.isError, "scope_unavailable")
            data = getattr(reply, "structuredContent", None)
            if data is None:
                data = json.loads(reply.content[0].text)
    verify_envelope(data, p)


def catalog(p, owner, tenant, apply):
    """Register only the scoped endpoint. Never ask the platform to rescan other services."""
    from database.client import get_db_session, filter_property
    from database.db_models import KnowledgeRecord, McpRecord, ToolInfo
    from management.services.mcp.registration import add_mcp_service
    from management.services.tool.discovery import get_tool_from_remote_mcp_server

    service = p["service"]
    names = set(p["mcp_tools"])
    with get_db_session() as db:
        kb = (
            db.query(KnowledgeRecord)
            .filter_by(
                tenant_id=tenant,
                created_by=owner,
                knowledge_id=p["knowledge_id"],
                ingroup_permission="PRIVATE",
                delete_flag="N",
            )
            .one()
        )
        check(kb.index_name and kb.knowledge_name.startswith("EcoAudit v2"), "wrong_knowledge")
        knowledge = dict(index_names=[kb.index_name], top_k=3, search_mode="accurate", rerank=False)
        row = db.query(McpRecord).filter_by(mcp_name=service, tenant_id=tenant, delete_flag="N").one_or_none()
        new = row is None
        if row:
            check(
                row.user_id == owner
                and row.enabled
                and row.ingroup_permission == "PRIVATE"
                and row.mcp_server == p["url"],
                "unexpected_mcp",
            )
        conflicts = (
            db.query(ToolInfo)
            .filter_by(source="mcp", author=tenant, delete_flag="N")
            .filter(ToolInfo.usage != service, ToolInfo.name.in_(names))
            .count()
        )
        check(not conflicts, "tool_name_conflict")
    if new:
        check(apply, "missing_mcp")
        asyncio.run(
            add_mcp_service(
                tenant_id=tenant,
                user_id=owner,
                name=service,
                description="园区档案 · 已授权的只读任务",
                source="local",
                server_url=p["url"],
                tags=None,
                authorization_token=None,
                container_config=None,
                registry_json=None,
                enabled=True,
                group_ids="",
                ingroup_permission="PRIVATE",
            )
        )
    query = dict(author=tenant, usage=service, source="mcp", delete_flag="N", is_available=True)
    if apply:
        remote = asyncio.run(get_tool_from_remote_mcp_server(service, p["url"], tenant))
        check(len(remote) == len(names) and {r.name for r in remote} == names, "discovery_mismatch")
        with get_db_session() as db:
            current = {t.name: t for t in db.query(ToolInfo).filter_by(**query)}
            for t in remote:
                check(t.usage == service and t.source == "mcp", "wrong_tool_origin")
                if t.name in current:
                    hit = current[t.name]
                    check(
                        hit.inputs == t.inputs and hit.description == t.description,
                        "unexpected_catalog_drift",
                    )
                else:
                    fields = filter_property(t.__dict__, ToolInfo)
                    fields.update(created_by=owner, updated_by=owner, author=tenant, is_available=True)
                    db.add(ToolInfo(**fields))
    with get_db_session() as db:
        rows = db.query(ToolInfo).filter_by(**query).all()
        tools = {t.name: t.tool_id for t in rows}
        check(set(tools) == names and len(rows) == len(names), "service_tool_mismatch")
        knowledge_tool = (
            db.query(ToolInfo)
            .filter_by(
                name="knowledge_base_search",
                source="local",
                class_name="KnowledgeBaseSearchTool",
                delete_flag="N",
                is_available=True,
            )
            .one()
        )
        tools[knowledge_tool.name] = knowledge_tool.tool_id
    return tools, knowledge


async def run_one(p, owner, tenant, state):
    """Record native tools and public output only. No scratchpad or raw provider streams."""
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
    started = time.monotonic()
    events, ledger, calls = [], [], []
    roles = state["roles"]
    main = roles[p["chief"]]

    def observe(message):
        evt = json.loads(message)
        kind = evt["type"]
        content = evt.get("content") or ""
        invocation = evt.get("invocation_id")
        item = dict(type=kind, invocation=invocation, ms=round((time.monotonic() - started) * 1000))
        if kind == "final_answer" and not invocation:
            if events and events[-1]["type"] == kind:
                events[-1]["text"] += content
                return
            item["text"] = content
        elif kind in ("subagent_start", "subagent_end"):
            details = json.loads(content)
            item.update(ref=details["runtime_ref"], invocation=details["invocation_id"])
        elif kind == "tool":
            item.update(name=evt.get("tool_name"), args=evt.get("tool_arguments"))
        elif kind == "search_content":
            # Hash the actual passages delivered by the native runtime. Exclude storage paths.
            hits = json.loads(content)
            item["matches"] = [
                dict(filename=h["filename"], sha256=hashlib.sha256(
                    "".join(h["text"].split()).encode("utf8")).hexdigest())
                for h in hits if h.get("filename") and h.get("text", "").strip()
            ]
            item["hits"] = [h["filename"] for h in item["matches"]]
        elif kind not in ("error", "warning"):
            return
        events.append(item)

    try:
        request = AgentRequest(
            query=p["question"],
            conversation_id=cid,
            history=[],
            agent_id=main["id"],
            version_no=main["version"],
            is_debug=True,
            enable_automation_tool=False,
        )
        run, _ = await prepare_agent_run(
            agent_request=request, user_id=owner, tenant_id=tenant, allow_memory_search=False
        )
        if "ephemeral_url" in p:
            # The memory-only endpoint is substituted after native release resolution.
            # Do not export, persist, or forward credentials from the permanent service.
            replaced = 0
            for index, host in enumerate(run.mcp_host):
                if (host.get("url") if isinstance(host, dict) else host) == p["url"]:
                    run.mcp_host[index] = dict(url=p["ephemeral_url"], transport="sse")
                    replaced += 1
            check(replaced == 1, "unbound_temporary_service")
        root = run.agent_config
        configs = {c.runtime_ref: c for c in [root, *root.worker_agents]}
        check(
            len(configs) == 5
            and len(root.worker_agents) == 4
            and not any(c.worker_agents for c in root.worker_agents),
            "wrong_topology",
        )
        for name, info in roles.items():
            cfg = configs[ref(info)]
            check(not cfg.external_a2a_agents and cfg.model_name, "unexpected_worker")
            allowed = {(p["service"], t) for t in info["tools"] if t != "knowledge_base_search"}
            actual = {(t.usage, t.name) for t in cfg.tools if t.source == "mcp"}
            check(actual == allowed, "wrong_runtime_tools_" + name)
            kb = [t for t in cfg.tools if t.class_name in MANAGED_CLASSES | {"IndependentAidpSearchTool"}]
            check(
                len(kb) == int("knowledge_base_search" in info["tools"])
                and all(
                    t.name == "knowledge_base_search"
                    and all(t.params.get(k) == v for k, v in state["kb"].items())
                    for t in kb
                ),
                "wrong_runtime_kb",
            )
        from mcp import ClientSession

        raw = ClientSession.call_tool
        grants = []
        natural.instrument(p["budget"], started, ledger, calls)
        # One short-lived worker process per question. Guard the native SDK transport
        # against an operator changing the grant while a model turn is outstanding.
        invoke = ClientSession.call_tool

        async def scoped(client, name, arguments=None, *args, **kwargs):
            check(name in p["mcp_tools"], "foreign_mcp")
            if name != "review_projects":
                envelope = await raw(client, "review_projects", {})
                check(not envelope.isError, "scope_unavailable")
                envelope_data = getattr(envelope, "structuredContent", None)
                if envelope_data is None:
                    envelope_data = json.loads(envelope.content[0].text)
                verify_envelope(envelope_data, p)
                grants.append(name)
                normalized = bound_arguments(arguments, envelope_data)
                if normalized is not arguments:
                    events.append(
                        dict(type="project_argument_normalized", tool=name, project=normalized["project"])
                    )
                    arguments = normalized
            result = await invoke(client, name, arguments, *args, **kwargs)
            if not result.isError and name == "review_projects":
                data = getattr(result, "structuredContent", None)
                if data is None:
                    data = json.loads(result.content[0].text)
                verify_envelope(data, p)
            return result

        ClientSession.call_tool = scoped

        async def consume():
            async for msg in agent_run(run, thread_manager=runtime_thread_manager):
                observe(msg)
            for msg in run.observer.get_cached_message():
                observe(msg)
            postcheck = priority_postcheck(calls)
            if postcheck:
                from mcp.client.sse import sse_client

                async with sse_client(
                    p.get("ephemeral_url", p["url"]), timeout=15, sse_read_timeout=45
                ) as pair:
                    async with ClientSession(*pair) as session:
                        await session.initialize()
                        await session.call_tool("review_verify", postcheck)
                        calls[-1]["origin"] = "priority_postcheck"

        try:
            await asyncio.wait_for(consume(), timeout=p["budget"]["seconds"])
            status = "completed"
        except asyncio.TimeoutError:
            status = "timeout"
        except Exception as exc:
            status = type(exc).__name__
        return dict(
            status=status,
            events=events,
            tools=calls,
            seconds=round(time.monotonic() - started, 2),
            usage=ledger,
            runtime_refs=sorted(configs),
            standard_ref=ref(roles["eco_review_standard"]),
            scope_checks=grants,
            revision=p["revision"],
        )
    finally:
        if run:
            agent_run_manager.unregister_agent_run(
                cid, owner, status="completed" if status == "completed" else "failed", agent_run_info=run
            )
        await runtime_thread_manager.shutdown(timeout=8)


def revise(p, owner, tenant, roles, tools, kb, skills, apply, target=2, prior_kb=None):
    """Publish bounded routing on this private team only, retaining its original release."""
    from database.agent_db import (
        search_agent_info_by_agent_id,
        update_agent_draft_fields,
        update_related_agents,
        query_sub_agent_relations,
    )
    from database.tool_db import query_tool_instances_by_agent_id
    from database.skill_db import query_skill_instances_by_agent_id
    from management.services.agent.versions import publish_version_impl

    for name, role in roles.items():
        aid = role["id"]
        spec = p["team"][name]
        revision = {
            2: "revised", 3: "park", 4: "bounded", 5: "review", 6: "scoped",
            7: "adaptive", 8: "evidence_first", 9: "risk_first", 10: "decisions", 11: "verified",
        }
        prompt = p[revision[target]][name]
        pins = [(r["id"], target) for r in roles.values() if r is not role] if name == p["chief"] else []
        params = {tools[t]: kb if t == "knowledge_base_search" else {} for t in spec["tools"]}
        sids = [skills[key] for key in spec["skills"]]

        def read(v):
            data = search_agent_info_by_agent_id(aid, tenant, version_no=v)
            check(
                data["name"] == name
                and data["created_by"] == owner
                and data["ingroup_permission"] == "PRIVATE"
                and data["agent_origin"] == "USER"
                and data["version_no"] == v,
                "unexpected_private_role",
            )
            return data

        def verify(v):
            data = read(v)
            check(data["prompt"] == prompt, "unexpected_prompt")
            if target >= 8 and name != p["chief"]:
                check(data["max_steps"] == 4, "unexpected_specialist_steps")
            team.verify_bindings(
                query_tool_instances_by_agent_id(aid, tenant, version_no=v),
                query_skill_instances_by_agent_id(aid, tenant, version_no=v),
                query_sub_agent_relations(aid, tenant, version_no=v),
                params,
                sids,
                pins,
            )

        draft = read(0)
        current = draft["current_version_no"]
        if current == target - 1:
            prior_prompt = spec["prompt"] if target == 2 else p[revision[target - 1]][name]
            check(apply and draft["prompt"] == prior_prompt, "changed_private_draft")
            if target >= 4:
                previous = dict(params)
                if prior_kb and "knowledge_base_search" in spec["tools"]:
                    previous[tools["knowledge_base_search"]] = prior_kb
                team.verify_bindings(
                    query_tool_instances_by_agent_id(aid, tenant, version_no=0),
                    query_skill_instances_by_agent_id(aid, tenant, version_no=0),
                    query_sub_agent_relations(aid, tenant, version_no=0),
                    previous,
                    sids,
                    [(k, target - 1) for k, _ in pins],
                )
                if previous != params:
                    from consts.model import ToolInstanceInfoRequest
                    from database.tool_db import create_or_update_tool_by_tool_info

                    check(target == 10 and name == "eco_review_standard", "unexpected_kb_migration")
                    create_or_update_tool_by_tool_info(
                        ToolInstanceInfoRequest(tool_id=tools["knowledge_base_search"],
                                                agent_id=aid, params=kb, enabled=True),
                        tenant, owner, version_no=0,
                    )
            if target == 3:
                from consts.model import ToolInstanceInfoRequest
                from database.tool_db import create_or_update_tool_by_tool_info

                original = p["original"][name]
                existing = query_tool_instances_by_agent_id(aid, tenant, version_no=0)
                prior = {tools[t]: kb if t == "knowledge_base_search" else {} for t in original["tools"]}
                check(
                    set(prior) <= set(params) and original["skills"] == spec["skills"],
                    "non_additive_migration",
                )
                team.verify_bindings(
                    existing,
                    query_skill_instances_by_agent_id(aid, tenant, version_no=0),
                    query_sub_agent_relations(aid, tenant, version_no=0),
                    prior,
                    sids,
                    [(k, 2) for k, _ in pins],
                )
                for tid in params.keys() - prior.keys():
                    create_or_update_tool_by_tool_info(
                        ToolInstanceInfoRequest(tool_id=tid, agent_id=aid, params={}, enabled=True),
                        tenant,
                        owner,
                    )
            fields = dict(prompt=prompt)
            # One narrow delegation should leave room for the chief to verify the evidence.
            if target == 8 and name != p["chief"]:
                fields["max_steps"] = 4
            check(update_agent_draft_fields(aid, tenant, fields) == 1, "revision_not_saved")
            if pins:
                update_related_agents(aid, tenant, owner, [dict(agent_id=k, version_no=v) for k, v in pins])
            verify(0)
            publish_version_impl(
                aid,
                tenant,
                owner,
                version_name={
                    2: "Scoped review routing",
                    3: "园区历史复核与跟进",
                    4: "园区按事项分工",
                    5: "区分材料核查与通报预查",
                    6: "区分废气排放计算与耗材核算",
                    7: "整包核查、专项复查与逐条终审",
                    8: "先核清单证据，再按疑点复查",
                    9: "先看排放风险和历年材料，再终审重点",
                    10: "园区联合审核、原生检索、整改对比与正式回扫",
                    11: "分开核对表格经验和通报版本，优先核实原件",
                }[target],
                release_note=(
                    "Bound tool retries and print intermediate observations"
                    if target == 2
                    else "审核先检索原生条款。工程方案分清前提，通报仅回扫已审批规则。"
                    if target >= 10
                    else "按项目材料查标准与跨期差异，汇总风险后逐条终审"
                    if target == 9
                    else "每次只委托一件事，主控按清单逐项核验，按需继续专项复核"
                    if target == 8
                    else "按材料范围安排专项复核，逐条核对前三项证据"
                    if target == 7
                    else "项目历史、材料清点、园区排序与授权回查"
                ),
            )
        current = read(0)["current_version_no"]
        check(target <= current <= 11, "unrecognized_release")
        verify(target)
        if current == target:
            verify(0)
        role.update(version=target, pins=pins, checked_versions=list(range(target + 1)), tools=spec["tools"])


def execute(p):
    owner, tenant, settings, _, _ = baseline(p)
    if p["mode"] == "snapshot":
        return snapshot(p, owner, tenant)
    asyncio.run(preflight(p))
    apply = p["mode"] == "install"
    if apply:
        check(snapshot(p, owner, tenant) == p["before"], "previous_team_drift")
    # A prompt/KB-only upgrade must not update the shared MCP catalogue or V1-9 bindings.
    tools, kb = catalog(p, owner, tenant, apply and "decisions" not in p)
    if "decisions" in p:
        other_tools, park_kb = catalog(dict(p, knowledge_id=p["park_knowledge_id"]), owner, tenant, False)
        check(tools == other_tools and kb != park_kb, "park_kb_not_separate")
    skills = team.bind_skills(p, owner, tenant, apply)
    original = dict(p, team=p["original"])
    roles = team.deploy(original, owner, tenant, settings, tools, kb, skills, apply)
    revise(original, owner, tenant, roles, tools, kb, skills, apply)
    revise(p, owner, tenant, roles, tools, kb, skills, apply, target=3)
    if "bounded" in p:
        revise(p, owner, tenant, roles, tools, kb, skills, apply, target=4)
    if "review" in p:
        revise(p, owner, tenant, roles, tools, kb, skills, apply, target=5)
    if "scoped" in p:
        revise(p, owner, tenant, roles, tools, kb, skills, apply, target=6)
    if "adaptive" in p:
        revise(p, owner, tenant, roles, tools, kb, skills, apply, target=7)
    if "evidence_first" in p:
        revise(p, owner, tenant, roles, tools, kb, skills, apply, target=8)
    if "risk_first" in p:
        revise(p, owner, tenant, roles, tools, kb, skills, apply, target=9)
    if "decisions" in p:
        revise(p, owner, tenant, roles, tools, park_kb, skills, apply, target=10, prior_kb=kb)
        kb = park_kb
    if "verified" in p:
        revise(p, owner, tenant, roles, tools, kb, skills, apply, target=11)
    state = dict(roles=roles, kb=kb)
    if p["mode"] == "run":
        check(hash_json(state) == hash_json(p["binding"]), "binding_drift")
        return asyncio.run(run_one(p, owner, tenant, state))
    if p["mode"] in {"install", "export"}:
        state["export"] = team.export(roles, p["chief"], owner, tenant)
    return state
