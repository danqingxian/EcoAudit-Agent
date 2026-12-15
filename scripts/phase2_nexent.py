"""Register and verify the private Nexent 2.8.5 team for an approved intake task.

Deployment:
    python scripts/phase2_nexent.py --apply --authorize docs/phase2-samples.json --revision 4
Scope change, after restarting the read-only server for the authorized task:
    python scripts/phase2_nexent.py --rebind --authorize <manifest> --revision <version>
Keep the current document grant and publish the adaptive review routing:
    python scripts/phase2_nexent.py --upgrade
Publish V8 without changing the current grant, model, or tool budget:
    python scripts/phase2_nexent.py --upgrade-v8
Publish the next release in sequence, then verify the private team:
    python scripts/phase2_nexent.py --upgrade-v9
    python scripts/phase2_nexent.py --upgrade-v10 --park-knowledge-id <private-library-id>
    python scripts/phase2_nexent.py --upgrade-v11 --park-knowledge-id <private-library-id>
    python scripts/phase2_nexent.py --inspect
Select a previous immutable release for replay:
    python scripts/phase2_nexent.py --use-v9
    python scripts/phase2_nexent.py --use-v8
Pin the interactive channel to the previous release without deleting history:
    python scripts/phase2_nexent.py --use-v7  # or --use-v6
Neither a chat question nor an uploaded report can change the operator authorization.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

if __package__:
    from . import phase2_nexent_spec as spec, verify_nexent_pair as pair
    from .build_skills import archive
else:
    import phase2_nexent_spec as spec
    import verify_nexent_pair as pair
    from build_skills import archive

HERE = Path(__file__).resolve().parent
WORK = HERE.parent / "out" / "phase2" / "nexent-review"
ACTIVE = WORK / "active.json"
PROTECTED = [
    "ecoaudit_chief",
    "multimodal_indexer",
    "standard_ontologist",
    "ledger_diagnoser",
    "evolution_governor",
]
QUESTIONS = {
    "park": "这一批企业里我该先跟进哪些问题，找谁核对什么记录？",
    "bulletin": "武汉这份通报说“项目采用单一活性炭吸附方式处理挥发性有机物，未明确其碘值、装填量、更换周期等参数，废活性炭产生量有误”。园里有类似情况吗？",
    "notice": "园里哪些旧档提到废活性炭，能直接说他们有问题吗？",
    "approved": "请用已经审批生效的规则回头检查一下这批企业的档案。",
    "basis": "百花验收报告里废气这笔账算得对吗？要让厂里核什么？",
    "history": "百花这次交的设备清单和往年报的一样吗？",
    "learning": "百花的材料里有什么新叫法可以留给下次审核？",
    "package": "百花这包材料你帮我看一下，验收的东西交齐没有？",
    "equipment": "百花提交的先行验收材料和原环评对得上吗，哪些地方需要退回核实？",
    "conflict": "苍溪这份材料有没有自相矛盾的地方，凭这些数据能断定废气超标吗？",
    "risk": "百花环评里排气筒预测的排放浓度，能证明现在现场已经达标吗？对照哪些国家标准，还缺什么资料？",
    "balance": "泉州晖泓环评里废活性炭的账算得对吗？还要查什么排放依据？",
    "repair": "中山创新环保现在的换炭安排能证明治理够用吗，应该怎样整改？",
    "update": "百花这次补交文件以后，哪些判断有变化？现在还缺什么？",
}


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf8")


def sha(value):
    return hashlib.sha256(encode(value)).hexdigest()


def write(path, data):
    with path.open("x", encoding="utf8", newline="\n") as out:
        out.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def approved(hashes, revision):
    if (
        not isinstance(hashes, list)
        or not hashes
        or not all(isinstance(h, str) and re.fullmatch("[a-f0-9]{64}", h) for h in hashes)
        or len(set(hashes)) != len(hashes)
        or type(revision) is not int
        or revision < 1
    ):
        raise ValueError("Invalid scope")
    return dict(sha256=sorted(hashes), revision=revision)


def read_scope(path, revision):
    rows = json.loads(path.read_text("utf8"))
    values = [r["sha256"] for r in rows] if isinstance(rows, list) else rows["sha256"]
    if isinstance(rows, dict) and rows.get("revision", revision) != revision:
        raise ValueError("Conflicting revision")
    return approved(values, revision)


def config(knowledge_id, scope, *, routing=6, park_knowledge_id=None):
    spec.check_spec()
    if routing not in (6, 7, 8, 9, 10, 11):
        raise ValueError("Unsupported review release")
    cfg = dict(
        pair.manifest(3),
        **scope,
        knowledge_id=knowledge_id,
        protected=PROTECTED,
        mcp_tools=sorted(spec.MCP_TOOLS),
        service=spec.SERVICE,
        url=spec.URL,
        new_skills=spec.skill_manifest(),
        chief=spec.CHIEF,
        team=spec.TEAM,
        original=spec.V2_TEAM,
        revised=spec.V2_PROMPTS,
        park=spec.park_prompts(),
        bounded=spec.bounded_prompts(),
        review=spec.review_prompts(),
        scoped=spec.scoped_prompts(),
        budget=spec.BUDGET,
    )
    if routing >= 7:
        cfg["adaptive"] = spec.adaptive_prompts()
    if routing >= 8:
        cfg["evidence_first"] = spec.evidence_first_prompts()
    if routing >= 9:
        cfg["risk_first"] = spec.risk_first_prompts()
    if routing >= 10:
        if type(park_knowledge_id) is not int or park_knowledge_id <= 0 or park_knowledge_id == knowledge_id:
            raise ValueError("V10 requires a separate private park knowledge base")
        cfg.update(park_knowledge_id=park_knowledge_id, decisions=spec.decision_prompts())
    if routing >= 11:
        cfg["verified"] = spec.verified_prompts()
    return cfg


def load_config():
    active = json.loads(ACTIVE.read_text("utf8"))
    cfg = config(
        active["knowledge_id"],
        approved(active["sha256"], active["revision"]),
        park_knowledge_id=active.get("park_knowledge_id"),
        routing=active["binding"].get("roles", {}).get(spec.CHIEF, {}).get("version", 6),
    )
    if (
        active["team_digest"] != sha(cfg)
        or active["service"] != spec.SERVICE
        or active["binding_digest"] != sha(active["binding"])
    ):
        raise ValueError("Deployment configuration drift")
    return cfg, active["binding"]


def worker(mode, cfg, **extra):
    target = "nexent-runtime" if mode == "run" else "nexent-config"
    tag = subprocess.run(
        ["docker", "inspect", "--format", "{{.Config.Image}}", target],
        capture_output=True,
        check=True,
        timeout=15,
    ).stdout.strip()
    if not tag.endswith(b"nexent:v2.8.5"):
        raise RuntimeError("Nexent 2.8.5 is required")
    payload = dict(cfg, mode=mode, **extra)
    src = "import sys,types,json,traceback\n"
    for module in (
        "nexent_pair_worker",
        "nexent_team_worker",
        "nexent_natural_worker",
        "phase2_nexent_worker",
    ):
        body = (HERE / (module + ".py")).read_text("utf8")
        src += (
            f"mod=sys.modules[{module!r}]=types.ModuleType({module!r})\n"
            f"exec(compile({body!r},{module!r},'exec'),mod.__dict__)\n"
        )
    src += (
        "payload=json.loads("
        + repr(encode(payload).decode("utf8"))
        + ")\n"
        + """
