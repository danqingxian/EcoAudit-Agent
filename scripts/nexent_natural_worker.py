"""Nexent 2.8.5 process-local release checks and matched-budget instrumentation."""
import asyncio
import json
import time
import uuid

if __package__:
    from . import nexent_team_worker as old
else:
    import nexent_team_worker as old

check = old.check


def publish(p, owner, tenant, settings, tools, kb, skills, apply, previous=None):
    from consts.model import SkillInstanceInfoRequest, ToolInstanceInfoRequest
    from database.agent_db import (create_agent, query_sub_agent_relations, search_agent_info_by_agent_id,
                                   update_agent_draft_fields, update_related_agents)
    from database.client import get_db_session
    from database.db_models import AgentInfo
    from database.skill_db import delete_skills_by_agent_id, query_skill_instances_by_agent_id
    from database.tool_db import create_or_update_tool_by_tool_info, query_tool_instances_by_agent_id
    from management.services.agent.versions import publish_version_impl
    from management.services.skill.service import SkillService

    roles = {}
    for name, spec in [*p["policy"].items(), (p["flat"]["name"], p["flat"])]:
        flat, chief = name == p["flat"]["name"], name == p["chief"]
        wanted = (1 if flat else 2) + int(previous is not None)
        children = [(child["id"], wanted) for child in roles.values()] if chief else []
        check(len(children) == (4 if chief else 0), "children_order")
        params = {tools[t]: kb if t == "knowledge_base_search" else {} for t in spec["tools"]}
        sids = [skills[key] for key in spec["skills"]]
        info = {k: spec[k] for k in ("name", "display_name", "description", "prompt")}
        info.update(settings, ingroup_permission="PRIVATE", is_a2a=False, enabled=True,
                    is_main_agent=chief or flat, max_steps=24, enable_protocol_repair_retry=True,
                    allow_chat_metadata=False, provide_run_summary=False)
        with get_db_session() as db:
            row = db.query(AgentInfo).filter_by(tenant_id=tenant, version_no=0,
                                                 delete_flag="N").filter(
                (AgentInfo.name == name) | (AgentInfo.display_name == spec["display_name"])
            ).one_or_none()
            if row:
                check(row.created_by == owner and row.name == name and row.agent_id != p["baseline_id"]
                      and row.ingroup_permission == "PRIVATE" and row.agent_origin == "USER"
                      and not row.is_a2a, "collision")
                check(flat or row.agent_id == p["v1"][name]["id"], "unrelated_agent")
            aid, version = (row.agent_id, row.current_version_no) if row else (None, None)

        def read(v):
            return search_agent_info_by_agent_id(aid, tenant, version_no=v)

        def verify(v):
            row = read(v)
            check(row["created_by"] == owner and row["version_no"] == v, "agent_snapshot")
            for key, value in info.items():
                check(row.get(key) == value, "drift_" + name + "_" + key)
            old.verify_bindings(query_tool_instances_by_agent_id(aid, tenant, version_no=v),
                                query_skill_instances_by_agent_id(aid, tenant, version_no=v),
                                query_sub_agent_relations(aid, tenant, version_no=v),
                                params, sids, children)

        if aid is None:
            check(apply and flat, "missing_flat")
            aid = create_agent(info, tenant, owner)["agent_id"]
        if previous is None and version and (version > wanted or p.get("historical")):
            # After a follow-up release V2/flat V1 are historical, never pretend the draft is V2.
            verify(wanted)
            roles[name] = dict(id=aid, version=wanted, pins=children, checked_versions=[wanted],
                               tools=spec["tools"], skills=spec["skills"])
            continue
        if previous is not None and version != wanted:
            check(apply and version == wanted - 1 and previous[name]["id"] == aid, "missing_parent")
            original = p["parent_flat"] if flat else p["parent_policy"][name]
            check(read(0)["prompt"] in {original["prompt"], spec["prompt"]}, "unrelated_draft")
            check(update_agent_draft_fields(aid, tenant, dict(prompt=spec["prompt"])) == 1,
                  "revision_not_saved")
            if chief:
                update_related_agents(aid, tenant, owner, [dict(agent_id=k, version_no=v) for k, v in children])
            verify(0)
            version = publish_version_impl(aid, tenant, owner, version_name="EcoAudit concise routing",
                                           release_note="Avoid repeated discovery and bound handoffs")["version_no"]
        elif version != wanted:
            check(apply and ((flat and version is None) or (not flat and version == 1)),
                  "missing_release")
            draft = read(0)
            if flat:
                check(draft["prompt"] == info["prompt"], "foreign_flat_draft")
            else:
                check(draft["prompt"] in (p["team"][name]["prompt"], info["prompt"]), "changed_draft")
                check(update_agent_draft_fields(aid, tenant, dict(prompt=spec["prompt"], max_steps=24)) == 1,
                      "draft_not_saved")
            for tid, args in params.items():
                create_or_update_tool_by_tool_info(ToolInstanceInfoRequest(
                    tool_id=tid, agent_id=aid, params=args, enabled=True), tenant, owner)
            delete_skills_by_agent_id(aid, tenant, owner, version_no=0)
            for sid in sids:
                SkillService(tenant_id=tenant).create_or_update_skill_instance(
                    SkillInstanceInfoRequest(skill_id=sid, agent_id=aid), tenant, owner)
            if chief:
                update_related_agents(aid, tenant, owner,
                                      [dict(agent_id=k, version_no=v) for k, v in children])
            verify(0)
            version = publish_version_impl(aid, tenant, owner, version_name="EcoAudit natural",
                                           release_note="Natural routing and equal-tool benchmark")["version_no"]
        check(version == wanted and read(0)["current_version_no"] == wanted, "wrong_release")
        for v in (0, wanted):
            verify(v)
        roles[name] = dict(id=aid, version=wanted, pins=children, checked_versions=[0, wanted],
                           tools=spec["tools"], skills=spec["skills"])
    return roles


