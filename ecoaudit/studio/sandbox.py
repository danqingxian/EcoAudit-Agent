"""Read-only scenario comparison. Calculation and provenance stay on the server."""
from __future__ import annotations

from html import escape
from pathlib import Path
import re
from urllib.parse import urlencode

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

from ecoaudit.studio import pages

CASES = {"demo": "活性炭 · 基准案例", "huainan": "淮南 · 漆雾平衡", "dahua": "大华 · 多排口"}
MODES = {"base": "现有设备", "upgrade": "设备升级"}
PERMISSION = {"LOCKED": "锁定", "CORRIGIBLE": "可勘误", "TUNABLE": "可调整", "DERIVED": "派生"}
STATUS = {"feasible": "存在可行方案", "infeasible": "约束内无解", "unknown": "待补证或复核",
          "report_only": "仅有报告勘误建议"}
TEST = {"consistent": "通过", "conflict": "冲突", "unknown": "待核", "not_applicable": "不适用"}
GATES = {"version": "原件与版本", "quote": "引文与单位", "scope": "设施与口径",
         "calculation": "独立复算", "standard": "条款适用性"}


def _h(value):
    if value is None or value == "":
        return "—"
    if isinstance(value, float):
        return f"{value:,.10f}".rstrip("0").rstrip(".")
    return escape(str(value))


def _list(items, cls=""):
    return (f'<ul class="{cls}">' + "".join(f"<li>{_h(x)}</li>" for x in items) + "</ul>") if items else ""