try:
    result=mod.execute(payload)
    print('REPORT '+json.dumps(result),flush=True)
except Exception as e:
    frames=traceback.extract_tb(e.__traceback__)
    kind=str(e) if isinstance(e,sys.modules['nexent_pair_worker'].CheckError) else type(e).__name__
    print('CHECK_FAILED',kind,[(f.filename.split('/')[-1],f.lineno) for f in frames[-6:]],flush=True)
    raise SystemExit(1)
"""
    )
    result = subprocess.run(
        ["docker", "exec", "-i", "-w", "/opt/backend", target, "python", "-u", "-"],
        input=src.encode("utf8"),
        capture_output=True,
        timeout=305 if mode == "run" else 190,
    )
    lines = result.stdout.decode("utf8", "replace").splitlines()
    reports = [line[7:] for line in lines if line.startswith("REPORT ")]
    if result.returncode or len(reports) != 1:
        note = next((line for line in lines if line.startswith("CHECK_FAILED ")), "unavailable")
        raise RuntimeError(mode + " " + note)
    return json.loads(reports[0])


def native_export(folder, export, state, cfg):
    data = export["config"]
    if (
        {m["mcp_url"] for m in data["mcp_info"]} != {cfg["url"]}
        or set(export["skills"]) != set(cfg["new_skills"])
        or data["agent_id"] != state["roles"][spec.CHIEF]["id"]
    ):
        raise RuntimeError("Unexpected scope in native export")
    for name, role in state["roles"].items():
        row = data["agent_info"][str(role["id"])]
        if (
            row["name"] != name
            or sorted(row["skill_names"]) != sorted(role["skills"])
            or sorted(t["name"] for t in row["tools"]) != sorted(role["tools"])
            or sorted(row["managed_agents"]) != sorted(aid for aid, _ in role["pins"])
        ):
            raise RuntimeError("Unexpected native role")
    files = {"agent.json": encode(data)}
    for name, encoded in export["skills"].items():
        blob = base64.b64decode(encoded, validate=True)
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            text = z.read(name + "/SKILL.md").decode("utf8").replace("\r\n", "\n")
            if text.partition("\n---\n")[2].strip() != cfg["new_skills"][name]["content"] or z.testzip():
                raise RuntimeError("Native skill mismatch")
        files["skills/" + name + ".zip"] = blob
    bundle = archive(files)
    (folder / "team.zip").write_bytes(bundle)
    return hashlib.sha256(bundle).hexdigest()


def deploy(scope, knowledge_id, apply, *, routing=7, park_knowledge_id=None):
    cfg = config(knowledge_id, scope, routing=routing, park_knowledge_id=park_knowledge_id)
    WORK.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="release-", dir=WORK))
    before = worker("snapshot", cfg)
    write(run / "before.json", before)
    try:
        state = worker("install" if apply else "export", cfg, before=before)
        export = state.pop("export")
        digest = native_export(run, export, state, cfg)
        if worker("inspect", cfg) != state:
            raise RuntimeError("Deployment read-back failed")
    finally:
        after = worker("snapshot", cfg)
        write(run / "after.json", after)
        if before != after:
            raise RuntimeError("Protected agent drift")
    active = dict(
        scope,
        knowledge_id=knowledge_id,
        park_knowledge_id=cfg.get("park_knowledge_id"),
        binding=state,
        binding_digest=sha(state),
        team_digest=sha(cfg),
        service=spec.SERVICE,
        archive_sha256=digest,
        protected=before,
    )
    write(run / "deployment.json", active)
    write(run / "activation.json", active)
    os.replace(run / "activation.json", ACTIVE)
    print("Verified", run.name, {name: r["id"] for name, r in state["roles"].items()}, before, flush=True)


def evidence(trace):
    tools = trace["tools"]
    events = trace["events"]
    calls = [t["name"] for t in tools if t["success"]]
    answers = [e["text"] for e in events if e["type"] == "final_answer"]
    start = [e["ref"] for e in events if e["type"] == "subagent_start"]
    end = [e["ref"] for e in events if e["type"] == "subagent_end"]
    findings, submitted, confirmed, full = set(), set(), set(), set()
    verified_items = {}
    park_items = []
    readbacks = []
    park_text = {}
    rejected_keys = set()
    catalogued, inventoried, reviewed = set(), set(), set()
    for call in tools:
        if not call["success"]:
            continue
        data = call.get("data")
        if isinstance(data, dict) and set(data) == {"result"}:
            data = data["result"]
        args = call.get("args", {})
        project = args.get("project")
        if call["name"] == "review_projects" and isinstance(data, dict):
            catalogued.update(p["key"] for p in data.get("projects", []) if p.get("key"))
        if call["name"] in {
            "review_backscan",
            "review_checklist",
            "review_learning",
            "review_repair",
        } and isinstance(data, dict):
            readbacks.append(dict(name=call["name"], args=args, digest=sha(data)))
        if isinstance(data, dict) and data.get("key") == project and project:
            if call["name"] == "review_checklist":
                inventoried.add(project)
            if call["name"] in ("review_graph", "review_history", "review_standards"):
                reviewed.add(project)
            findings.update((project, r["id"]) for r in data.get("findings", []) if r.get("id"))
        if call["name"] == "review_priorities" and isinstance(data, dict):
            for item in data.get("items", []):
                if not item.get("id") or not item.get("key") or not item.get("verification"):
                    continue
                k = (item["key"], item["id"])
                if k in park_text and park_text[k] != item["reason"]:
                    rejected_keys.add(k)
                park_text[k] = item["reason"]
                findings.add(k)
                park_items.append(item)
        if call["name"] == "review_verify":
            key = (project, args.get("finding"))
            submitted.add(key)
            if (
                isinstance(data, dict)
                and data.get("id") == key[1]
                and data.get("status") not in (None, "拒绝")
                and (key not in park_text or data.get("text") == park_text[key])
            ):
                gates = data.get("checks", {})
                if (
                    all(gates.get(k) is True for k in ("version", "quote", "scope"))
                    and False not in gates.values()
                ):
                    if key in findings:
                        confirmed.add(key)
                        if gates.get("calculation") is True and gates.get("standard") is True:
                            full.add(key)
                        if isinstance(data.get("text"), str) and data["text"].strip():
                            verified_items[key] = dict(
                                project=project,
                                id=key[1],
                                text=data["text"],
                                status=data["status"],
                                checks=gates,
                                pages=data.get("pages", []),
                            )
                        continue
            rejected_keys.add(key)
    confirmed -= rejected_keys
    full -= rejected_keys
    checks = dict(
        source_verified=len(findings & confirmed),
        five_applied_and_passed=len(findings & full),
        observed_findings=len(findings),
        submitted=len(submitted),
        linked=len(findings & submitted),
        incomplete_finish=bool(findings and not findings & submitted),
        rejected=len(submitted - confirmed),
        # A tool result can contain an obsolete edition of a standard. One unrelated
        # successful quote is never sufficient to release a partly rejected answer.
        release_blocked=bool(submitted - (findings & confirmed))
        or any(not call["success"] and call["name"] == "review_verify" for call in tools),
        completed=trace["status"] == "completed",
        delegated=bool(start and sorted(start) == sorted(end)),
        located="review_projects" in calls,
        read=bool(set(calls) & (spec.MCP_TOOLS - {"review_verify", "review_projects"})),
        verification_called="review_verify" in calls,
        final=bool(answers and answers[-1].strip()),
        scope=all(t["name"] in spec.MCP_TOOLS for t in tools),
        knowledge_hits=sum(len(e.get("hits", [])) for e in events),
        model_skills=sum(e.get("name") == "read_skill_md" for e in events),
        invalid_calls=sum(not t["success"] for t in tools),
        scope_projects=len(catalogued),
        inventoried_projects=len(catalogued & inventoried),
        further_reviewed_projects=len(catalogued & reviewed),
        not_inventoried=sorted(catalogued - inventoried),
    )
    # A correctly verified consumables ledger cannot answer a stack emission question.
    q = trace.get("question", "")
    if (
        re.search(r"废气|排放浓度|排放量", q)
        and not re.search(r"活性炭|吸附|换炭|用炭|废炭|通报|旧档|回查|治理设施", q)
        and {"review_graph", "review_repair"}.intersection(calls)
        and "review_standards" not in calls
    ):
        checks.update(wrong_subject=True, release_blocked=True)
        confirmed.clear()
    if __package__:
        from .park_standards import native_links
    else:
        from park_standards import native_links

    links = native_links(trace, [v for k, v in verified_items.items() if k in confirmed])
    checks["native_references"] = len(links)
    if trace.get("standard_ref") and "review_standards" in calls and not links:
        # Never present local catalogue matches as native references on a failed or unrelated lookup.
        checks["native_lookup_incomplete"] = True
    if ("review_backscan" in calls and "review_learning" not in calls
            and re.search(r"学会|读表|表格经验|看表|表格结构", q)
            and not re.search("通报|回查|回扫", q)):
        checks.update(wrong_subject=True, release_blocked=True)
        confirmed.clear()
    # Keep the true stream only in the consented local experiment trace.
    # The interactive bridge must not relay unverified numbers or generate substitutes.
    return dict(
        checks=checks,
        answer=answers[-1] if answers and not checks["release_blocked"] else "",
        native_references=links if not checks["release_blocked"] else [],
        tools=calls,
        verified_items=[item for key, item in verified_items.items() if key in confirmed],
        readbacks=readbacks if not checks["release_blocked"] else [],
        park_items=park_items if not checks["release_blocked"] and confirmed else [],
    )


def stalled_before_read(trace, result):
    """Only a delegated loop re-reading the same Skill before any material was read."""
    checks = result["checks"]
    if (
        result["tools"] != ["review_projects"]
        or not all(checks[k] for k in ("completed", "scope", "delegated", "located"))
        or any(
            checks[k]
            for k in ("read", "invalid_calls", "verification_called", "release_blocked", "observed_findings")
        )
    ):
        return False
    names = [
        e.get("args", {}).get("skill_name")
        for e in trace["events"]
        if e.get("name") == "read_skill_md" and isinstance(e.get("args"), dict)
    ]
    return any(n and names.count(n) >= 6 for n in set(x for x in names if isinstance(x, str)))


def run_request(question, scope, label="ask", *, ephemeral_url=None, trace_sink=None, recover=False):
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1500:
        raise ValueError("Invalid question")
    cfg, binding = load_config()
    if ephemeral_url is None:
        if any(scope[k] != cfg[k] for k in ("sha256", "revision")):
            raise ValueError("Task mismatch")
    else:
        if (
            label != "ask"
            or not isinstance(ephemeral_url, str)
            or not re.fullmatch(r"http://host\.docker\.internal:891[457]/[0-9a-f]{32}/sse", ephemeral_url)
        ):
            raise ValueError("Invalid temporary endpoint")
        cfg = dict(cfg, **approved(scope["sha256"], scope["revision"]), ephemeral_url=ephemeral_url)
    trace = worker("run", cfg, binding=binding, question=question.strip())
    if trace_sink is not None:
        trace_sink(dict(trace, question=question))
    result = evidence(dict(trace, question=question))
    if recover and ephemeral_url and trace_sink is None and stalled_before_read(trace, result):
        # Same grant, same question, a new runtime context. Never discard failed verification.
        second = worker("run", cfg, binding=binding, question=question.strip())
        result = evidence(dict(second, question=question))
        result["recovered_from_skill_loop"] = True
    if label != "ask":
        folder = Path(tempfile.mkdtemp(prefix=label + "-", dir=WORK))
        write(folder / "trace.json", dict(trace, question=question))
        write(folder / "result.json", result)
        print(folder.name, trace["seconds"], result["checks"], result["tools"], flush=True)
    return result


def evidence_index():
    """Summarize saved public benchmarks without exposing quotations or private grants."""
    cases = {q: label for label, q in QUESTIONS.items()}
    files = sorted(WORK.glob("*/trace.json"), key=lambda f: f.parent.name)
    for file in files:
        raw = file.read_bytes()
        trace = json.loads(raw)
        label = cases.get(trace.get("question"))
        if not label or not file.parent.name.startswith(label + "-"):
            continue
        result = evidence(trace)
        checks = result["checks"]
        yield dict(
            trace=file.parent.name,
            sha256=hashlib.sha256(raw).hexdigest(),
            case=label,
            roles=trace["runtime_refs"],
            seconds=trace["seconds"],
            model_requests=len(trace["usage"]),
            tools=result["tools"],
            checks=checks,
            verified_items=len(result["verified_items"]),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    for name in ("apply", "rebind", "inspect", "snapshot"):
        mode.add_argument("--" + name, action="store_true")
    routes = {"upgrade": 7, "upgrade-v8": 8, "upgrade-v9": 9, "use-v6": 6, "use-v7": 7, "use-v8": 8}
    routes.update({"upgrade-v10": 10, "upgrade-v11": 11, "use-v9": 9, "use-v10": 10})
    for name, target in routes.items():
        mode.add_argument(
            "--" + name, dest="route", action="store_const", const=(target, name.startswith("upgrade"))
        )
    mode.add_argument("--run", choices=["all", *QUESTIONS])
    mode.add_argument("--report", action="store_true", help="Read saved public trace summaries offline")
    parser.add_argument("--knowledge-id", type=int, default=1)
    parser.add_argument("--park-knowledge-id", type=int)
    parser.add_argument("--authorize", type=Path)
    parser.add_argument("--revision", type=int)
    args = parser.parse_args()
    if args.report:
        print(json.dumps(list(evidence_index()), ensure_ascii=False, indent=2))
    elif args.snapshot:
        print(worker("snapshot", config(args.knowledge_id, {})))
    elif args.route:
        if args.authorize is not None or args.revision is not None:
            parser.error("A routing change cannot alter document authorization")
        cfg, previous = load_config()
        if worker("inspect", cfg) != previous:
            raise RuntimeError("Binding drift")
        target, publish = args.route
        deploy(
            approved(cfg["sha256"], cfg["revision"]),
            cfg["knowledge_id"],
            publish,
            routing=target,
            **({"park_knowledge_id": args.park_knowledge_id or cfg.get("park_knowledge_id")} if target >= 10 else {}),
        )
    elif args.apply or args.rebind:
        if not args.authorize or not args.revision:
            parser.error("authorization manifest and revision are required")
        routing = 7 if args.apply else load_config()[1]["roles"][spec.CHIEF]["version"]
        deploy(read_scope(args.authorize, args.revision), args.knowledge_id, args.apply, routing=routing,
               park_knowledge_id=load_config()[0].get("park_knowledge_id") if routing >= 10 else None)
    else:
        cfg, binding = load_config()
        if worker("inspect", cfg) != binding:
            raise RuntimeError("Binding drift")
        if args.inspect:
            print("Scope and roles verified", cfg["revision"], len(cfg["sha256"]), worker("snapshot", cfg))
        if args.run:
            for name in QUESTIONS if args.run == "all" else [args.run]:
                run_request(QUESTIONS[name], cfg, label=name)


if __name__ == "__main__":
    main()