def execute(p):
    owner, tenant, settings, tools, _ = old.baseline(p)
    if p["mode"] == "run":
        return asyncio.run(run_one(p, owner, tenant))
    check(old.backup(p, owner, tenant) == p["checksum"], "baseline_changed")
    apply = p["mode"] == "install"
    kb = old.catalog(p, owner, tenant, tools, False)
    # Preserve every V1 snapshot. Validate the old drafts before the first upgrade.
    legacy = old.bind_skills(p, owner, tenant, False)
    if not p.get("resume"):
        frozen = old.deploy(p, owner, tenant, settings, tools, kb, legacy, False)
        check(all(frozen[n]["id"] == r["id"] for n, r in p["v1"].items()), "wrong_history")
    locate = dict(p, service="ecoaudit_locator", url="http://host.docker.internal:8902/sse",
                  team={"locator": dict(tools=["v2_locate"])})
    check(old.catalog(locate, owner, tenant, tools, apply) == kb, "wrong_kb")
    skills = old.bind_skills(dict(p, new_skills=p["natural_skills"]), owner, tenant, apply)
    if p.get("revision"):
        parent = dict(p, policy=p["parent_policy"], flat=p["parent_flat"], historical=p.get("resume", False))
        previous = publish(parent, owner, tenant, settings, tools, kb, skills, False)
        roles = publish(p, owner, tenant, settings, tools, kb, skills, apply, previous)
    else:
        roles = publish(p, owner, tenant, settings, tools, kb, skills, apply)
    history = old.deploy(p, owner, tenant, settings, tools, kb, legacy, False)
    check(all(history[n]["version"] == 1 and history[n]["id"] == r["id"]
              for n, r in p["v1"].items()), "lost_v1")
    check(old.backup(p, owner, tenant) == p["checksum"], "baseline_drift")
    result = dict(roles=roles, history=history, kb=kb, baseline_digest=p["checksum"])
    if p["mode"] == "export":
        result["bundles"] = {name: old.export(roles, name, owner, tenant, count=count)
                             for name, count in [(p["chief"], 5), (p["flat"]["name"], 1)]}
    return result