def _table(headers, rows, cls=""):
    if not rows:
        return '<p class="muted">无对应记录</p>'
    head = "".join(f'<th scope="col">{c}</th>' for c in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return (f'<div class="scroll" tabindex="0"><table class="{cls}"><thead><tr>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def _place(row):
    table = row.get("table")
    if table is not None and table != "" and not str(table).startswith("表"):
        table = f"表 {table}"
    return " · ".join(_h(v) for v in (row.get("document"), row.get("chapter"),
                                      f'第 {row["page"]} 页' if row.get("page") is not None else None,
                                      table) if v) or "未定位原件"


def _edits(rows):
    if not rows:
        return '<p class="muted">暂无联动修改。</p>'
    body = []
    for row in rows:
        anchor = f'<code>{_h(row.get("asset_id"))}</code>' if row.get("asset_id") else "模拟指标"
        before = _h(row.get("old_value"))
        if row.get("old_value") is None and row.get("original_estimate") is not None:
            before = "未填报<small>基线估算 " + _h(row["original_estimate"]) + "</small>"
        support = row.get("support") or {}
        reason = _h(support.get("reason") or row.get("formula") or "工程调整")
        if support.get("asset_ids"):
            reason += "<small>补证 " + _h("、".join(support["asset_ids"])) + "</small>"
        body.append((_h(row.get("label") or row["variable"]) + f'<small>{_h(row.get("unit"))}</small>',
                     f'{_place(row)}<small>{anchor}</small>', before,
                     f'<strong>{_h(row.get("new_value"))}</strong>', reason))
    return _table(("指标", "章节 / 页码 / 表号 / Asset_ID", "原填报值", "联动值", "依据"), body, "edits")


def _compare(data, plan):
    original, physical = data["original"], data["physical"]
    rows = []
    for k, v in data["variables"].items():
        label = _h(v.get("label") or k)
        role = _h(PERMISSION.get(v["permission"], v["permission"]))
        values = [frame.get("values", {}).get(k) for frame in (original, physical, plan)]
        assumption = values[0] is not None and not v.get("anchors") and not v.get("var")
        cells = ["—<small>场景输入，非原件</small>" if assumption else _h(values[0])]
        for x in values[1:]:
            cells.append(f'<strong>{_h(x)}</strong>' if x is not None and x != values[0] else _h(x))
        rows.append((f'{label}<small>{_h(k)} · {role} · {_h(v.get("unit"))}</small>', *cells))
    feasible = physical.get("physical_feasible")
    phys = "物理约束通过" if feasible else "物理约束未通过"
    if physical.get("projected"):
        phys = "最接近原值的可行工况"
    fix = ("独立复核通过" if plan.get("verified") else "待复核") if plan else "无可展示方案"
    return _table(("指标 / 权限 / 单位", "原始填报态<small>保留原件</small>",
                   f"物理可实现态<small>{phys}</small>", f"合规修复态<small>{fix}</small>"), rows, "compare")


def _gate(gate):
    if not gate:
        return '<p class="notice">本方案尚无五重门禁核验记录。</p>'
    chips = []
    for name, label in GATES.items():
        state = gate.get("checks", {}).get(name)
        if isinstance(state, dict):
            state = state.get("passed")
        mark = {True: "✓", False: "×"}.get(state, "·")
        css = "pass" if state is True else "fail" if state is False else ""
        chips.append(f'<span class="{css}">{mark} {label}</span>')
    result = "通过" if gate.get("passed") else "待复核"
    return (f'<div class="gates"><b>五重门禁 · {result}</b>' + "".join(chips) + "</div>"
            + _list(gate.get("errors"), "problem"))


def _checks(*states):
    # A missing result is distinct from a failing check. Keep every stage next to the same rule.
    rows = {}
    for i, frame in enumerate(states):
        for row in frame.get("checks", []):
            key = (row["id"], row.get("phase"))
            if key not in rows:
                name = _h(row.get("label") or row["id"])
                phase = {"physical": "物理", "compliance": "修复", "advisory": "参考"}.get(key[1], "核查")
                rows[key] = [f'{name}<small>{phase} · {_h(row.get("formula") or row["id"])}</small>',
                             "—", "—", "—"]
            status = row.get("status")
            css = "pass" if status == "consistent" else "fail" if status == "conflict" else ""
            detail = ""
            if "lhs" in row:
                op = {"ge": "≥", "le": "≤", "eq": "=", "lt": "&lt;", "gt": "&gt;"}.get(row.get("op"), " / ")
                detail = f'{_h(row["lhs"])} {op} {_h(row.get("rhs"))}'
            elif "value" in row:
                detail = f'{_h(row["value"])} · [{_h(row.get("minimum"))}, {_h(row.get("maximum"))}]'
            elif row.get("reason"):
                detail = _h(row["reason"])
            rows[key][i+1] = f'<span class="{css}">{TEST.get(status, "待核")}</span><small>{detail}</small>'
    return _table(("约束 / 公式", "原始填报态", "物理态", "修复态"), list(rows.values()), "compare")


def _view(data, plan, gate):
    res = ""
    if plan:
        labels = {"fixed": "固定变更成本 · 元", "adjustment": "归一化调整幅度",
                  "operation": "年运行增量 · 元", "disposal": "年危废处置增量 · 元"}
        costs = {k: _h(plan["objectives"].get(k)) for k in labels}
        for k in ("operation", "disposal"):
            if "cost_inputs" in data and k not in data["cost_inputs"]:
                costs[k] = "未计入"
        res += '<div class="cost">' + "".join(
            f'<div>{label}<b>{costs[k]}</b></div>' for k, label in labels.items()) + "</div>"
        if not plan.get("physical_effect"):
            res += '<p class="muted">所选参数无需调整。仅展示已纳入核查的约束。</p>'
    res += _gate(gate) + _compare(data, plan)
    res += '<details><summary>逐项约束与独立复算</summary>' + _checks(data["original"], data["physical"], plan) + "</details>"
    physical, repaired = data["physical"].get("blast_radius", []), plan.get("blast_radius", [])
    res += '<h2>全书级联修改清单</h2><p class="muted">逐处对照原填报值。模拟指标不回写原件。</p>'
    res += f'<details open><summary>物理态复算 · {len(physical)} 处</summary>{_edits(physical)}</details>'
    res += f'<details open><summary>修复态联动 · {len(repaired)} 处</summary>{_edits(repaired)}</details>'
    return res


def _sources(data):
    corrections = data.get("corrections", [])
    title = f'<h2>报告副本勘误 · {len(corrections)} 项</h2>'
    if corrections:
        title += '<p class="notice">仅供复核原件，勘误不改变实际治理能力。</p>'
        for i, row in enumerate(corrections, 1):
            title += (f'<details open><summary>勘误建议 {i}</summary>'
                      + _edits(row.get("blast_radius", [])) + "</details>")
    else:
        title += '<p class="muted">当前没有满足补证条件的勘误方案。</p>'
    refs = data.get("references", [])
    title += f'<h2 id="sources">原件证据 · {len(refs)} 条</h2>'
    for r in refs:
        title += (f'<details><summary>{_place(r)}　<code>{_h(r["asset_id"])}</code></summary>'
                  f'<blockquote>{_h(r.get("quote"))}</blockquote>'
                  f'<small>SHA-256　{_h(r.get("sha256"))}</small></details>')
    return title


def _diagnostic(data):
    diag = data.get("diagnosis") or {}
    if diag.get("conflict"):
        vals = " / ".join(_h(x) for x in diag.get("values", []))
        evidence = "、".join(_h(x) for x in diag.get("evidence", []))
        return (f'<p class="notice">原件差异　{_h(diag["conflict"])}　{vals}'
                f'<small>{evidence}</small></p>')
    causes = [r.get("desc") for r in diag.get("root_causes", []) if r.get("desc")]
    if causes:
        return ('<details><summary>诊断候选 · 待补证，原值保持锁定</summary>'
                + _list(causes) + "</details>")
    return ""


def render_sandbox(data: dict) -> str:
    """Render precomputed plans without interpolating any input in executable JS."""
    case, mode = data["case"], data["mode"]
    snapshot = data.get("snapshot_version")
    params = dict(case=case, mode=mode)
    if snapshot:
        params["version"] = snapshot
    api = escape("/api/sandbox?" + urlencode(params))
    top = pages.topbar({"home": "/", "lifecycle": "/lifecycle", "approve": "/approve", "sandbox": "/sandbox"},
                       "sandbox")
    tabs = "".join(f'<a {"aria-current=page" if k == case else ""} href="/sandbox?case={k}">{label}</a>'
                   for k, label in CASES.items())
    switch = ""
    if case == "demo":
        for k, label in MODES.items():
            href = escape("/sandbox?" + urlencode({**params, "mode": k}))
            switch += f'<a {"aria-current=page" if k == mode else ""} href="{href}">{label}</a>'
    search, plans = data.get("search", {}), data.get("pareto", [])
    count = len(plans)
    status = STATUS.get(data["status"], "待核")
    selector = options = views = ""
    default = (data.get("repair") or {}).get("id")
    for i, p in enumerate(plans or [{}]):
        active = p.get("id") == default or not default and i == 0
        desc = [f'{_h(v.get("label", key))} {_h(p["values"][key])} {_h(v.get("unit"))}'
                for key, v in data["variables"].items() if p and v["permission"] == "TUNABLE"]
        if p:
            text = f'方案 {i+1:02d}　' + " · ".join(desc)
            options += f'<option value="{i}" {"selected" if active else ""}>{text}</option>'
        views += (f'<section data-plan="{i}" {"" if active else "hidden"}>'
                  + _view(data, p, data.get("gate")) + "</section>")
    if options:
        selector = f'<label>选择方案 <select id="choose">{options}</select></label>'
    version = (f'<small class="digest">图谱版本 <code>{_h(snapshot)}</code></small>'
               if snapshot else '<small>未指定图谱快照</small>')
    errs = _list(data.get("errors"), "problem")
    limits = [*data.get("assumptions", []), *data.get("limitations", [])]
    unbound = data.get("scope", {}).get("unbound", [])
    if unbound:
        limits.append("未纳入核算的约束　" + "、".join(unbound))
    scope = '<details><summary>假设与核查范围</summary>' + _list(limits) + "</details>"
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>环评智核 · 反事实修复沙盘</title><style>{pages.css()}{_CSS}</style></head>
<body>{top}<main class="wrap sandbox">
<div class="case-row"><h1>反事实修复沙盘</h1><a class="btn" href="{api}">查看 JSON ↗</a></div>
<nav aria-label="案例">{tabs}</nav>
<div class="case-row"><b>{_h(data["project"])}</b><nav aria-label="设备条件">{switch}</nav></div>
{version}<p class="muted">仅供条件推演。门禁复核来源和计算，不作法定合规裁决。<a href="#sources">查阅原件 ↓</a></p>
{_diagnostic(data)}{scope}{errs}
<div class="case-row"><h2>{status}</h2>{selector}</div>
<p class="muted">已检索 {_h(search.get("evaluated"))} / {_h(search.get("combinations"))} 组　·　
工程可行 {_h(search.get("feasible"))} 组　·　Pareto 候选 {count} 组</p>
<div aria-live="polite">{views}</div>{_sources(data)}</main>
<script>
const pick = document.getElementById("choose");
if (pick) {{
  function display() {{
    document.querySelectorAll("[data-plan]").forEach(node => node.hidden = node.dataset.plan !== pick.value);
  }}
  pick.addEventListener("change", display);
  display();
}}
</script></body></html>"""


_CSS = """
.sandbox{padding-top:32px;padding-bottom:84px;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.sandbox .case-row,.sandbox nav,.gates{display:flex;align-items:center;flex-wrap:wrap;gap:8px 16px}
.sandbox .case-row{justify-content:space-between;margin:22px 0 8px}
.sandbox .case-row:first-child,.sandbox h2{margin:0}
.sandbox h2{font-size:22px}
.sandbox>h2,.sandbox section h2{margin:34px 0 8px}
.sandbox nav{gap:4px}
.sandbox>nav{margin:22px 0 16px;border-bottom:1px solid var(--line);padding-bottom:12px}
.sandbox nav a,.gates span{font-size:14px;color:var(--ink2);padding:6px 12px;border-radius:6px}
.sandbox nav a[aria-current],.sandbox nav a:hover,.gates .pass{color:var(--blue);background:var(--bluebg);text-decoration:none}
.sandbox nav a[aria-current]{font-weight:600}
.sandbox select{padding:7px 12px;max-width:100%;color:var(--ink);background:var(--bg);border:1px solid var(--line2);border-radius:6px}
.sandbox label{font-size:14px;max-width:min(100%,700px)}
.sandbox small,.muted{color:var(--ink3);font-size:13px;line-height:1.6}
.sandbox small{display:block;font-weight:400}
.sandbox code{font-family:var(--mono);font-size:13px}
.sandbox p{margin:8px 0 16px}
.sandbox .cost{display:grid;grid-template-columns:repeat(4,1fr);background:var(--panel);border-radius:10px;padding:18px 0;margin:14px 0}
.cost div{padding:0 20px;font-size:13px;color:var(--ink2);border-left:1px solid var(--line2)}
.cost div:first-child{border:0}
.cost b{display:block;font-size:24px;color:var(--ink);font-weight:600;letter-spacing:-.02em}
.gates{gap:6px;margin:14px 0 18px;font-size:14px}
.gates b{margin-right:8px}
.gates span{font-size:13px;padding:4px 9px;background:var(--panel)}
.sandbox .pass,.sandbox strong{color:var(--blue)}
.sandbox .fail,.problem{color:var(--red);background:var(--redbg)}
.problem,.notice{border-radius:7px;font-size:14px;padding:12px 28px}
.notice{background:var(--amberbg);color:var(--amber);border-left-color:var(--amber)}
.sandbox .scroll{overflow:auto;border-radius:9px;border:1px solid var(--line);margin:12px 0}
.sandbox table{width:100%;border-collapse:separate;border-spacing:0;font-size:14px;text-align:left;min-width:680px}
.sandbox th,.sandbox td{padding:11px 16px;vertical-align:middle}
.sandbox td{border-top:1px solid var(--line)}
.sandbox th{background:var(--panel);color:var(--ink2)}
.sandbox .compare{table-layout:fixed}
.compare th:first-child,.compare td:first-child{width:31%;position:sticky;left:0;background:var(--bg);box-shadow:1px 0 var(--line)}
.compare th:first-child{background:var(--panel)}
.compare td:not(:first-child),.compare th:not(:first-child){text-align:right}
.compare th:last-child{background:var(--bluebg);color:var(--blue)}
.sandbox tr:hover td{background:var(--panel)}
.sandbox .edits{min-width:840px}
.edits td:nth-child(2){width:32%}
.edits td:last-child{width:25%}
.sandbox details{border-top:1px solid var(--line);padding:11px 0;font-size:14px}
.sandbox summary{cursor:pointer;font-weight:600;color:var(--ink2)}
.sandbox blockquote{margin:12px 0;padding:12px 20px;border-left:3px solid var(--blue);background:var(--panel);white-space:pre-wrap}
.sandbox #sources{scroll-margin-top:80px}
@media(max-width:760px){
.sandbox .cost{grid-template-columns:repeat(2,1fr);gap:16px 0}
.cost div{padding:0 12px}.cost div:nth-child(3){border:0}
.sandbox .cost b{font-size:19px}
.sandbox nav a{font-size:13px;padding:5px 7px}
.sandbox th,.sandbox td{padding:9px 12px}
.sandbox .compare{min-width:580px}
.sandbox .compare th:first-child,.sandbox .compare td:first-child{width:25%}
}
"""


def register(mcp, out_dir: Path, reports_dir: Path):
    headers = {"Cache-Control": "no-store"}

    async def load(request: Request, api: bool):
        from ecoaudit.reason.sandbox_cases import load_case

        params = request.query_params
        case, mode = params.get("case", "demo"), params.get("mode", "base")
        version = params.get("version") or None
        if (any(k not in {"case", "mode", "version"} or len(params.getlist(k)) != 1 for k in params)
                or case not in CASES or mode not in MODES or (case != "demo" and mode != "base")
                or (version and not re.fullmatch("[a-f0-9]{64}", version))):
            result, status = {"error": "请核对案例、设备条件及图谱版本。"}, 400
        else:
            try:
                result = await run_in_threadpool(load_case, out_dir, reports_dir, case, mode, version)
                status = 200
            except FileNotFoundError:
                result, status = {"error": "原件、索引或图谱快照不存在。"}, 404
            except (OSError, KeyError, ValueError, TypeError, ArithmeticError):
                result, status = {"error": "原件、图谱版本或工程参数无法核验，请复核后重试。"}, 409
        if api:
            return JSONResponse(result, status_code=status, headers=headers)
        html = render_sandbox(result) if status == 200 else _h(result["error"])
        return HTMLResponse(html, status_code=status, headers=headers)

    @mcp.custom_route("/sandbox", methods=["GET"])
    async def sandbox(request: Request):
        return await load(request, False)

    @mcp.custom_route("/api/sandbox", methods=["GET"])
    async def sandbox_data(request: Request):
        return await load(request, True)
