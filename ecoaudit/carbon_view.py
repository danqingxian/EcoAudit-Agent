"""Self-contained, read-only HTML for compare_carbon results."""
from __future__ import annotations

from base64 import b64encode
from collections import Counter, defaultdict
from hashlib import sha256

from ecoaudit.equipment_view import _CSS, _ids, _link, _pdf, _text

_STATUS = {"different": "记载有差异", "same_value": "记载值相同", "insufficient": "待补证"}
_SIDES = (("eia", "环评报告"), ("acceptance", "验收报告"))


def _status(row):
    status = row.get("status")
    if not row.get("eia") or not row.get("acceptance") or status not in _STATUS:
        return "insufficient"
    return status


def _amount(value, unit, *, signed=False):
    if value is None:
        return "—"
    prefix = "+" if signed and isinstance(value, (float, int)) and value > 0 else ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return f'{prefix}{_text(value)} <small>{_text(unit or "单位待核")}</small>'


def _normalized(record):
    if record.get("months") is not None:
        return _amount(record["months"], "个月")
    return _amount(record.get("value"), record.get("unit"))


def _page(record):
    page = record.get("page")
    return f"第 {page} 页" if type(page) is int and page > 0 else "页码待核"


def _cell(record, others, label):
    if record:
        body = (f'<b>{_normalized(record)}</b>'
                f'<small>{_text(record.get("role"))} · {_page(record)}</small>')
    else:
        hint = f"{len(others)} 条候选，待核口径" if others else "未取得证据"
        body = f"<b>—</b><small>{hint}</small>"
    return f'<span class="amount"><span class="mobile">{label}</span>{body}</span>'


def _evidence(record, url, selected):
    role = _text(record.get("role") or "来源性质待核")
    facility = _text(record.get("facility") or "设施编号未注明")
    scope = _text(record.get("scope") or "未注明")
    return f"""<div class="item">
<strong>{"主表取值" if selected else "其他候选"} · {role}</strong> {_link(url, record.get("page"))}
<p>{_page(record)} · {facility} · 统计范围「{scope}」</p>
<div>原文及单位　{_text(record.get("excerpt"))}</div>
<p>归一化　<b>{_normalized(record)}</b> {_text(record["formula"]) if record.get("formula") else ""}</p>
<div class="ids">证据 ID {_ids(record.get("ids"))}</div></div>"""


def _entry(row, number, documents, evidence, urls):
    status = _status(row)
    cells, panels = [], []
    for i, (key, label) in enumerate(_SIDES):
        record = row.get(key)
        code = documents[i].get("code")
        others = [r for r in evidence.get((code, row.get("field")), []) if r != record]
        cells.append(_cell(record, others, label))
        body = _evidence(record, urls[i], True) if record else ""
        body += "".join(_evidence(r, urls[i], False) for r in others)
        panels.append(f'<section><h3>{label}</h3>{body or "未取得该参数的证据，请查原件。"}</section>')
    delta = "—"
    basis = "暂不可比"
    if status != "insufficient":
        delta = _amount(row.get("delta"), row.get("delta_unit"), signed=True)
        basis = _text(row.get("basis") or "项目层面")
    return f"""<details class="entry {status}" data-status="{status}">
<summary class="grid"><span class="name"><i>{number:02}</i><strong>{_text(row.get("label"))}</strong></span>
{''.join(cells)}<span class="delta"><span class="mobile">差额</span>{delta}</span>
<span class="state"><span class="badge">{_STATUS[status]}</span><small>{basis}</small></span>
<span class="expand">证据</span></summary>
<div class="detail"><p>{_text(row.get("reason"))}</p><div class="pair">{''.join(panels)}</div></div>
</details>"""


def _documents(documents, project_ids, urls):
    panels = []
    for i, (_, label) in enumerate(_SIDES):
        doc = documents[i]
        ids = project_ids[i] if i < len(project_ids) else []
        panels.append(f"""<section><h3>{label} · {_text(doc.get('code'))} {_link(urls[i])}</h3>
<p>文件指纹 SHA-256</p><code>{_text(doc.get('sha256'))}</code>
<p>项目名称证据</p><div class="ids">{_ids(ids)}</div></section>""")
    return f"""<details class="docs"><summary>查看原件与项目名称证据</summary>
<div class="pair">{''.join(panels)}</div></details>"""