def instrument(budget, start, ledger, calls):
    """One disposable runtime process per request. Record SDK usage, never chat buffers."""
    from mcp import ClientSession
    from openai.resources.chat.completions import Completions
    from threading import Lock
    import functools
    import hashlib

    lock = Lock()
    create = Completions.create
    send = ClientSession.call_tool

    @functools.wraps(create)
    def observed(model_client, *args, **kwargs):
        with lock:
            if len(ledger) >= budget["model_calls"] or time.monotonic() - start > budget["seconds"]:
                raise RuntimeError("study_budget")
            kwargs["temperature"] = budget["temperature"]
            limit = "max_completion_tokens" if "max_completion_tokens" in kwargs else "max_tokens"
            kwargs[limit] = budget["max_output"]
            profile = {k: kwargs.get(k) for k in ("model", "temperature", "top_p", limit)}
            row = dict(profile=profile, input=None, output=None)
            ledger.append(row)
        def record(chunk):
            usage = getattr(chunk, "usage", None)
            if usage is not None:
                row.update(input=usage.prompt_tokens, output=usage.completion_tokens,
                           cache=getattr(getattr(usage, "prompt_tokens_details", None),
                                         "cached_tokens", None))

        response = create(model_client, *args, **kwargs)
        if not kwargs.get("stream"):
            record(response)
        else:
            # Preserve SDK streaming and cancellation. Observe only provider usage frames.
            original = response._iterator

            def usage_frames():
                for chunk in original:
                    record(chunk)
                    yield chunk
            response._iterator = usage_frames()
        return response

    @functools.wraps(send)
    async def traced(client, name, arguments=None, *args, **kwargs):
        inputs = arguments or {}
        item = dict(name=name, args=inputs, ms=round(1000*(time.monotonic()-start)),
                    success=False, data=None)
        calls.append(item)
        # All questions concern previously registered records. No archive writes or approvals.
        if (name in {"v2_build", "propose_rules_from_notice"} or
                name == "v2_mine" and (inputs.get("enqueue") or inputs.get("max_chunks")) or
                name == "v2_archive" and inputs.get("documents") or
                name == "audit_report" and inputs.get("use_llm")):
            item["blocked"] = True
            raise ValueError("Read-only study")
        result = await send(client, name, arguments, *args, **kwargs)
        text = "\n".join(c.text for c in result.content if getattr(c, "type", None) == "text")
        item.update(success=not result.isError, sha256=hashlib.sha256(text.encode()).hexdigest())
        if item["success"]:
            data = getattr(result, "structuredContent", None)
            if data is None:
                try:
                    data = json.loads(text)
                except ValueError:
                    data = None
            if len(text) < 64000:
                item["data"] = data
        return result

    Completions.create = observed
    ClientSession.call_tool = traced


