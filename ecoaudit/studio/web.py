"""核查工作台的网页路由，挂在 MCP 服务同一端口（FastMCP.custom_route）。

GET  /                    总览
GET  /report/{code}       报告核查、跨文件比较、原文证据、人工复核记录
GET  /evolve              规则验证和审批状态
GET  /lifecycle           四阶段账本与核算检查
GET  /api/lifecycle       四阶段账图（JSON）
GET  /upload              上传新报告核查
GET  /benchmark/effort    真人建图配对实验
POST /api/upload          接收文件并在后台核查，返回任务号
GET  /api/job/{id}        查询核查进度
GET  /api/report/{code}   报告数据（JSON）
GET  /evidence/{name}     原文高亮截图
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import threading
import time
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse

from ecoaudit.studio import data as D, effort, lifecycle, manual, sandbox
from ecoaudit.studio.pages import page

TOKEN = secrets.token_urlsafe(16)
MAX_BYTES = 60 * 1024 * 1024
ALLOWED = {".pdf", ".doc", ".docx", ".txt", ".rtf", ".htm", ".html"}
LINKS = {"home": "/", "lifecycle": "/lifecycle", "sandbox": "/sandbox", "report": "/report/{code}", "evolve": "/evolve", "approve": "/approve", "upload": "/upload",
         "uploadApi": "/api/upload", "jobApi": "/api/job/{id}", "effort": "/benchmark/effort"}
_log = logging.getLogger(__name__)


def _kg_version() -> str:
    try:
        from ecoaudit.evolve import rules as R
        return R.current_version()
    except Exception:  # noqa: BLE001
        return ""


def _proposals() -> dict:
    try:
        from ecoaudit.evolve import approval as A
        result = {p["proposal_id"]: {"status": p["status"], "status_cn": A.STATUS_CN.get(p["status"], p["status"]),
                                     "approved": [r["rule_id"] for r in p["rules"] if r.get("approved")]}
                  for p in A.list_proposals()}
        for rec in A.records():
            p = result.get(rec.get("proposal_id"))
            if p and rec.get("backscan_hits") is not None and set(p["approved"]).intersection(rec.get("rules", [])):
                p["last_scan"] = {"at": rec.get("at"), "count": len(rec["backscan_hits"])}
        return result
    except Exception:  # noqa: BLE001
        return {}


def _llm_on() -> bool:
    try:
        from ecoaudit.llm import get_llm
        return get_llm(None) is not None
    except Exception:  # noqa: BLE001
        return False


def home_data(out_dir: Path, sse: str = "", n_tools: int = 20) -> dict:
    return {"projects": D.list_projects(out_dir), "sse": sse, "n_tools": n_tools}


def evolve_data(out_dir: Path, with_status: bool = True) -> dict:
    return {"evolutions": D.evolution_bundles(out_dir), "proposals": _proposals() if with_status else {},
            "kg_version": _kg_version()}


def _safe_name(name: str) -> str:
    name = Path(name).name
    stem, suf = Path(name).stem, Path(name).suffix.lower()
    stem = re.sub(r"[^\w一-鿿\-·（）()]+", "_", stem).strip("._") or "report"
    stem = stem[:80]
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM\d|LPT\d", stem, re.I):
        stem = "_" + stem
    return stem + suf


def _compare(out_dir: Path, code: str, attachment: Path, facility: str) -> None:
    """Compare only within a named project and facility, leaving ambiguous inputs unresolved."""
    from ecoaudit.parser.assets import AssetIndex
    from ecoaudit.parser.loader import index_any
    from ecoaudit.reconcile import reconcile, review_balance

    base = AssetIndex.from_json(out_dir / f"{code}_assets.json")
    # Scope the attachment's asset IDs to this upload, including long project codes.
    suffix = hashlib.sha256(attachment.name.encode()).hexdigest()[:10]
    spec_code = f"{code[:19]}_S{suffix}"
    try:
        spec, _ = index_any(attachment, spec_code)
        cross = reconcile([base, spec], facility)
        if not cross.get("reason") and {r["document"] for r in cross["evidence"]} != {code, spec_code}:
            cross = {"status": "insufficient", "reason": "未在两份材料中同时找到该设施及其带单位的参数，已停止合并。",
                     "evidence": [], "comparisons": []}
    except Exception:
        _log.exception("Attachment comparison failed for %s", code)
        cross = {"status": "insufficient", "reason": "未能读取附件，请核对文件格式及设备标识。",
                 "evidence": [], "comparisons": []}
    checks = []
    # Only compare alternative fills when the other three parameters each have
    # one unambiguous source in the main report. Never splice in an attachment value.
    fields = {key: [] for key in ("fill_kg", "cycles", "removed_kg", "waste_kg")}
    for row in cross["evidence"]:
        if row["document"] == code and row["field"] in fields:
            fields[row["field"]].append(row["asset_id"])
    rest = [fields[k] for k in ("cycles", "removed_kg", "waste_kg")]
    if all(len(ids) == 1 for ids in rest):
        for fill in fields["fill_kg"]:
            try:
                checks.append(review_balance(base, fill, *(ids[0] for ids in rest)))
            except ValueError:
                continue
    payload = {"cross": cross, "scenarios": checks, "documents": {code: base.source_pdf, spec_code: attachment.name}}
    (out_dir / f"{code}_comparison.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _run_job(job: dict, path: Path, code: str, out_dir: Path, use_llm: bool,
             attachment: Path | None = None, facility: str = ""):
    try:
        from ecoaudit.cli import audit_file
        r = audit_file(str(path), code, out_dir, crop=True, use_llm=use_llm)
        if attachment:
            _compare(out_dir, code, attachment, facility)
        job.update(state="done", n_findings=len(r["findings"]), seconds=r["meta"]["seconds"])
    except Exception:
        _log.exception("Report check failed for %s", code)
        job.update(state="error", error="未能完成核查，请确认文件可读、未加密并与扩展名相符。详细原因见服务日志。")
    finally:
        job["finished"] = time.time()


def register(mcp, out_dir: Path, reports_dir: Path, sse_url: str = "", n_tools: int = 20):
    jobs: dict[str, dict] = {}
    out_dir, reports_dir = Path(out_dir), Path(reports_dir)
    ev_dir = out_dir / "evidence"
    img_url = lambda name: f"/evidence/{name}"  # noqa: E731
    from ecoaudit.studio import intake
    intake.register(mcp, out_dir)
    manual.register(mcp, out_dir, TOKEN, reports_dir)
    lifecycle.register(mcp, out_dir, reports_dir)
    sandbox.register(mcp, out_dir, reports_dir)
    effort.register(mcp, out_dir, reports_dir, LINKS)

    @mcp.custom_route("/", methods=["GET"])
    async def home(request: Request):
        return HTMLResponse(page("环评智核 · 核查工作台", "home", home_data(out_dir, sse_url, n_tools), LINKS, "home", _kg_version()))

    @mcp.custom_route("/report/{code}", methods=["GET"])
    async def report(request: Request):
        b = D.report_bundle(out_dir, request.path_params["code"], img_url)
        if not b:
            return HTMLResponse(page("找不到报告", "home", home_data(out_dir, sse_url, n_tools), LINKS, "home", _kg_version()), status_code=404)
        links = LINKS
        if manual.index_path(out_dir, b["code"]):
            links = dict(LINKS, manualApi=f"/api/report/{b['code']}", manualToken=TOKEN)
        return HTMLResponse(page(f"{b['title']} · 环评智核", "report", b, links, "home", _kg_version()),
                            headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/api/report/{code}", methods=["GET"])
    async def report_json(request: Request):
        b = D.report_bundle(out_dir, request.path_params["code"], img_url)
        return JSONResponse(b) if b else JSONResponse({"error": "not found"}, status_code=404)

    @mcp.custom_route("/evolve", methods=["GET"])
    async def evolve(request: Request):
        return HTMLResponse(page("规则验证 · 环评智核", "evolve", evolve_data(out_dir), LINKS, "evolve", _kg_version()))

    @mcp.custom_route("/upload", methods=["GET"])
    async def upload_page(request: Request):
        return HTMLResponse(page("核查新报告 · 环评智核", "upload", {"token": TOKEN, "llm": _llm_on(),
                            "maxBytes": MAX_BYTES, "allowed": sorted(ALLOWED)}, LINKS, "upload", _kg_version()),
                            headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/api/upload", methods=["POST"])
    async def upload(request: Request):
        size = request.headers.get("content-length", "")
        if size.isdecimal() and int(size) > MAX_BYTES + 65536:
            return JSONResponse({"error": "报告和附件合计不能超过 60 MB。"}, status_code=413)
        attachment = None
        facility = ""
        async with request.form(max_files=2, max_fields=5) as form:
            if form.get("token") != TOKEN:
                return JSONResponse({"error": "页面已过期，请刷新后重试。"}, status_code=403)
            code = str(form.get("code", "")).strip()
            if not D.CODE_RE.fullmatch(code):
                return JSONResponse({"error": "项目编码只能用字母、数字、下划线和短横线，最多 32 位。"}, status_code=400)
            use_llm = form.get("use_llm") == "yes"
            if use_llm and not _llm_on():
                return JSONResponse({"error": "大模型不可用，请取消勾选后重试。"}, status_code=400)
            f = form.get("file")
            if not getattr(f, "filename", ""):
                return JSONResponse({"error": "请选择报告文件。"}, status_code=400)
            name = _safe_name(f.filename)
            if Path(name).suffix.lower() not in ALLOWED:
                return JSONResponse({"error": "只支持 PDF、Word、RTF、网页和文本版报告。"}, status_code=400)
            blob = await f.read(MAX_BYTES + 1)
            if len(blob) > MAX_BYTES:
                return JSONResponse({"error": "单份报告不能超过 60 MB。"}, status_code=413)
            if not blob:
                return JSONResponse({"error": "文件为空，请重新选择。"}, status_code=400)
            if name.endswith(".pdf") and not blob.startswith(b"%PDF"):
                return JSONResponse({"error": "请选择有效的 PDF 文件。"}, status_code=400)
            extra = form.get("attachment")
            if getattr(extra, "filename", ""):
                from ecoaudit.reconcile import UNIT
                facility = str(form.get("facility", "")).upper().strip()
                if not UNIT.fullmatch(facility):
                    return JSONResponse({"error": "请填写两份材料共有的排口或设施编号，如 DA001。"}, status_code=400)
                extra_name = _safe_name(extra.filename)
                if Path(extra_name).suffix.lower() not in ALLOWED:
                    return JSONResponse({"error": "附件格式不支持。"}, status_code=400)
                extra_blob = await extra.read(MAX_BYTES - len(blob) + 1)
                if len(blob) + len(extra_blob) > MAX_BYTES:
                    return JSONResponse({"error": "报告和附件合计不能超过 60 MB。"}, status_code=413)
                if not extra_blob or (extra_name.endswith(".pdf") and not extra_blob.startswith(b"%PDF")):
                    return JSONResponse({"error": "设备附件为空或无效。"}, status_code=400)
                if extra_blob == blob:
                    return JSONResponse({"error": "附件内容与报告相同，请提供独立的设备清单。"}, status_code=400)
        # Check before writing, and never replace another task's input or results.
        if any(j["state"] == "running" for j in jobs.values()):
            return JSONResponse({"error": "已有报告正在核查，请稍后提交。"}, status_code=429)
        if any((out_dir / f"{code}_{kind}.json").exists() for kind in ("findings", "rootcause", "assets", "comparison")):
            return JSONResponse({"error": "这个项目编码已有记录。请更换编码以保留之前的核查结果。"}, status_code=409)
        reports_dir.mkdir(parents=True, exist_ok=True)
        job_id = secrets.token_hex(6)
        dst = reports_dir / name
        if dst.exists():
            dst = reports_dir / f"{code}_{job_id}_{name}"
        try:
            with dst.open("xb") as fh:
                fh.write(blob)
            if facility:
                attachment = reports_dir / f"{code}_{job_id}_SPEC_{extra_name}"
                with attachment.open("xb") as fh:
                    fh.write(extra_blob)
        except OSError:
            return JSONResponse({"error": "保存失败，请确认文件名和报告目录的写入权限。"}, status_code=409)
        for key in [k for k, j in jobs.items() if time.time() - j.get("finished", time.time()) > 86400]:
            jobs.pop(key)
        jobs[job_id] = {"state": "running", "code": code, "file": dst.name, "started": time.time()}
        threading.Thread(target=_run_job, args=(jobs[job_id], dst, code, out_dir, use_llm, attachment, facility),
                         daemon=True).start()
        return JSONResponse({"job": job_id, "file": dst.name})

    @mcp.custom_route("/api/job/{job_id}", methods=["GET"])
    async def job(request: Request):
        j = jobs.get(request.path_params["job_id"])
        if not j:
            return JSONResponse({"state": "error", "error": "任务不存在（服务可能重启过）"}, status_code=404)
        return JSONResponse({**j, "elapsed": round(j.get("finished", time.time()) - j["started"], 1)},
                            headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/evidence/{name}", methods=["GET"])
    async def evidence(request: Request):
        name = request.path_params["name"]
        p = ev_dir / name
        if not re.fullmatch(r"[\w.-]+\.png", name) or not p.is_file() or p.resolve().parent != ev_dir.resolve():
            return HTMLResponse("not found", status_code=404)
        return FileResponse(p, media_type="image/png")
