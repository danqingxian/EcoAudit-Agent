"""规则审批台网页：挂在 MCP 服务同一端口上（http://127.0.0.1:8900/approve）。

- GET  /approve                 待审批提案、审批表单、审批记录、知识库版本历史
- POST /approve/submit          提交审批（批准 / 驳回 / 退回补充）
- POST /approve/rollback        回滚知识库版本
- POST /approve/ontology        复核绑定到图谱版本的单条本体提案
- GET  /approve/sheet/{name}    查看审批单

提交必须输入“审批口令”。口令只显示在运行 MCP 服务的控制台窗口里（每次启动随机 6 位数字；
想固定口令就设置环境变量 ECOAUDIT_APPROVAL_PIN）。智能体没有任何批准工具，也看不到控制台，
因此无法代为批准。注意：不能靠“只接受本机请求”来隔离智能体，因为 Docker Desktop 会把容器访问
host.docker.internal 的流量转成本机 127.0.0.1 发出。
"""
from __future__ import annotations

import html
import os
import re
import secrets
from pathlib import Path
from urllib.parse import quote

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from ecoaudit.evolve import approval as A
from ecoaudit.evolve import rules as R
from ecoaudit.studio import ontology_review, experience_review

TOKEN = secrets.token_urlsafe(16)          # 每次启动生成，防止其他网页跨站提交
_RANDOM_PIN = f"{secrets.randbelow(10 ** 6):06d}"


def pin() -> str:
    """审批口令：优先用环境变量 ECOAUDIT_APPROVAL_PIN，否则用本次启动随机生成的 6 位数字。"""
    return os.environ.get("ECOAUDIT_APPROVAL_PIN", "").strip() or _RANDOM_PIN


def _allowed(form) -> tuple[bool, str]:
    if form.get("token") != TOKEN:
        return False, "页面已过期（MCP 服务重启过），请刷新后重新提交。"
    if not secrets.compare_digest(str(form.get("pin", "")).strip().encode(), pin().encode()):
        return False, "审批口令不正确。口令显示在运行 MCP 服务的控制台窗口里（“规则审批台口令：……”）。"
    return True, ""


def md_to_html(md: str) -> str:
    """够用的 Markdown 渲染：标题、列表、表格、粗体、行内代码、分隔线。"""
    out, in_ul, table = [], False, []

    def inline(t: str) -> str:
        t = html.escape(t)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        return re.sub(r"`([^`]+)`", r"<code>\1</code>", t)

    def flush_table():
        nonlocal table
        if table:
            rows = [r for r in table if not re.fullmatch(r"\|?\s*:?-{3,}.*", r)]
            cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
            if not cells:
                table = []
                return
            h = "".join(f"<th>{inline(c)}</th>" for c in cells[0])
            b = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in cells[1:])
            out.append(f"<table><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table>")
            table = []

    for line in md.splitlines():
        s = line.rstrip()
        if s.startswith("|"):
            table.append(s)
            continue
        flush_table()
        if s.lstrip().startswith(("- ", "* ")):
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            depth = (len(s) - len(s.lstrip())) // 2
            style = f' style="margin-left:{depth * 20}px"' if depth else ""
            out.append(f"<li{style}>{inline(s.lstrip()[2:])}</li>")
            continue
        if in_ul:
            out.append("</ul>")
            in_ul = False
        m = re.match(r"^(#{1,4})\s+(.*)", s)
        if m:
            lv = min(len(m.group(1)) + 1, 5)
            out.append(f"<h{lv}>{inline(m.group(2))}</h{lv}>")
        elif s.strip() == "---":
            out.append("<hr>")
        elif s.strip():
            out.append(f"<p>{inline(s)}</p>")
    flush_table()
    if in_ul:
        out.append("</ul>")
    return "\n".join(out)


def _css() -> str:
    from ecoaudit.studio.pages import css
    return css() + AP_CSS


