"""A one-question, one-revision channel for the local Studio operator.
The deployed Nexent configuration and persistent demo grant never change.
"""

from contextlib import contextmanager
import json
import re
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from threading import Lock, Thread
import time

_LOCAL_CHANNEL = Lock()
ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def endpoint(binding, *, port=8914, question=""):
    if type(port) is not int or port not in (8914, 8915, 8917):
        raise ValueError("临时通道端口无效")
    import uvicorn
    from fastmcp.server.http import create_sse_app
    from mcp_servers.review_mcp import build_server

    token = secrets.token_hex(16)
    path = "/" + token
    app = create_sse_app(
        build_server(binding, question=question),
        message_path=path + "/messages/",
        sse_path=path + "/sse",
        host_origin_protection=True,
        allowed_hosts=["host.docker.internal", "127.0.0.1", "localhost"],
    )
    server = uvicorn.Server(
        uvicorn.Config(
            app, access_log=False, log_level="critical", timeout_graceful_shutdown=2, log_config=None
        )
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", port))
        worker = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            until = time.monotonic() + 15
            while not server.started:
                if not worker.is_alive() or time.monotonic() > until:
                    raise RuntimeError("临时通道未启动")
                time.sleep(0.05)
            yield f"http://host.docker.internal:{port}" + path + "/sse"
        finally:
            server.should_exit = True
            worker.join(5)


def replay_sections(binding, result, question=""):
    """Show only the bounded, read-only tables the team actually read on this revision."""
    from mcp_servers.review_mcp import ReviewTools
    from scripts.phase2_nexent import sha

    reader = ReviewTools(binding, question=question)
    allowed = {
        "review_checklist": reader.review_checklist,
        "review_learning": reader.review_learning,
        "review_backscan": reader.review_backscan,
        "review_repair": reader.review_repair,
    }
    sections = []
    seen = set()
    for request in result.get("readbacks", []):
        name = request["name"]
        if name not in allowed or name not in result["tools"]:
            raise ValueError("未授权的复核请求")
        if request["digest"] in seen:
            continue
        data = allowed[name](**request["args"])
        if sha(data) != request["digest"]:
            raise ValueError("档案或规则版本已变化，请重新核查")
        sections.append(dict(name=name, data=data))
        seen.add(request["digest"])
    return sections


def presentation(state, result, binding=None, *, question=""):
    """Bind the agent's chosen findings to the same local revision.

    The model may propose follow-ups. Its free prose cannot certify an extra
    number, a missing passage, an equipment identity or a legal conclusion.
    """
    projects = {p["audit"]["key"]: p for p in state["projects"]}
    sections = replay_sections(binding, result, question) if binding is not None else []
    items = []
    for item in result["verified_items"]:
        p = projects[item["project"]]
        row = next((r for r in p["audit"]["findings"] if r["id"] == item["id"]), None)
        if (
            not row
            or row["text"] != item["text"]
            or item["status"] == "拒绝"
            or not all(item["checks"].get(k) is True for k in ("version", "quote", "scope"))
            or False in item["checks"].values()
        ):
            raise ValueError("核验项目与本次任务不一致")
        items.append({**item, "company": p["company"], "evidence": row["evidence"]})
    park_items = []
    if result.get("park_items"):
        from ecoaudit.park_review import assessment, issue_id, LEVELS

        for t in result["park_items"]:
            p = projects[t["key"]]
            row = next(r for r in p["audit"]["findings"] if r["id"] == t["id"])
            rank, action = assessment(row)
            pages = [
                dict(code=c, page=n) for c, n in sorted({(e["code"], e["page"]) for e in row["evidence"]})
            ]
            if (
                issue_id(row) != t["issue"]
                or row["text"] != t["reason"]
                or p["company"] != t["company"]
                or pages != t["pages"]
                or LEVELS[rank] != t["level"]
                or action != t["action"]
            ):
                raise ValueError("跟进清单与原件版本不一致")
            park_items.append(
                dict(company=p["company"], level=LEVELS[rank], action=action, pages=pages, reason=row["text"])
            )
    # Extract only requests from the actual answer. Never rewrite its facts.
    requests = []
    for line in re.split(r"[\n。；]", result["answer"]):
        sentence = re.sub(r"^(?:[-•# ]+|\d+[.、]\s*)", "", line.replace("**", "").strip()).strip()
        if (
            re.match(r"^(?:建议|请|需|应|可|先|向|补|要求|核对|核实|确认|提供|索取|调取)", sentence)
            and re.search("补|核实|核对|查明|确认|提供|调取|索取", sentence)
            and re.search(
                "资料|单据|清单|监测|台账|记录|采样|设备|工况|点位|口径|分期|合同|工序|原件|排口|报告",
                sentence,
            )
            and not re.search(
                r"[0-9]|未见|缺少|没有|同一|通过|已|达标|超标|违法|违规|认定|批准|无需|不必|共用",
                sentence,
            )
            and 6 <= len(sentence) <= 150
        ):
            requests.append(sentence)
    # A free-text absence claim is never proof that the source omits a value.
    draft_warning = bool(
        re.search(
            "全文未见|没有数值|未提供|无法核算|资料没有|同一排气筒|材料中没有|均缺失|数据都缺|达标|超标|违法|违规|尚未交齐|明确缺|未批先建|同一套|同一设施|同一装置|找不到|其余不适用|其余均不适用|不齐全|未收齐|未交齐|缺件|没有提交",
            result["answer"],
        )
    )
    return dict(
        draft_warning=draft_warning,
        recovered_from_skill_loop=result.get("recovered_from_skill_loop", False),
        sections=sections,
        answer=result["answer"],
        tools=result["tools"],
        revision=state["revision"],
        source="Nexent",
        native_references=result.get("native_references", []),
        verified_items=items,
        park_items=park_items,
        requests=list(dict.fromkeys(requests))[:4],
        answer_scope="unreviewed_draft",
    )


def ask(task, revision, question):
    from scripts.phase2_bind import bind, prepare

    if not _LOCAL_CHANNEL.acquire(blocking=False):
        raise BlockingIOError("有另一项授权复核正在运行，请稍后再试。")
    try:
        source = task.root / f"r{revision}.json"
        grant = prepare(source)
        binding = task.root / (secrets.token_hex(12) + ".grant")
        try:
            bind(grant, binding)
            with endpoint(binding, question=question) as url:
                payload = dict(question=question, revision=revision, sha256=grant["documents"], url=url)
                run = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-X",
                        "utf8",
                        str(ROOT / "scripts/phase2_nexent_ask.py"),
                        "--ephemeral",
                    ],
                    input=json.dumps(payload).encode(),
                    capture_output=True,
                    timeout=400,
                    cwd=ROOT,
                    check=True,
                )
            result = json.loads(run.stdout.splitlines()[-1])
            if (
                not isinstance(result["answer"], str)
                or not result["answer"].strip()
                or not isinstance(result["tools"], list)
                or "review_projects" not in result["tools"]
            ):
                raise ValueError("未收到真实的协作核查结果")
            if prepare(source) != grant:
                raise ValueError("原件版本在核查中发生变化")
            return presentation(task.state(revision), result, binding, question=question)
        finally:
            binding.unlink(missing_ok=True)
    finally:
        _LOCAL_CHANNEL.release()