def render_html(result: dict, sources: list[str] | None = None) -> str:
    """Render a standalone report. Optional PDF URLs are ordered EIA, acceptance."""
    urls = [_pdf(s) for s in sources] if sources and len(sources) == 2 else ["", ""]
    documents = list(result.get("documents") or []) + [{}, {}]
    rows = result.get("comparisons") or []
    title = _text(result.get("project") or "项目名称待核实")
    summary = "证据不足"
    if rows:
        evidence = defaultdict(list)
        for record in result.get("evidence") or []:
            evidence[record.get("document"), record.get("field")].append(record)
        counts = Counter(map(_status, rows))
        if counts["insufficient"] < len(rows) or result.get("conflicts"):
            summary = "需人工复核"
        filters = [("all", "全部", len(rows)), *((s, label, counts[s]) for s, label in _STATUS.items())]
        buttons = "".join(f'<button data-filter="{s}" aria-pressed="{str(s == "all").lower()}">'
                          f'{label} <b>{count}</b></button>' for s, label, count in filters)
        entries = "".join(_entry(row, i, documents, evidence, urls) for i, row in enumerate(rows, 1))
        content = f"""
<div class="tools"><div role="group" aria-label="按核对状态筛选">{buttons}</div>
<button id="toggle" aria-expanded="false">展开全部证据</button></div>
<div class="caption"><span>差额 = 验收记载 − 环评记载　·　日历周期优先按月显示　·　页码从 PDF 首页起算</span>
<span aria-live="polite" id="count">显示 {len(rows)} 项</span></div>
<div class="sheet"><div class="head grid"><span>序号　参数</span><span>环评记载</span><span>验收记载</span>
<span>差额</span><span>核对结果</span><span>原文</span></div>{entries}
<p id="empty" hidden>当前筛选下没有参数，请切换筛选条件。</p></div>"""
    else:
        reason = _text(result.get("reason") or "未取得足够的参数证据。")
        content = f'<div class="empty"><h2>暂时无法比对</h2><p>{reason}</p></div>'
    if any(documents) or any(urls):
        content += _documents(documents, result.get("project_evidence") or [], urls)
    integrity = b64encode(sha256(_JS.encode()).digest()).decode()
    note = _text(result.get("note") or "未取得证据的参数不按零计。")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{integrity}'; base-uri 'none'; form-action 'none'">
<title>活性炭参数核对 · {title}</title><style>{_CSS}{_EXTRA_CSS}</style></head>
<body><header><div><span class="logo">环评智核</span><span class="sub">工程复核</span>
<button id="print">打印报告</button></div></header>
<main><div class="heading"><h1>活性炭参数核对</h1><span>{summary}</span></div>
<p class="project">{title}</p><div class="notice"><strong>验收报告中的设计估算不能当作实测值。</strong>
<p>{note}</p></div>{content}
<footer>环评智核　/　活性炭参数复核　·　请结合设备台账和换炭记录核实实际运行情况。</footer>
</main><script>{_JS}</script></body></html>"""


_JS = """
const entries = Array.from(document.querySelectorAll('.entry'));
const filters = document.querySelectorAll('[data-filter]');
const toggle = document.getElementById('toggle');
function refresh() {
  const visible = entries.filter(row => !row.hidden);
  const expanded = visible.length > 0 && visible.every(row => row.open);
  toggle.disabled = !visible.length;
  toggle.setAttribute('aria-expanded', expanded);
  toggle.textContent = expanded ? '收起全部证据' : '展开全部证据';
  document.getElementById('count').textContent = '显示 ' + visible.length + ' / ' + entries.length + ' 项';
  document.getElementById('empty').hidden = visible.length > 0;
}
filters.forEach(button => button.addEventListener('click', () => {
  const filter = button.dataset.filter;
  filters.forEach(b => b.setAttribute('aria-pressed', b === button));
  entries.forEach(row => row.hidden = filter !== 'all' && row.dataset.status !== filter);
  refresh();
}));
entries.forEach(row => row.addEventListener('toggle', refresh));
if (toggle) toggle.addEventListener('click', () => {
  const expand = toggle.getAttribute('aria-expanded') !== 'true';
  entries.filter(row => !row.hidden).forEach(row => row.open = expand);
  refresh();
});
document.getElementById('print').addEventListener('click', () => window.print());
const opened = new Set();
window.addEventListener('beforeprint', () => {
  document.querySelectorAll('details:not([hidden]):not([open])').forEach(row => {
    opened.add(row);
    row.open = true;
  });
});
window.addEventListener('afterprint', () => {
  opened.forEach(row => row.open = false);
  opened.clear();
});
"""


_EXTRA_CSS = """
.same_value{--tone:#116857;--fill:#e7f5ef}
.state small{display:block;margin-top:3px}
.delta small{font-weight:400;color:inherit}
.amount>b small,.delta small{white-space:nowrap}
#toggle{color:var(--accent);border:1px solid #b8c9cb}
#toggle:disabled{opacity:.55;cursor:default}
.item>strong{color:var(--accent)}
.item>div{margin:6px 0}
@media screen and (min-width:781px){
  .grid{grid-template-columns:1.2fr 1.1fr 1.1fr .95fr 1fr 60px}
}
@media screen and (max-width:780px){
  .grid{grid-template-columns:1fr 1fr 1fr;grid-template-rows:auto auto auto}
  .name{grid-column:1/3}
  .state{grid-area:1/3}
  .expand{grid-column:1/-1}
  .amount,.delta{align-self:start;font-size:15px}
  .amount>b{font-size:15px}
  .heading{flex-wrap:wrap}
}
@media print{
  .grid{grid-template-columns:1.1fr 1.1fr 1.1fr .9fr 1fr}
  .entry,section{break-inside:auto}
  .grid,h3,.detail>p{break-after:avoid}
  .pair{display:block}
  .item,.docs section{break-inside:avoid}
  .item+.item,section+section{margin-top:6px;padding-top:6px}
  .amount>b,.delta,.badge,.item,.item p,.state small,.detail>p{font-size:9pt}
}
"""