AP_CSS = """
.ap{padding-top:24px;padding-bottom:56px;display:grid;gap:20px}
.ap section{border:1px solid var(--line);border-radius:12px;padding:20px 22px;overflow:auto}
.ap summary{cursor:pointer;font-size:15px;padding:8px 0}
.ap input{accent-color:var(--blue)}
.ap .opt:has(:disabled){color:var(--ink3)}
.ap h2{font-size:20px;margin:0 0 14px}
.ap h3{font-size:16px;margin:18px 0 8px;display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.ap h4,.ap h5{font-size:15px;margin:14px 0 6px}
.ap table{border-collapse:collapse;width:100%;margin:8px 0;font-size:13.5px}
.ap th,.ap td{border-bottom:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}
.ap th{color:var(--ink3);font-weight:600;font-size:13px}
.ap code{background:var(--panel2);padding:1px 5px;border-radius:4px;font:12px var(--mono);overflow-wrap:anywhere}
.ap ul{padding-left:20px}
.card{border:1px solid var(--line);border-radius:10px;padding:4px 18px;margin:10px 0;max-height:440px;overflow:auto;background:var(--panel)}
form.approve{border:1px solid var(--line2);border-radius:10px;padding:16px 18px;margin-top:12px;display:grid;gap:2px}
form.approve label{display:block;margin:10px 0 4px;font-weight:600;font-size:14px}
form.approve input[type=text],form.approve input[type=password],form.approve textarea,form.approve select{width:100%;padding:9px 11px;border:1px solid var(--line2);border-radius:7px;font-size:15px;background:var(--bg)}
form.approve .opt{font-weight:400;display:inline-flex;gap:6px;align-items:center;margin-right:20px}
form.approve button{justify-self:start;margin-top:14px;height:40px;padding:0 22px;border-radius:7px;border:0;background:var(--blue);color:#fff;font-weight:600;cursor:pointer}
.tag{display:inline-flex;padding:1px 9px;border-radius:999px;font-size:12px;font-weight:600;color:var(--c,var(--blue));background:var(--cb,var(--bluebg))}
.warn{--c:var(--amber);--cb:var(--amberbg)}
.msg{padding:12px 16px;border-radius:10px;color:var(--c);background:var(--cb);font-weight:500}
.note{font-size:13px;color:var(--ink3);font-weight:400}
"""
CSS = AP_CSS


def _tag(status: str) -> str:
    cls = {"approved": "ok", "partially_approved": "ok", "closed": "ok", "pending": "warn", "returned": "warn",
           "rejected": "bad", "rolled_back": "bad", "needs_evidence": "warn"}.get(status, "")
    return f'<span class="tag {cls}">{html.escape(A.STATUS_CN.get(status, status))}</span>'


