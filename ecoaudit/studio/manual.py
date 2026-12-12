"""Local-only evidence selection for the current report revision."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.parser.loader import fingerprint
from ecoaudit.studio.data import CODE_RE
from ecoaudit.supplement import supplement


def index_path(out_dir: Path, code: str) -> Path | None:
    if not CODE_RE.fullmatch(code):
        return None
    path = out_dir / f"{code}_assets.json"
    return path if path.is_file() and path.resolve().parent == out_dir.resolve() else None


class StaleSource(ValueError):
    pass


def _read(path: Path, code: str, reports_dir: Path):
    contents = path.read_bytes()
    d = json.loads(contents)
    if d["project_code"] != code:
        raise ValueError("项目编码与索引记录不一致，请重新建档。")
    idx = AssetIndex(code, d["source_pdf"], d["n_pages"], [Asset(**row) for row in d["assets"]],
                     d.get("source_sha256"))
    source = (reports_dir / idx.source_pdf).resolve()
    if (not idx.source_sha256 or source.parent != reports_dir.resolve()
            or not source.is_file() or fingerprint(source) != idx.source_sha256):
        raise StaleSource("原件已变更、缺失或旧索引没有记录原件指纹。当前只保留历史结果，请按新编码重新建档。")
    return idx, hashlib.sha256(contents).hexdigest()


def _list(path, code, page, reports_dir):
    from ecoaudit.candidates import candidates
    idx, revision = _read(path, code, reports_dir)
    if page and page > idx.n_pages:
        raise ValueError(f"页码超出范围，本报告共 {idx.n_pages} 页。")
    return {"revision": revision, "source_sha256": idx.source_sha256, "pages": idx.n_pages,
            "candidates": candidates(idx, page=page)}


def _run(path, code, body, reports_dir):
    idx, revision = _read(path, code, reports_dir)
    if body.get("revision") != revision:
        return None
    return {**supplement(idx, body["selection"]), "source_sha256": idx.source_sha256}


def register(mcp, out_dir: Path, token: str, reports_dir: Path):
    def respond(payload, status=200):
        return JSONResponse(payload, status_code=status, headers={"Cache-Control": "no-store"})

    def error(message, status=400):
        return respond({"error": message}, status)

    @mcp.custom_route("/api/report/{code}/candidates", methods=["GET"])
    async def list_evidence(request: Request):
        code = request.path_params["code"]
        path = index_path(out_dir, code)
        if not path:
            return error("找不到这份报告的原文索引，请先建档。", 404)
        page = request.query_params.get("page", "")
        if page and not re.fullmatch(r"[1-9]\d{0,6}", page):
            return error("请输入从 1 开始的页码。")
        try:
            result = await run_in_threadpool(_list, path, code, int(page) if page else None, reports_dir)
            return respond(result)
        except StaleSource as exc:
            return error(str(exc), 409)
        except (OSError, TypeError, KeyError, json.JSONDecodeError):
            return error("原文索引不完整，请重新建档。", 409)
        except ValueError as exc:
            return error(str(exc))

    @mcp.custom_route("/api/report/{code}/supplement", methods=["POST"])
    async def calculate(request: Request):
        if request.headers.get("x-ecoaudit-token") != token:
            return error("页面已过期，请先保留备注，再刷新重试。", 403)
        code = request.path_params["code"]
        path = index_path(out_dir, code)
        if not path:
            return error("找不到这份报告的原文索引，请先建档。", 404)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 65536:
                return error("选证内容过长，请只提交本次核算所需的原文和说明。", 413)
            raw.extend(chunk)
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            return error("请提交有效的 JSON 数据。")
        if not isinstance(body, dict) or not isinstance(body.get("selection"), dict):
            return error("请填写核算条件并选择原文证据。")
        try:
            result = await run_in_threadpool(_run, path, code, body, reports_dir)
        except StaleSource as exc:
            return error(str(exc), 409)
        except (OSError, KeyError, json.JSONDecodeError):
            return error("原文索引不完整，请重新建档。", 409)
        except TypeError:
            return error("请检查参数类型和所选证据的格式。")
        except ValueError as exc:
            return error(str(exc), 422)
        if result is None:
            return error("报告版本已变化，请刷新后重新选择原文。", 409)
        return respond(result)
