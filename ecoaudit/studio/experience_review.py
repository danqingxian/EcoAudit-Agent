"""PIN-protected, version-pinned review of reusable table structure."""
from html import escape
from urllib.parse import quote

from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, RedirectResponse

from ecoaudit.evolve.experience import decide, store


def _form(token, pin, version, key, choices):
    buttons = "".join(f'<button type="submit" name="action" value="{value}">{label}</button>'
                      for value, label in choices)
    return f"""<form class="approve" action="/approve/layout" method="post">
        <input type="hidden" name="token" value="{escape(token)}">
        <input type="hidden" name="version" value="{escape(version)}">
        <input type="hidden" name="proposal" value="{escape(key)}">
        <label>操作人<input type="text" name="actor" required maxlength="100"></label>
        <label>依据或回滚理由<textarea name="reason" required maxlength="2000"></textarea></label>
        {pin}<div>{buttons}</div></form>"""


def render(out_dir, token, pin):
    db = store(out_dir)
    events = db.history()
    parts = ['<section id="layouts"><h2>跨企业表格结构审批</h2>',
             '<p>仅复用表格中读数与汇总的位置关系。审批和回滚只影响之后新建的档案，保留既有审核记录。</p>']
    if not events:
        return "".join(parts) + '<p>尚无候选。请从工作台的原件面板选取模型读表实例。</p></section>'
    head = events[-1]["version"]
    g = db.load(head)
    parts.append(f'<p>表格结构快照 <code>{head}</code></p>')
    labels = {"approved": "已生效", "rejected": "已驳回", "pending": "待审批"}
    for key, n in g.nodes(data=True):
        if n.get("kind") != "OntologyProposal":
            continue
        profile = n["profile"]
        title = labels[n["status"]]
        parts.append(f'<details><summary>{title} · 来源 {escape(n["code"])} · {len(n["samples"])} 组</summary>')
        for sample in n["samples"]:
            parts.append(f'<p>{escape(sample["label"])}</p><code>{escape("、".join(sample["anchors"]))}</code>')
        for plan in profile["layouts"].values():
            name = "均值" if plan["op"] == "mean" else "合计"
            parts.append(f'<p>原表中前 {len(plan["readings"])} 格为读数，第 {plan["summary"]} 格为{name}。'
                         '复用时重新核实各次编号、检测项目和统计范围。</p>')
        if n["status"] == "pending":
            parts.append(_form(token, pin, head, key, [("approve", "批准发布"), ("reject", "驳回")]))
        parts.append("</details>")
    if any(n.get("status") == "approved" for _, n in g.nodes(data=True)):
        parts.append(_form(token, pin, head, "", [("rollback", "回滚最近一次发布")]))
    names = {"propose":"提交", "approve":"发布", "reject":"驳回", "rollback":"回滚"}
    parts.append("<details><summary>查看审批和回滚记录</summary>")
    for event in reversed(events):
        action = "rollback" if event["operation"] == "rollback" else db.load(event["version"]).graph["decision"]
        parts.append(f'<p>{names[action]} · {event["version"][:12]} · {escape(event["at"])} · '
                     f'{escape(event["actor"])} · {escape(event["reason"])}</p>')
    return "".join(parts) + "</details></section>"


def register(mcp, out_dir, allowed):
    @mcp.custom_route("/approve/layout", methods=["POST"])
    async def review(request):
        form = await request.form()
        ok, why = allowed(form)
        if not ok:
            return HTMLResponse(escape(why), status_code=403)
        fields = [str(form.get(k, "")).strip() for k in ("version", "proposal", "action", "actor", "reason")]
        try:
            version = await run_in_threadpool(decide, out_dir, *fields)
        except (OSError, ValueError, KeyError, TypeError):
            return HTMLResponse("未提交。请核对原件、版本和审批信息后刷新重试。", status_code=400)
        return RedirectResponse("/approve?msg=" + quote("表格结构已更新，当前版本 " + version[:12]) + "#layouts",
                                status_code=303)