def render(request: Request, msg: str = "", ok: bool = True, out_dir: Path | None = None) -> str:
    pin_field = ('<label>审批口令（见运行 MCP 服务的控制台窗口）</label>'
                 '<input type="password" name="pin" inputmode="numeric" autocomplete="off" required>')
    parts = [_shell_top(),
             f"<section class='head' style='padding-bottom:22px'><div class='wrap' style='grid-template-columns:minmax(0,1fr)'><div>"
             f"<div class='crumb'><a href='/'>报告</a> / <a href='/evolve'>规则验证</a> / 审批记录</div><h1>规则审批与回扫记录</h1>"
             f"<div class='sub num'><span>当前知识库 <b>{html.escape(R.current_version())}</b></span><span>生效规则 <b>{len(R.active_rules())}</b> 条</span>"
             f"<span>候选规则通过验证后，由复核人员核对依据并签署意见。</span></div></div></div></section>"
             "<main class='wrap ap'>"]
    if msg:
        parts.append(f'<div class="msg {"ok" if ok else "bad"}">{html.escape(msg)}</div>')
    if out_dir is None:
        out_dir = Path(os.environ.get("ECOAUDIT_OUT", Path(__file__).resolve().parents[1] / "out"))
    parts.append(ontology_review.render_review(out_dir, TOKEN, pin_field))
    parts.append(experience_review.render(out_dir, TOKEN, pin_field))
    proposals = A.list_proposals()
    pend = [p for p in proposals if p["status"] in ("pending", "partially_approved")]
    parts.append("<section><h2>待审批提案</h2>")
    if not pend:
        parts.append('<p class="note">暂无待审批的规则。可在<a href="/evolve">规则验证</a>中查看各项依据。</p>')
    for p in pend:
        pid = html.escape(p["proposal_id"])
        eligible = any(r["verdict"] == "可提交审批" and not r.get("approved") for r in p["rules"])
        rules = "".join(
            f'<label class="opt"><input type="checkbox" name="rule_ids" value="{html.escape(r["rule_id"])}"'
            f'{" disabled" if r["verdict"] != "可提交审批" or r.get("approved") else ""}> '
            f'{html.escape(r["rule_id"])}（{html.escape(r["verdict"])}{"，已批准" if r.get("approved") else ""}）</label>'
            for r in p["rules"])
        parts.append(
            f"<h3>{pid}　{_tag(p['status'])}　<span class='note'>提出时间 {p['created_at']}，提出时版本 {p['kg_version_at_proposal']}</span></h3>"
            f"<div class='card'>{md_to_html(p['card_markdown'])}</div>"
            f"<form class='approve' method='post' action='/approve/submit'>"
            f"<input type='hidden' name='token' value='{TOKEN}'><input type='hidden' name='proposal_id' value='{pid}'>"
            f"<label>审批结论</label>"
            f"<label class='opt'><input type='radio' name='decision' value='approve'{' disabled' if not eligible else ''}> 批准所选规则</label>"
            f"<label class='opt'><input type='radio' name='decision' value='return' required> 退回补充</label>"
            f"<span class='opt'><input type='radio' name='decision' value='reject'> 驳回</span>"
            f"<label>选择批准的规则。待补证和已批准的条目不可选。</label>{rules}"
            f"<label>审批人</label><input type='text' name='approver' placeholder='姓名' required>"
            f"<label>审批意见（驳回、退回补充时必填）</label><textarea name='opinion' rows='3'></textarea>"
            f"{pin_field}<button type='submit'>提交审批</button></form>")
    parts.append("</section>")
    withheld = [p for p in proposals if p["status"] in ("needs_evidence", "returned")]
    if withheld:
        parts.append("<section><h2>待补充证据</h2><p class='note'>请补充原报告或适用的对照样本，重新验证后再提交审批。</p>")
        for p in withheld:
            parts.append(f"<details><summary>{html.escape(p['proposal_id'])}　{_tag(p['status'])}</summary>"
                         f"<div class='card'>{md_to_html(p['card_markdown'])}</div></details>")
        parts.append("</section>")
    recs = list(reversed(A.records()))
    parts.append("<section><h2>审批记录</h2>")
    if recs:
        parts.append("<table><thead><tr><th>时间</th><th>编号</th><th>结论</th><th>规则</th><th>审批人</th><th>意见</th>"
                     "<th>版本</th><th>回扫命中</th><th>审批单</th></tr></thead><tbody>")
        for r in recs:
            sheet = Path(r["sheet"]).name if r.get("sheet") else ""
            hits = "、".join(sorted({h["report"] for h in (r.get("backscan_hits") or [])})) or ("—" if r.get("backscan_hits") is None else "无")
            parts.append(f"<tr><td>{r['at']}</td><td>{html.escape(r['record_id'])}</td><td>{r['decision_cn']}</td>"
                         f"<td>{html.escape('、'.join(r['rules']))}</td><td>{html.escape(r['approver'])}</td><td>{html.escape(r['opinion'])}</td>"
                         f"<td>{A._ver(r)}</td><td>{html.escape(hits)}</td>"
                         + (f"<td><a href='/approve/sheet/{html.escape(sheet)}'>查看</a></td>" if sheet else "<td></td>") + "</tr>")
        parts.append("</tbody></table>")
    else:
        parts.append('<p class="note">暂无审批记录。</p>')
    parts.append("</section>")
    log = R._version_log() if hasattr(R, "_version_log") else []
    snaps = sorted(p.name for p in R.SNAP_DIR.glob("KG_v*")) if R.SNAP_DIR.exists() else []
    parts.append("<section><h2>知识库版本</h2>")
    if log:
        parts.append("<table><thead><tr><th>时间</th><th>变更</th><th>版本</th><th>操作人</th><th>依据</th></tr></thead><tbody>")
        for e in reversed(log):
            parts.append(f"<tr><td>{e.get('at', '')}</td><td>{html.escape(e.get('change', ''))}</td><td>{e.get('from', '')} → {e.get('to', '')}</td>"
                         f"<td>{html.escape(e.get('by', ''))}</td><td>{html.escape(e.get('quote', ''))}</td></tr>")
        parts.append("</tbody></table>")
    if snaps:
        opts = "".join(f"<option>{s}</option>" for s in snaps)
        parts.append(f"<form class='approve' method='post' action='/approve/rollback'><input type='hidden' name='token' value='{TOKEN}'>"
                     f"<label>回滚到版本</label><select name='version'>{opts}</select>"
                     f"<label>操作人</label><input type='text' name='operator' required>"
                     f"<label>回滚原因</label><input type='text' name='reason' required placeholder='说明适用范围或证据存在的问题'>"
                     f"{pin_field}<button type='submit'>回滚</button></form>")
    else:
        parts.append('<p class="note">尚无版本快照（首次批准规则时会自动为当前版本建立快照）。</p>')
    parts.append("</section></main>")
    return (f"<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>规则审批台 · 环评智核</title><style>{_css()}</style></head><body>{''.join(parts)}</body></html>")


