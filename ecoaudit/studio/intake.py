"""Append-only, task-private intake. Never register uploads in the shared demo catalogue."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import logging
from pathlib import Path
import re
import secrets
import subprocess
from threading import Lock, Thread

from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, HTMLResponse, JSONResponse

from ecoaudit.intake import analyse, review, checklist_digest
from ecoaudit.review_pipeline import build_reviews
from ecoaudit.llm import get_llm
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.loader import fingerprint, read_report
from ecoaudit.parser.scanned_intake import scan as _ocr
from ecoaudit.parser.semantic_cells import enrich
from ecoaudit.scope import DocumentScope
from ecoaudit.studio.intake_package import DOCUMENT_SUFFIXES, MIB, unpack

LOG = logging.getLogger(__name__)
COOKIE = "eco_intake"
HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
}
# PDFium is not thread safe. Serialize document parsing even for different tasks.
_PARSE = Lock()


def _dump(path, data):
    tmp = path.with_suffix(".pending")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf8")
    if path.exists():
        raise FileExistsError("历史版本不可覆盖")
    tmp.rename(path)


def _read(path):
    return json.loads(path.read_text(encoding="utf8"))


def _parse(path, code, model, vision, trial=None, *, experience=None):
    with _PARSE:
        idx, _, routing = read_report(path, code, uploaded=True)
        warnings = _ocr(idx, path) if path.suffix == ".pdf" else []
        warnings.extend(routing.get("notes", []))
        doc = analyse(idx)
        if "sheets" in routing:
            doc["sheets"] = routing["sheets"]
        if trial is not None and idx.assets:
            from ecoaudit.parser.table_learning import discover

            info = discover(idx, path, doc, preview=trial[0], expected=trial[1])
            doc["trial_version"] = trial[1]
            warnings.append(
                f"试用表头词表 {trial[1][:10]}，匹配 {info['rows']} 行。仅用本企业原件核算，未发布到正式库。"
            )
        client = None
        if model and idx.assets:
            if model == "nexent":
                from scripts.park_reader import reader

                try:
                    client = reader()
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    client = None
                doc["reader"] = "Nexent 文字辅助" if client else "本地解析"
                vision = False
            else:
                client = get_llm(True)
            if client is None:
                warnings.append("未配置辅助读表模型，保留本地解析结果。")
            else:
                enrich(idx, path, client, doc, vision=vision and path.suffix == ".pdf")
                if model == "nexent" and trial is None:
                    from ecoaudit.parser.table_learning import discover

                    extra = discover(idx, path, doc, client)
                    doc["model_calls"] += extra["calls"]
                    if extra["errors"]:
                        doc["warnings"].append("部分表格未取得列名映射，仍保留逐格核查结果。")
        if idx.assets:
            from ecoaudit.parser.evidence_grid import restore
            from ecoaudit.parser.relation_reader import discover as discover_relations

            doc["structure"] = restore(idx, path)
            info = discover_relations(idx, doc, client if model == "nexent" else None, experience=experience)
            doc["model_calls"] = doc.get("model_calls", 0) + info["calls"]
            gaps = doc["structure"]["recovery"].get("unrecognized_pages", [])
            if gaps:
                warnings.append(f"另有 {len(gaps)} 页图像或疑似表格未恢复为物理格，请按页复核。")
            if experience is not None:
                count = list(info["decisions"].values()).count("knowledge")
                if doc.get("experience_release"):
                    warnings.append(f"已批准表格经验 {doc['experience_release'][:12]} 匹配 {count} 组，数字全部取自本次原件。")
                else:
                    warnings.append(f"本机试用经验匹配 {count} 组，均用当前原件重新取值，未发布至正式库。")
            if info["unresolved"]:
                warnings.append(f"另有 {info['unresolved']} 组数据尚未确认可比范围，未据此计算。")
    doc["warnings"].extend(warnings)
    return doc, idx


def differences(old, projects):
    changes = []
    for p in projects:
        earlier = [o for o in old if set(o["codes"]) & set(p["codes"])]
        label = (p["company"] or "身份待确认") + " · " + (p["project"] or "项目待确认")
        if not earlier:
            changes.append(label + "，本次新增。")
            continue
        before = {t for o in earlier for t in o["findings"]}
        after = set(p["findings"])
        if after == before and len(earlier) == 1 and p["action"] == earlier[0]["action"]:
            changes.append(label + "，原判断和补证要求未变。")
        else:
            changes.extend(label + "，新增判断：" + s for s in sorted(after - before))
            changes.extend(label + "，此前意见已更新：" + s for s in sorted(before - after))
            if before & after:
                changes.append(label + f"，保留 {len(before & after)} 项判断。")
            if len(earlier) == 1 and p["action"] != earlier[0]["action"]:
                changes.append(label + "，下一步改为" + p["action"])
    return changes


class Task:
    """The server resolves a task from an opaque cookie, never from form fields."""

    def __init__(self, root, key):
        if not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError
        self.root = root / hashlib.sha256(key.encode()).hexdigest()
        if not self.root.is_dir():
            raise ValueError
        self.lock = self.root / "writing"

    @classmethod
    def new(cls, root):
        key = secrets.token_hex(32)
        (root / hashlib.sha256(key.encode()).hexdigest()).mkdir(parents=True)
        return cls(root, key), key

    def state(self, revision=None):
        # The writer may publish r(n+1) and release the lock while r(n) is
        # being read. Keep that poll pending so the caller reads the new file.
        was_writing = self.lock.exists()
        last = max((int(p.stem[1:]) for p in self.root.glob("r[0-9]*.json")), default=0)
        n = last if revision is None else int(revision)
        if n < 0 or n > last:
            raise ValueError
        state = (
            _read(self.root / f"r{n}.json")
            if n
            else dict(
                revision=0,
                documents=[],
                inventory=[],
                issues=[],
                projects=[],
                question="",
                answer="",
                changes=[],
                refused=[],
            )
        )
        return dict(state, busy=was_writing or self.lock.exists(), latest=last)

    def grant(self, state, codes=None):
        docs = {d["code"]: d for d in state["documents"]}
        scope = DocumentScope({c: d["sha256"] for c, d in docs.items()})
        if codes is not None:
            scope = DocumentScope({c: scope.digests[scope.require(c)] for c in codes})

        def load(code):
            digest = scope.digests[scope.require(code)]
            doc = docs[code]
            path = self.root / (code + ".json")
            if (
                fingerprint(path) != doc["index_sha256"]
                or fingerprint(self.root / (code + doc["suffix"])) != digest
            ):
                raise ValueError("原件或索引版本不符")
            return AssetIndex.from_json(path)

        return scope, load

    @contextmanager
    def writing(self):
        try:
            yield
        finally:
            self.lock.unlink(missing_ok=True)

    def process(self, files, question="", model=False, vision=False, names=None, trial=None, experience=None):
        with self.writing():
            prev = self.state()
            n = prev["revision"] + 1
            docs = list(prev["documents"])
            issues = []
            try:
                inventory = list(prev.get("inventory", []))
                batch = unpack(files, names, n, inventory)
                for number, (tmp, suffix, digest, item) in enumerate(batch, 1):
                    code = "U" + digest[:24]
                    found = next((d for d in docs if d["code"] == code), None)
                    if found:
                        if found["sha256"] != digest:
                            raise ValueError
                        item.update(status="duplicate", code=code, detail="与已存文件完全相同，未重复计入。")
                        issues.append(f"第 {number} 份文件已存在，已去重，保留原版本。")
                        continue
                    path = self.root / (code + suffix)
                    index_path = self.root / (code + ".json")
                    try:
                        if fingerprint(tmp) != digest:
                            raise ValueError
                        tmp.replace(path)
                        doc, idx = (
                            _parse(path, code, model, vision, trial)
                            if trial
                            else _parse(path, code, model, vision, experience=experience)
                            if experience is not None
                            else _parse(path, code, model, vision)
                        )
                        if idx.source_sha256 != digest:
                            raise ValueError
                        idx.to_json(index_path)
                        docs.append(dict(doc, suffix=suffix, index_sha256=fingerprint(index_path), added=n))
                        readable = any(
                            a.kind in {"TXT", "ROW", "CELL", "TBL"} and a.text.strip() for a in idx.assets
                        )
                        item.update(
                            code=code,
                            status="indexed" if readable else "unread",
                            detail="已建档" if readable else "已保存原件，未读到可用于核对的内容。",
                        )
                    except Exception:
                        item.update(status="failed", detail="未能读取，请补交清晰且未加密的原件。")
                        LOG.exception("Document parse failed at position %s", number)
                        issues.append(
                            f"第 {number} 份文件无法解析，已保留独立失败记录，请补传清晰、未加密的原件。"
                        )
                skipped = sum(
                    1
                    for row in inventory
                    if row["added"] == n and row["status"] in {"skipped", "failed", "unread"}
                )
                if skipped:
                    issues.append(f"本批有 {skipped} 项未能读取。请展开收件清单查看原因。")
                scope, loader = self.grant({"documents": docs})
                indexes = scope.indexes(loader)
                projects, refused = review(docs, indexes.__getitem__)
                build_reviews(projects, docs, indexes, self.root, prev["projects"])
                question = question or prev["question"] or "这些材料有哪些需要核实的差异，还要补什么？"
                snapshot = dict(
                    revision=n,
                    documents=docs,
                    inventory=inventory,
                    projects=projects,
                    issues=issues,
                    question=question,
                    answer=checklist_digest(projects, question),
                    answer_source="local_summary",
                    changes=differences(prev["projects"], projects),
                    refused=refused,
                    companies=len({x["company"] for x in docs if x["company"]}),
                    received=[digest for _, _, digest in files],
                )
            except Exception:
                LOG.exception("Task revision failed")
                snapshot = dict(prev, revision=n, issues=["本次核查未完成，原版本已保留。"])
            finally:
                for tmp, _, _ in files:
                    tmp.unlink(missing_ok=True)
            _dump(self.root / f"r{n}.json", snapshot)


def reply(body, status=200):
    return JSONResponse(body, status_code=status, headers=HEADERS)


def register(mcp, out_dir, *, trial=None, experience=None):
    from ecoaudit.evolve.experience import active, propose
    if trial is not None:
        from ecoaudit.parser.table_learning import validate_profile

        validate_profile(*trial)
    root = Path(out_dir) / "private-intake"

    def current(request):
        return Task(root, request.cookies.get(COOKIE, ""))

    def fresh(res):
        _, key = Task.new(root)
        res.set_cookie(COOKIE, key, httponly=True, samesite="strict", path="/", max_age=30 * 86400)
        return res

    def allowed(request):
        origin = request.headers.get("origin")
        return request.headers.get("x-intake") == "1" and (
            not origin or origin == str(request.base_url).rstrip("/")
        )

    @mcp.custom_route("/intake", methods=["GET"])
    async def intake(request):
        html = (Path(__file__).parent / "static/intake.html").read_text("utf8")
        if experience is not None:
            from ecoaudit.parser.relation_experience import validate
            validate(experience)
            note = f'<p>启用本地分组经验试用版 {experience["version"][:10]}，只复用表格结构，所有数字从本次上传的原件重新读取。</p>'
            html = html.replace('<label class="model"><input type="checkbox" id="model"', note + '<label class="model"><input type="checkbox" id="model"')
        elif not trial and (published := active(out_dir)):
            note = f'<p>使用已批准的表格结构版本 {published["snapshot"][:12]}，读数来自本次原件。</p>'
            html = html.replace('<label class="model"><input type="checkbox" id="model"', note + '<label class="model"><input type="checkbox" id="model"')
        if trial:
            html = html.replace('id="trialRow" hidden', 'id="trialRow"').replace(
                "TABLE_REVISION", trial[1][:10]
            )
        res = HTMLResponse(html, headers=HEADERS)
        try:
            current(request)
            return res
        except ValueError:
            return fresh(res)

    @mcp.custom_route("/api/intake/new", methods=["POST"])
    async def reset(request):
        if not allowed(request):
            return reply(dict(error="请从本机工作台新建任务。"), 403)
        return fresh(reply(dict(revision=0)))

    @mcp.custom_route("/api/intake", methods=["POST"])
    async def upload(request):
        if not allowed(request):
            return reply(dict(error="请从本机工作台上传。"), 403)
        try:
            task = current(request)
        except ValueError:
            return reply(dict(error="请重新打开上传页。"), 403)
        try:
            task.lock.touch(exist_ok=False)
        except FileExistsError:
            return reply(dict(error="正在核查前一批资料。"), 409)
        pending = []
        names = []
        started = False
        try:
            if int(request.headers.get("content-length", 0)) > 301 * MIB:
                raise ValueError("请分批上传，每批最多 300 MB。")
            async with request.form(max_files=12, max_fields=5) as form:
                question = str(form.get("question", "")).strip()[:500]
                model = "nexent" if form.get("model") == "nexent" else form.get("model") == "on"
                vision = model is True and form.get("vision") == "on"
                use_trial = form.get("trial") == "on"
                if use_trial and (not trial or model):
                    raise ValueError("试用词表需在服务器端锁定版本，并关闭本次辅助读表。")
                total = 0
                for file in form.getlist("files"):
                    suffix = Path(getattr(file, "filename", "") or "").suffix.lower()
                    if suffix not in DOCUMENT_SUFFIXES and suffix != ".zip":
                        raise ValueError("请选择 ZIP、PDF、DOCX、XLSX、TXT、HTML、JPG 或 PNG。")
                    names.append(Path(file.filename.replace("\\", "/")).name[:255])
                    tmp = task.root / (secrets.token_hex(12) + ".part")
                    pending.append((tmp, suffix, None))
                    h = hashlib.sha256()
                    with tmp.open("xb") as dest:
                        while data := await file.read(MIB):
                            if not dest.tell() and data.startswith(b"%PDF-") != (suffix == ".pdf"):
                                raise ValueError("文件类型与内容不符。")
                            total += len(data)
                            if total > 300 * MIB or dest.tell() + len(data) > 100 * MIB:
                                raise ValueError("每份最多 100 MB，每批最多 300 MB。")
                            dest.write(data)
                            h.update(data)
                        if not dest.tell():
                            raise ValueError("上传文件为空。")
                    pending[-1] = (tmp, suffix, h.hexdigest())
                if not pending and not (question and task.state()["documents"]):
                    raise ValueError("请先上传报告。")
            # Capture a verified publication once per batch, including long-running uploads.
            profile = experience if trial or experience is not None else active(out_dir)
            Thread(
                target=task.process,
                args=(pending, question, model, vision, names, trial if use_trial else None, profile),
                daemon=True,
            ).start()
            started = True
            return reply(dict(busy=True), 202)
        except ValueError as e:
            return reply(dict(error=str(e)), 400)
        except Exception:
            return reply(dict(error="上传失败，请检查文件及每批 12 份的限制。"), 400)
        finally:
            if not started:
                for tmp, _, _ in pending:
                    tmp.unlink(missing_ok=True)
                task.lock.unlink(missing_ok=True)

    @mcp.custom_route("/api/intake/layout", methods=["POST"])
    async def submit_layout(request):
        if not allowed(request):
            return reply(dict(error="请从本机工作台提交。"), 403)
        try:
            task = current(request)
            data = await request.json()
            n = data["revision"]
            if not (type(n) is int and n >= 1 and not task.state(n)["busy"] and data.get("consent") is True):
                raise ValueError
            result = await run_in_threadpool(propose, out_dir, task.root / f"r{n}.json", data["code"], data["examples"])
            return reply(result, 201)
        except (ValueError, KeyError, TypeError, OSError):
            return reply(dict(error="请检查版本、原件和表头分组。已提交的分组不能重复提交。"), 400)

    @mcp.custom_route("/api/intake/ask", methods=["POST"])
    async def ask_question(request):
        if not allowed(request):
            return reply(dict(error="请从本机工作台提问。"), 403)
        try:
            task = current(request)
            data = await request.json()
            if (
                not isinstance(data, dict)
                or set(data) != {"consent", "revision", "question"}
                or data["consent"] is not True
            ):
                return reply(dict(error="仅在明确授权当前材料后，才能委托 Nexent。"), 403)
            n = data["revision"]
            q = data["question"]
            if type(n) != int or n < 1 or not isinstance(q, str) or not 1 <= len(q.strip()) <= 1500:
                raise ValueError
            snapshot = task.state(n)
            if (
                snapshot["busy"]
                or not snapshot["documents"]
                or not all(p.get("audit") for p in snapshot["projects"])
            ):
                return reply(dict(error="此版本尚未建图，请完成建档后再试。"), 409)
        except (KeyError, TypeError, ValueError, OSError):
            return reply(dict(error="请核对当前任务的版本和问题。"), 400)
        from ecoaudit.studio.review_request import ask

        try:
            return reply(await run_in_threadpool(ask, task, n, q.strip()))
        except BlockingIOError:
            return reply(dict(error="本机已有一次授权复核在进行。请稍后再试。"), 409)
        except Exception:
            return reply(
                dict(error="Nexent 未完成本次授权核查。请检查原件、专用团队和服务状态。本地清单仍可查看。"),
                503,
            )

    def read(request):
        try:
            task = current(request)
            q = request.query_params
            state = task.state(q.get("revision"))
            op = request.path_params.get("op")
            if not op:
                return reply(state)
            scope, loader = task.grant(state)
            if op == "export":
                # Refuse a stale export, even if the memoized result is still readable.
                for code in scope.codes:
                    scope.load(code, loader)
                res = reply(state)
                res.headers["Content-Disposition"] = 'attachment; filename="intake.json"'
                return res
            if op == "search":
                return reply(scope.search(q["q"], loader, codes=q.getlist("code") or None))
            if op == "cite":
                return reply(scope.cite(q["code"], q["aid"], loader))
            if op == "source":
                code = q["code"]
                scope.load(code, loader)
                suffix = next(d["suffix"] for d in state["documents"] if d["code"] == code)
                return FileResponse(
                    task.root / (code + suffix),
                    filename=code + suffix,
                    content_disposition_type="inline" if suffix == ".pdf" else "attachment",
                    headers=HEADERS,
                )
        except (KeyError, ValueError, OSError):
            pass
        return reply(dict(error="无法在当前授权任务中读取此版本或引文。"), 404)

    @mcp.custom_route("/api/intake", methods=["GET"])
    @mcp.custom_route("/api/intake/{op}", methods=["GET"])
    async def retrieve(request):
        return await run_in_threadpool(read, request)


def application(out_dir, *, trial=None, experience=None):
    """Serve the same endpoints for a private local preview or an HTTP integration test."""
    from starlette.applications import Starlette
    from starlette.routing import Route

    routes = []

    class Router:
        def custom_route(self, path, methods):
            def add(fn):
                routes.append(Route(path, fn, methods=methods))
                return fn

            return add

    register(Router(), out_dir, trial=trial, experience=experience)
    from starlette.responses import RedirectResponse

    async def home(request):
        return RedirectResponse("/intake")

    routes.extend(Route(path, home) for path in ("/", "/upload"))
    return Starlette(routes=routes)
