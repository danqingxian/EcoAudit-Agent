"""Manual review of a proposed semantic edge pinned to one graph version."""
from __future__ import annotations

from html import escape
from itertools import zip_longest
from pathlib import Path
import re

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse


# No key logging, identity lookup, external JavaScript or requests. Time starts on
# the first expansion of this one proposal and is not a controlled benchmark.
_TIMING = """
<script>
for (const item of document.querySelectorAll('#ontology details[data-pending]')) {
  const form = item.querySelector('form');
  let start = null, clicks = 0;
  item.addEventListener('toggle', () => {
    if (item.open && start === null) start = performance.now();
  });
  item.addEventListener('click', event => {
    if (event.isTrusted) clicks++;
  });
  form.addEventListener('submit', () => {
    if (form.elements.share.checked && start !== null) {
      form.elements.elapsed_ms.value = Math.round(performance.now() - start);
      form.elements.clicks.value = clicks;
    }
  });
}
</script>
"""


def _h(value):
    return escape(str(value), quote=True)


def _card(item, token, pin_field):
    pending = item["status"] == "pending"
    status = {"pending": "待复核", "approved": "已批准", "rejected": "已驳回"}.get(item["status"], "已归档")
    badge = "warn" if pending else "ok" if item["status"] == "approved" else "bad"
    rows = "".join(f"<tr><td><code>{_h(anchor)}</code></td><td>{_h(excerpt)}</td></tr>"
                   for anchor, excerpt in zip_longest(item["ids"], item["excerpts"], fillvalue="—"))
    summary = (f'<span class="tag {badge}">{status}</span>　{_h(item["project"])}　'
               f'<b>{_h(item["source"])}</b> → {_h(item["relation"])} → <b>{_h(item["target"])}</b>　'
               f'<span class="note">优先级 {float(item["priority"]):.2f}　置信分 {float(item["confidence"]):.3f}</span>')
    documents = "、".join(item.get("documents") or [item["document"]])
    proof = (f'<p>原件 <b>{_h(documents)}</b>　发现方式 {_h(item["channel"])}</p>'
             f'<p class="note">{_h(item.get("basis", ""))}</p>'
             f'<table><thead><tr><th>证据编号</th><th>原文摘录</th></tr></thead><tbody>{rows}</tbody></table>'
             f'<p class="note">提案 <code>{_h(item["id"])}</code>　当前图谱版本 <code>{_h(item["version"])}</code></p>')
    if pending:
        fields = dict(token=token, bundle=item["bundle"], version=item["version"], proposal_id=item["id"])
        hidden = "".join(f'<input type="hidden" name="{key}" value="{_h(value)}">' for key, value in fields.items())
        action = (
            '<form class="approve" method="post" action="/approve/ontology">'
            f'{hidden}<div><label class="opt"><input type="radio" name="decision" value="approve" required>'
            '批准入图</label><label class="opt"><input type="radio" name="decision" value="reject">驳回</label></div>'
            '<label>审批人<input name="actor" type="text" maxlength="100" required></label>'
            '<label>审核依据<textarea name="reason" rows="2" maxlength="2000" required></textarea></label>'
            f'{pin_field}<input type="hidden" name="elapsed_ms"><input type="hidden" name="clicks">'
            '<label class="opt"><input type="checkbox" name="share" value="yes">'
            '随本次记录保存浏览器统计的审阅耗时和点击数</label>'
            '<span class="note">从首次展开本条至提交，包含停留时间和本条内的点击。仅供流程评估。</span>'
            '<button type="submit">提交本条审核</button></form>')
    else:
        action = f'<p>审批人　{_h(item.get("actor", "—"))}　审核依据　{_h(item.get("reason", "—"))}</p>'
        if metrics := item.get("metrics"):
            action += (f'<p class="note">浏览器上报　{_h(metrics["elapsed_ms"])} 毫秒　'
                       f'{_h(metrics["clicks"])} 次点击</p>')
    return f'<details{" data-pending" if pending else ""}><summary>{summary}</summary>{proof}{action}</details>'


def _preview(out_dir):
    from ecoaudit.ontology.governance import queue_preview
    return queue_preview(out_dir, limit=150)


def render_review(out_dir: Path, token: str, pin_field: str) -> str:
    intro = ('<section id="ontology" style="overflow-wrap:anywhere"><h2>本体关系审核</h2>'
             '<p class="note">按优先级展示待审关系和已处理记录，最多 150 条。'
             '批准后生成新的项目图谱快照，原始引文保持不变。此处不发布法规规则。</p>')
    try:
        items = _preview(out_dir)
        pending = [r for r in items if r["status"] == "pending"]
        ordered = sorted(pending, key=lambda r: -float(r["priority"]))
        ordered.extend(r for r in items if r["status"] != "pending")
        body = "".join(_card(item, token, pin_field) for item in ordered)
        if not pending:
            body = "<p>当前没有待复核的本体关系。</p>" + body
    except (ValueError, KeyError, TypeError, OSError):
        # A damaged ontology snapshot cannot disable independent rule review.
        return intro + '<p class="msg bad">本体队列读取失败，请核对项目快照和原件版本。</p></section>'
    return intro + body + "</section>" + (_TIMING if pending else "")


def _decide(out_dir, bundle, version, proposal_id, **kwargs):
    from ecoaudit.ontology.governance import decide
    return decide(out_dir, bundle, version, proposal_id, **kwargs)


def _parse(form):
    fields = ("bundle", "version", "proposal_id", "decision", "actor", "reason")
    if any(len(form.getlist(k)) != 1 or not isinstance(form[k], str) or not form[k].strip() for k in fields):
        raise ValueError
    payload = {k: form[k].strip() for k in fields}
    if (any(not re.fullmatch("[a-f0-9]{64}", payload[k]) for k in ("bundle", "version"))
            or payload["decision"] not in ("approve", "reject")
            or len(payload["actor"]) > 100 or len(payload["reason"]) > 2000):
        raise ValueError
    metrics = None
    if form.get("share") == "yes" and form.get("elapsed_ms") and form.get("clicks"):
        # Untrusted client estimates never participate in the review decision.
        if all(re.fullmatch(r"[0-9]{1,10}", str(form[k])) for k in ("elapsed_ms", "clicks")):
            metrics = {k: int(form[k]) for k in ("elapsed_ms", "clicks")}
    return dict(payload, metrics=metrics)


def register(mcp, out_dir: Path, allowed):
    def problem(msg, status):
        return HTMLResponse(f'<p>{escape(msg)}</p><a href="/approve#ontology">返回并刷新本体队列</a>',
                            status_code=status, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/approve/ontology", methods=["POST"])
    async def submit(request: Request):
        form = await request.form()
        ok, why = allowed(form)
        if not ok:
            return problem(why, 403)
        try:
            payload = _parse(form)
        except ValueError:
            return problem("请核对版本、审批人、审核依据和本条结论。", 400)
        try:
            await run_in_threadpool(_decide, out_dir, **payload)
        except (KeyError, ValueError, OSError):
            return problem("未提交。请刷新后核对最新图谱版本、原件和提案状态。", 409)
        return RedirectResponse("/approve#ontology", status_code=303)