def _shell_top() -> str:
    from ecoaudit.studio.pages import topbar
    return topbar({"home": "/", "evolve": "/evolve", "approve": "/approve", "upload": "/upload"}, "approve", R.current_version())


def register(mcp, out_dir: Path, backscan):
    ontology_review.register(mcp, out_dir, _allowed)
    experience_review.register(mcp, out_dir, _allowed)

    @mcp.custom_route("/approve", methods=["GET"])
    async def page(request: Request):
        msg = request.query_params.get("msg", "")
        body = await run_in_threadpool(render, request, msg, request.query_params.get("ok", "1") == "1", out_dir)
        return HTMLResponse(body, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/approve/submit", methods=["POST"])
    async def submit(request: Request):
        form = await request.form()
        ok, why = _allowed(form)
        if not ok:
            return HTMLResponse(render(request, why, False, out_dir), status_code=403)
        try:
            rec = A.decide(str(form.get("proposal_id", "")), str(form.get("decision", "")), str(form.get("approver", "")),
                           str(form.get("opinion", "")), [str(x) for x in form.getlist("rule_ids")],
                           backscan, out_dir)
        except Exception as e:  # noqa: BLE001
            return HTMLResponse(render(request, f"未提交：{e}", False, out_dir), status_code=400)
        hits = rec.get("backscan_hits")
        tail = f"，回扫命中 {len(hits)} 处" if hits is not None else ""
        msg = f"已{rec['decision_cn']}（{rec['record_id']}），知识库版本 {A._ver(rec)}{tail}。可回到 Nexent 让智能体查询审批结果。"
        return RedirectResponse(f"/approve?msg={quote(msg)}", status_code=303)

    @mcp.custom_route("/approve/rollback", methods=["POST"])
    async def rollback(request: Request):
        form = await request.form()
        ok, why = _allowed(form)
        if not ok:
            return HTMLResponse(render(request, why, False, out_dir), status_code=403)
        try:
            rec = A.rollback(str(form.get("version", "")), str(form.get("operator", "")), str(form.get("reason", "")))
        except Exception as e:  # noqa: BLE001
            return HTMLResponse(render(request, f"未回滚：{e}", False, out_dir), status_code=400)
        return RedirectResponse("/approve?msg=" + quote(f"已回滚：{rec['kg_from']} → {rec['kg_to']}（{rec['record_id']}）"), status_code=303)

    @mcp.custom_route("/approve/sheet/{name}", methods=["GET"])
    async def sheet(request: Request):
        name = Path(request.path_params["name"]).name
        p = Path(out_dir) / "approvals" / name
        if not p.exists() or not name.endswith("_审批单.md"):
            return HTMLResponse("找不到审批单", status_code=404)
        body = md_to_html(p.read_text(encoding="utf-8"))
        return HTMLResponse(f"<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{html.escape(name)}</title>"
                            f"<style>{_css()}</style></head><body>{_shell_top()}<main class='wrap ap'><section>{body}"
                            f"<p class='note'><a href='/approve'>返回审批台</a>　·　可用浏览器“打印”另存为 PDF</p></section></main></body></html>")
