"""Local paired human trials. This module never changes an ontology or approves a rule."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import secrets
import threading
import time

from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse

from ecoaudit.ontology.efficiency import compare_effort
from ecoaudit.ontology.graph_store import build_graph
from ecoaudit.ontology.mining import mine_candidates
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.loader import fingerprint
from ecoaudit.studio.pages import STATIC, css, topbar


# Transcribed from the original PDF tables, before mining. The evidence for an edge
# is the physical row containing the component or facility, including a continued cell.
TASKS = {
    "ASPEC": dict(
        title="伟强 · 原辅料组分", location="验收报告 PDF 第 16 页（印刷第 10 页）· 表 2-6",
        question="只录入表中明确列出正含量的二甲苯、乙苯、四甲苯。其他成分不在本题范围内。每种成分单独连一条边。",
        note="连线表示潜在污染因子，不代表实测排放。证据选择该成分所在行。",
        relation="DERIVES_POLLUTANT", labels=["原辅料", "潜在污染因子"],
        left=["水性漆", "仿古漆", "金油", "稀释剂"], right=["乙醇", "乙酸丁酯", "二甲苯", "乙苯", "四甲苯"],
        stage="acceptance", prefix="ASPEC_P016_TBL2-6_", start=2, end=5,
        pdf="4f205132e50f1dfed750143c4acb29ecf7e36c9a00d0f6843d4651a68a1836ea",
        slice="ea763b5b23e029a0ee38a6b666cf622a73d1c0cf16adaebde19d3e33d88b74ec",
        gold=[("仿古漆", "二甲苯", 3), ("仿古漆", "乙苯", 3), ("金油", "二甲苯", 4),
              ("稀释剂", "二甲苯", 5), ("稀释剂", "四甲苯", 5)],
    ),
    "GEIA": dict(
        title="大华 · 废气治理", location="环评报告 PDF 第 66 页（印刷第 62 页）· 废气治理续表",
        question="只录入原表中有 TA 编号的工序与治理设施。一个工序可接多套设施，逐条连线。斜线表示无编号。",
        note="首两行在原件中共用工序栏。证据选择设施编号所在行。DA 是排口编号，不是治理设施编号。",
        relation="TREATED_BY", labels=["产污工序", "治理设施"],
        left=["注塑", "焊接", "破碎", "印刷", "滴漆", "点胶", "擦拭"], right=["TA001", "TA003", "TA004"],
        stage="eia", prefix="GEIA_P066_TBLp66-2_", start=1, end=8,
        pdf="4d941832815aac6ed3edb0d8802774a55866e885062f2661057de1927a055682",
        slice="f56270daae12fa315499a2a4aaf3fdab626ed9cc7469ac58a4a006f3982f7d4b",
        gold=[("注塑", "TA003", 1), ("注塑", "TA004", 2), ("滴漆", "TA001", 6)],
    ),
}


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def edge_digest(task, edges):
    """Use fixed node name vocabularies, no prefilled endpoints in the manual arm."""
    canonical = set()
    if not isinstance(edges, list) or not 1 <= len(edges) <= 64:
        raise ValueError("请先录入实际核对的关系。")
    for edge in edges:
        if (not isinstance(edge, (tuple, list)) or len(edge) != 3
                or edge[0] not in task["left"] or edge[1] not in task["right"]
                or type(edge[2]) is not int or not task["start"] <= edge[2] <= task["end"]):
            raise ValueError("请检查起点、终点和证据行。")
        canonical.add((task["relation"], edge[0], edge[1], task["prefix"] + f"ROW{edge[2]:02}"))
    if len(canonical) != len(edges):
        raise ValueError("同一条关系和证据只需录入一次。")
    return _digest(sorted(canonical))


def load_slice(out_dir, reports, code):
    task = TASKS[code]
    idx = AssetIndex.from_json(out_dir / f"{code}_assets.json")
    original = reports / Path(idx.source_pdf).name
    if (original.resolve().parent != reports.resolve() or original.is_symlink()
            or idx.project_code != code or idx.source_sha256 != task["pdf"]
            or fingerprint(original) != task["pdf"]):
        raise ValueError(f"{code} 原件版本不符，请检查报告目录和索引。")
    cells = sorted([a.asset_id, a.text] for a in idx.assets
                   if a.asset_id.startswith(task["prefix"]) and a.kind in {"ROW", "CELL"}
                   and a.row and a.row <= task["end"])
    if _digest(cells) != task["slice"]:
        raise ValueError(f"{code} 表格证据发生变化，须重新核实任务。")
    return idx


def prepare(idx, code, arm):
    task = TASKS[code]
    view = {k: task[k] for k in ("title", "location", "question", "note", "labels", "left", "right")}
    view["rows"] = []
    for n in range(task["start"], task["end"] + 1):
        evidence = idx.get(task["prefix"] + f"ROW{n:02}")
        view["rows"].append(dict(n=n, id=evidence.asset_id, text=evidence.text))
    if arm == "assisted":
        graph = build_graph({task["stage"]: idx})
        proposals = mine_candidates({code: idx}, graph, max_chunks=0)["candidates"]
        candidates = []
        for item in proposals:
            if item["relation"] != task["relation"]:
                continue
            # Attach the target's physical evidence row. Never filter by the gold edges.
            for aid in item["ids"]:
                a = idx.get(aid)
                if (aid.startswith(task["prefix"]) and a.kind == "CELL" and a.col == 3
                        and task["start"] <= a.row <= task["end"]
                        and item["target"] in "".join(a.text.split())):
                    edge = [item["source"], item["target"], a.row]
                    if edge[0] in task["left"] and edge[1] in task["right"] and edge not in candidates:
                        candidates.append(edge)
        view["candidates"] = candidates
    return view


def schedule(reverse):
    # Each reviewer encounters both orderings. Avoid back-to-back repeats of one source.
    first, second = ("assisted", "manual") if reverse else ("manual", "assisted")
    return [["ASPEC", first], ["GEIA", second], ["ASPEC", second], ["GEIA", first]]


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Study:
    """One server timer and one non-replayable stream of pointer events per trial."""

    def __init__(self, out_dir, reports):
        self.out, self.reports = Path(out_dir), Path(reports)
        self.folder = self.out / "day11-12" / "effort"
        self.sessions = {}
        self.lock = threading.Lock()

    def _save(self, session):
        trials = session["trials"]
        result = dict(protocol="effort-1", reviewer=session["reviewer"], order=session["order"],
                      consent_at=session["consent_at"], completed=len(trials) == 4, trials=trials,
                      sources={k: dict(sha256=v["pdf"], slice_sha256=v["slice"]) for k, v in TASKS.items()},
                      comparison=compare_effort(trials))
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / (session["reviewer"] + ".json")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
        tmp.replace(path)
        return result

    def _view(self, session):
        done = len(session["trials"])
        view = dict(reviewer=session["reviewer"], done=done, order=session["order"])
        if done == 4:
            view["report"] = session["report"]
        elif session.get("active"):
            trial = session["active"]
            view.update(material=trial["material"], sequence=trial["sequence"], attempt=trial["attempt"],
                        elapsed_ms=(time.monotonic_ns() - trial["start"]) // 1_000_000)
        return view

    def act(self, request):
        # Requests never contain timing totals, aggregate clicks, gold, arm, identity or a path.
        if not isinstance(request, dict):
            raise ValueError("请求格式无效。")
        op = request.get("op")
        fields = {"join": {"consent"}, "view": {"token"}, "begin": {"token", "round"},
                  "click": {"token", "round", "sequence"},
                  "submit": {"token", "round", "sequence", "edges", "finish_unmatched"}}
        if not isinstance(op, str) or op not in fields or set(request) != fields[op] | {"op"}:
            raise ValueError("请求字段有误。")
        with self.lock:
            if op == "join":
                if request["consent"] is not True:
                    raise ValueError("请本人同意后再开始。")
                for code in TASKS:
                    load_slice(self.out, self.reports, code)
                token = secrets.token_urlsafe(32)
                session = dict(reviewer=secrets.token_hex(12), order=schedule(secrets.randbits(1)),
                               consent_at=_utc(), trials=[])
                self.sessions[token] = session
                return dict(self._view(session), token=token)
            token = request["token"]
            if not isinstance(token, str) or token not in self.sessions:
                raise PermissionError("评测会话已失效，请在原标签页继续或重新开始。")
            session = self.sessions[token]
            if op == "view":
                return self._view(session)
            current = len(session["trials"])
            if type(request["round"]) is not int or current != request["round"] or current >= 4:
                raise ValueError("轮次已更新，请刷新页面。")
            code, arm = session["order"][current]
            trial = session.get("active")
            if op == "begin":
                if trial:
                    raise ValueError("本轮已在计时，请刷新页面继续。")
                idx = load_slice(self.out, self.reports, code)
                started = time.monotonic_ns()
                session["active"] = dict(start=started, started_at=_utc(), sequence=0, attempt=0,
                                         material=prepare(idx, code, arm))
                return self._view(session)
            if (not trial or type(request["sequence"]) is not int
                    or request["sequence"] != trial["sequence"] + int(op == "click")):
                raise ValueError("操作序号有误，不能重复提交。请刷新页面。")
            if op == "click":
                trial["sequence"] += 1
                return dict(sequence=trial["sequence"])
            if type(request["finish_unmatched"]) is not bool:
                raise ValueError("请确认是否结束本轮。")
            gold = edge_digest(TASKS[code], TASKS[code]["gold"])
            result = edge_digest(TASKS[code], request["edges"])
            elapsed = (time.monotonic_ns() - trial["start"]) // 1_000_000
            if elapsed < 1:
                raise ValueError("计时无效。")
            if result != gold and not (request["finish_unmatched"] and trial["attempt"]):
                trial["attempt"] += 1
                return dict(self._view(session), mismatch=True)
            record = dict(task=code, reviewer=session["reviewer"], arm=arm, started_at=trial["started_at"],
                          elapsed_ms=elapsed, clicks=trial["sequence"], attempts=trial["attempt"] + 1,
                          gold=gold, result=result, correct=gold == result, edges=request["edges"],
                          candidate_count=len(trial["material"].get("candidates", [])))
            updated = dict(session, trials=[*session["trials"], record], active=None)
            updated["report"] = self._save(updated)
            self.sessions[token] = updated
            return self._view(updated)


def register(mcp, out_dir, reports_dir, links):
    study = Study(out_dir, reports_dir)
    headers = {"Cache-Control": "no-store", "X-Frame-Options": "DENY",
               "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}

    @mcp.custom_route("/benchmark/effort", methods=["GET"])
    async def effort_page(request):
        body = (STATIC / "effort.html").read_text("utf8")
        body = body.replace("<!--styles-->", css() + (STATIC / "effort.css").read_text("utf8"))
        body = body.replace("<!--topbar-->", topbar(links, "effort"))
        return HTMLResponse(body.replace("/*client*/", (STATIC / "effort.js").read_text("utf8")), headers=headers)

    @mcp.custom_route("/api/benchmark/effort", methods=["POST"])
    async def effort_api(request):
        def response(content, status=200):
            return JSONResponse(content, status_code=status, headers=headers)

        origin = request.headers.get("origin")
        if (request.headers.get("x-ecoaudit-request") != "effort"
                or request.headers.get("content-type", "").split(";")[0] != "application/json"
                or (origin and origin != str(request.base_url).rstrip("/"))):
            return response({"error": "仅接受工作台本页请求。"}, 403)
        try:
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 16384:
                    return response({"error": "请求过大。"}, 413)
            data = json.loads(body)
            return response(await run_in_threadpool(study.act, data))
        except PermissionError as exc:
            return response({"error": str(exc)}, 403)
        except (json.JSONDecodeError, UnicodeError, KeyError, TypeError, OSError):
            return response({"error": "请核实 ASPEC 与 GEIA 原件、资产索引及本地结果目录。"}, 400)
        except ValueError as exc:
            return response({"error": str(exc)}, 400)
