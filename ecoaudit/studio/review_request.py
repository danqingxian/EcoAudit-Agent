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
def endpoint(binding):
    import uvicorn
    from fastmcp.server.http import create_sse_app
    from mcp_servers.review_mcp import build_server

    token = secrets.token_hex(16)
    path = "/" + token
    app = create_sse_app(
        build_server(binding),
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
        sock.bind(("127.0.0.1", 8914))
        worker = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            until = time.monotonic() + 15
            while not server.started:
                if not worker.is_alive() or time.monotonic() > until:
                    raise RuntimeError("临时通道未启动")
                time.sleep(0.05)
            yield "http://host.docker.internal:8914" + path + "/sse"
        finally:
            server.should_exit = True
            worker.join(5)


def presentation(state, result):
    """Bind the agent's chosen findings to the same local revision.

    The model may propose follow-ups. Its free prose cannot certify an extra
    number, a missing passage, an equipment identity or a legal conclusion.
    """
    projects = {p["audit"]["key"]: p for p in state["projects"]}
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
            "全文未见|没有数值|未提供|无法核算|资料没有|同一排气筒|材料中没有|均缺失|数据都缺",
            result["answer"],
        )
    )
    return dict(
        draft_warning=draft_warning,
        answer=result["answer"],
        tools=result["tools"],
        revision=state["revision"],
        source="Nexent",
        verified_items=items,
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
            with endpoint(binding) as url:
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
            return presentation(task.state(revision), result)
        finally:
            binding.unlink(missing_ok=True)
    finally:
        _LOCAL_CHANNEL.release()