async def run_one(p, owner, tenant):
    from agents.agent_run_manager import agent_run_manager
    from consts.model import AgentRequest
    from infrastructure.concurrency import runtime_thread_manager
    from management.services.agent.service import prepare_agent_run
    from nexent.core.agents.run_agent import agent_run
    from nexent.core.concurrency import set_default_thread_manager

    runtime_thread_manager.start()
    set_default_thread_manager(runtime_thread_manager)
    roles, arm, budget = p["roles"], p["arm"], p["budget"]
    chief = p["chief"]
    if arm == "legacy":
        target = dict(id=p["baseline_id"], version=0, tools=p["tools"])
    else:
        target = roles[chief if arm == "team" else p["flat"]]
    cid = -int(uuid.uuid4().int % 2**48)
    run, status, refs = None, "failed", []
    events, tools, ledger = [], [], []
    start = time.monotonic()

    def observe(message):
        event = json.loads(message)
        kind = event["type"]
        if kind not in {"tool", "subagent_start", "subagent_end", "final_answer", "error",
                        "search_content", "warning", "execution_logs", "token_count"}:
            return
        invocation = event.get("invocation_id")
        item = dict(type=kind, ms=round(1000*(time.monotonic()-start)), invocation=invocation)
        content = event.get("content") or ""
        if kind == "final_answer":
            if invocation:
                return
            if events and events[-1]["type"] == kind:
                events[-1]["text"] += content
                return
            item["text"] = content
        elif kind in {"subagent_start", "subagent_end"}:
            item["ref"] = json.loads(content)["runtime_ref"]
        elif kind == "search_content":
            item["hits"] = [h.get("filename") for h in json.loads(content)]
        elif kind == "tool":
            item.update(name=event.get("tool_name"), args=event.get("tool_arguments"))
        elif kind == "token_count":
            counts = json.loads(content)
            item.update({k: counts.get(k) for k in ("step_number", "step_input_tokens", "step_output_tokens")})
        elif kind == "execution_logs":
            item["length"] = len(content)
        events.append(item)

    try:
        req = AgentRequest(query=p["question"], conversation_id=cid, history=[],
                           agent_id=target["id"], version_no=target["version"], is_debug=True,
                           enable_automation_tool=False)
        run, _ = await prepare_agent_run(agent_request=req, user_id=owner, tenant_id=tenant,
                                         allow_memory_search=False)
        # Only substitute the original SSE service with the same executable and a
        # private output directory. No change to the saved agent or its tool catalog.
        port = p["legacy_port"]
        check(type(port) is int and 1024 < port < 65536, "invalid_port")
        isolated = f"http://host.docker.internal:{port}/sse"
        for i, host in enumerate(run.mcp_host):
            if isinstance(host, dict) and host.get("url") == p["mcp"]:
                run.mcp_host[i] = dict(url=isolated, transport="sse")
            elif host == p["mcp"]:
                run.mcp_host[i] = isolated
        root = run.agent_config
        configs = [root, *root.worker_agents]
        refs = [c.runtime_ref for c in configs]
        check(len(configs) == (5 if arm == "team" else 1), "topology")
        expected = [target] + ([r for n, r in roles.items() if n not in (p["flat"], chief)]
                               if arm == "team" else [])
        for c in configs:
            spec = next((r for r in expected if r["id"] == int(c.agent_id)), None)
            check(spec and (c.version_no or 0) == spec["version"], "snapshot_drift")
            check({t.name for t in c.tools if t.source == "mcp"} ==
                  set(spec["tools"]) - {"knowledge_base_search"}, "catalog_drift")
            knowledge = [t for t in c.tools if t.name == "knowledge_base_search"]
            check(len(knowledge) == int("knowledge_base_search" in spec["tools"])
                  and all(t.params["index_names"] == p["kb"]["index_names"] for t in knowledge),
                  "kb_scope")
            c.max_steps = budget["steps"]
        check(all(c.model_name for c in configs), "missing_model")
        instrument(budget, start, ledger, tools)

        async def consume():
            async for msg in agent_run(run, thread_manager=runtime_thread_manager):
                observe(msg)
            for msg in run.observer.get_cached_message():
                observe(msg)
        try:
            await asyncio.wait_for(consume(), timeout=max(1, budget["seconds"] - (time.monotonic()-start)))
            status = "completed"
        except asyncio.TimeoutError:
            status = "timeout"
        except Exception as exc:
            status = type(exc).__name__
        return dict(seconds=round(time.monotonic()-start, 2), refs=refs, status=status,
                    ledger=ledger, tools=tools, events=events)
    finally:
        if run:
            agent_run_manager.unregister_agent_run(cid, owner,
                status="completed" if status == "completed" else "failed", agent_run_info=run)
        await runtime_thread_manager.shutdown(timeout=8)
