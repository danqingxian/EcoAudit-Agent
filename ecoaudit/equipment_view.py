"""Portable, read-only review of an equipment comparison. No network dependencies."""
from __future__ import annotations

from base64 import b64encode
from collections import Counter
from hashlib import sha256
from html import escape
from urllib.parse import urlsplit

_STATUS = {"different": "数量差异", "insufficient": "待补证", "consistent": "数量相符"}
_SIDES = ("环评报告", "验收清单")


def _text(value) -> str:
    return escape(str(value), quote=True) if value is not None and value != "" else "—"


def _pdf(url: str | None) -> str:
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 or c in '\\<>"\'' for c in url):
        return ""
    try:
        parts = urlsplit(url)
        if (parts.scheme not in {"http", "https"} or not parts.hostname or
                parts.username is not None or parts.password is not None or parts.port == 0):
            return ""
    except ValueError:
        return ""
    return url.split("#", 1)[0]


def _link(url, page=None):
    if not url:
        return ""
    valid = type(page) is int and page > 0
    target = url + (f"#page={page}" if valid else "")
    label = f"查第 {page} 页" if valid else "查看原件"
    return f'<a rel="noopener noreferrer" target="_blank" href="{_text(target)}">{label} ↗</a>'


def _ids(items):
    return "".join(f"<code>{_text(x)}</code>" for x in items or []) or "—"


def _amount(item):
    if not item or item.get("value") is None:
        return "—"
    return f'{_text(item["value"])} <small>{_text(item.get("unit") or "单位待核")}</small>'


def _cell(item, candidates, label):
    if item:
        page = f'第 {_text(item["page"])} 页' if item.get("page") else "页码待核"
        body = f'<b>{_amount(item)}</b><small>{page}</small>'
    else:
        hint = f"{len(candidates)} 个候选" if candidates else "无匹配行"
        body = f"<b>—</b><small>{hint}</small>"
    return f'<span class="amount"><span class="mobile">{label}</span>{body}</span>'


def _evidence(item, url):
    extra = ""
    if item.get("record_basis"):
        extra += f' · {_text(item["record_basis"])}'
    if item.get("process"):
        extra += f' · 工序 {_text(item["process"])}'
    if item.get("quantity_id"):
        extra += f' · 数量单元格 <code>{_text(item["quantity_id"])}</code>'
    if item.get("quantity_ids"):
        extra += f' · {_text(item.get("aggregation"))} · 数量单元格 {_ids(item["quantity_ids"])}'
    if item.get("model"):
        extra += f' · 型号 {_text(item["model"])}'
    if item.get("design") is not None:
        extra += f' · 清单中的设计数量 {_text(item["design"])}'
    if item.get("scope"):
        scope = item["scope"]
        extra += (f' · 原有 {_text(scope["existing"])}，增减 {_text(scope["increment"])}，'
                  f'技改后合计 {_text(scope["total"])}')
    if item.get("scope_ids"):
        extra += ' · 验收正文另有本次新增数量依据'
    change = ""
    if note := item.get("change_note"):
        change = (f'<p><strong class="flag">变更备注「{_text(note.get("excerpt"))}」</strong>'
                  f'{_text(note.get("reminder"))}</p>'
                  f'<div class="ids">备注来源 <code>{_text(note.get("id"))}</code></div>')
    return (f'<div class="item"><strong>{_text(item.get("name"))}　{_amount(item)}</strong>'
            f' {_link(url, item.get("page"))}<p>第 {_text(item.get("page"))} 页 · 表 {_text(item.get("table"))}'
            f' · {"续页局部" if item.get("source_table") else ""}第 {_text(item.get("row"))} 行'
            f' · 数量列「{_text(item.get("column"))}」{extra}</p>'
            f'<div class="ids">{_ids(item.get("ids"))}</div>{change}</div>')


def _status(row):
    return row["status"] if row.get("status") in _STATUS else "insufficient"


def _has_note(row):
    return (any((row.get(side) or {}).get("change_note") for side in ("eia", "spec")) or
            any(item.get("change_note") for group in row.get("candidates") or [] for item in group))


def _entry(row, urls, number):
    status = _status(row)
    conflict = bool(row.get("design_conflict"))
    delta = row.get("delta") if status != "insufficient" else None
    sign = "+" if isinstance(delta, (int, float)) and delta > 0 else ""
    cells, sides = [], []
    for i, key in enumerate(("eia", "spec")):
        item = row.get(key)
        candidates = (row.get("candidates") or [[], []])[i]
        cells.append(_cell(item, candidates, ("环评", "验收清单")[i]))
        evidence = "".join(_evidence(x, urls[i]) for x in ([item] if item else candidates))
        sides.append(f'<section><h3>{_SIDES[i]}</h3>{evidence or "未取得可对应的设备行"}</section>')
    flag = '<small class="flag">设计列待核</small>' if conflict else ""
    changed = _has_note(row)
    if changed:
        flag += '<small class="flag">变更备注待核</small>'
    return f"""<details class="entry {status}" data-status="{status}" data-conflict="{int(conflict)}" data-change="{int(changed)}">
<summary class="grid"><span class="name"><i>{number:02}</i><strong>{_text(row.get("name"))}</strong></span>
{''.join(cells)}<span class="delta"><span class="mobile">差额</span>{sign}{_text(delta)}</span>
<span class="state"><span class="badge">{_STATUS[status]}</span>{flag}</span>
<span class="expand">证据</span></summary>
<div class="detail"><p>{_text(row.get("reason"))}</p><div class="pair">{''.join(sides)}</div></div></details>"""


def _documents(result, urls):
    pieces = []
    evidence = result.get("project_evidence") or [[], []]
    for i, doc in enumerate(result.get("documents", [])[:2]):
        pieces.append(f"""<section><h3>{_SIDES[i]} · {_text(doc.get('code'))} {_link(urls[i])}</h3>
<p>文件指纹 SHA-256</p><code>{_text(doc.get('sha256'))}</code>
<p>项目名称证据</p><div class="ids">{_ids(evidence[i])}</div></section>""")
    if not pieces:
        return ""
    return ('<details class="docs"><summary>查看原件与项目名称证据</summary>'
            f'<div class="pair">{"".join(pieces)}</div></details>')


def render_html(result: dict, sources: list[str] | None = None) -> str:
    """Render compare_equipment output. Optional URLs are ordered EIA, acceptance."""
    urls = [_pdf(s) for s in sources] if sources and len(sources) == 2 else ["", ""]
    rows = result.get("rows", [])
    counts = Counter(_status(r) for r in rows)
    conflicts = sum(bool(r.get("design_conflict")) for r in rows)
    summary = {"review": "有待核实项", "consistent": "已比对数量相符",
               "partial": "部分可比"}.get(result.get("status"), "证据不足")
    filters = [("all", "全部", len(rows)), *((s, label, counts[s]) for s, label in _STATUS.items())]
    if conflicts:
        filters.append(("conflict", "设计列待核", conflicts))
    if changes := sum(_has_note(row) for row in rows):
        filters.append(("change", "变更备注待核", changes))
    buttons = "".join(f'<button data-filter="{s}" aria-pressed="{str(s == "all").lower()}">'
                      f'{label} <b>{count}</b></button>' for s, label, count in filters)
    content = f"""
<div class="tools"><div role="group" aria-label="按核对状态筛选">{buttons}</div>
<label><span aria-hidden="true"></span><input type="search" aria-label="检索设备名称" placeholder="检索设备名称"></label></div>
<div class="caption"><span>差额 = 验收清单数量 − 环评数量　·　页码从 PDF 首页起算</span>
<span aria-live="polite" id="count">显示 {len(rows)} 项</span></div>
<div class="sheet"><div class="head grid"><span>序号　设备名称</span><span>环评数量</span><span>验收清单数量</span>
<span>差额</span><span>核对结果</span><span>原文</span></div>
{''.join(_entry(row, urls, i) for i, row in enumerate(rows, 1))}
<p id="empty" hidden>没有匹配的设备，请切换筛选条件或清空检索词。</p></div>""" if rows else (
        f'<div class="empty"><h2>暂时无法比对</h2><p>{_text(result.get("reason") or "未取得足够的设备行")}</p></div>')
    title = _text(result.get("project") or "项目名称待核实")
    integrity = b64encode(sha256(_JS.encode()).digest()).decode()
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{integrity}'; base-uri 'none'; form-action 'none'">
<title>设备清单核对 · {title}</title><style>{_CSS}</style></head>
<body><header><div><span class="logo">环评智核</span><span class="sub">工程复核</span>
<button id="print">打印报告</button></div></header>
<main><div class="heading"><h1>设备清单核对</h1><span>{summary}</span></div>
<p class="project">{title}</p>
<p class="notice">{_text(result.get("note") or "缺失数量需查原件，不按零计。")}</p>
{content}{_documents(result, urls)}
<footer>环评智核　/　设备数量复核　·　请结合工程阶段、计量单位和设计变更记录核实。</footer>
</main><script>{_JS}</script></body></html>"""


_JS = """
const entries = Array.from(document.querySelectorAll('.entry'));
const search = document.querySelector('input');
const buttons = Array.from(document.querySelectorAll('[data-filter]'));
let filter = 'all';
const norm = value => value.normalize('NFKC').toLowerCase().replace(/\\s+/g, '');
function update() {
  const word = norm(search.value);
  let count = 0;
  for (const entry of entries) {
    const match = filter === 'all' || filter === entry.dataset.status ||
                  (filter === 'conflict' && entry.dataset.conflict === '1') ||
                  (filter === 'change' && entry.dataset.change === '1');
    entry.hidden = !match || !norm(entry.querySelector('.name strong').textContent).includes(word);
    if (!entry.hidden) count++;
  }
  document.getElementById('count').textContent = '显示 ' + count + ' / ' + entries.length + ' 项';
  document.getElementById('empty').hidden = count > 0;
}
buttons.forEach(button => button.addEventListener('click', () => {
  filter = button.dataset.filter;
  buttons.forEach(b => b.setAttribute('aria-pressed', b === button));
  update();
}));
if (search) search.addEventListener('input', update);
document.getElementById('print').addEventListener('click', () => window.print());
const opened = new Set();
window.addEventListener('beforeprint', () => {
  document.querySelectorAll('details:not([hidden]):not([open])').forEach(d => {
    opened.add(d);
    d.open = true;
  });
});
window.addEventListener('afterprint', () => {
  opened.forEach(d => d.open = false);
  opened.clear();
});
"""

_CSS = """
*{box-sizing:border-box;min-width:0}
:root{--ink:#17313d;--muted:#526873;--accent:#006a61;--line:#dde5e7;--soft:#eff6f5}
body{margin:0;color:var(--ink);background:#f6f8f9;font:15px/1.6 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
header{background:white;border-bottom:1px solid var(--line)}
header>div,main{max-width:1180px;width:92%;margin:auto}
header>div,.heading,.tools,.caption,.name,.tools>div,label,.ids{display:flex;align-items:center;gap:12px}
header>div{height:64px}
.logo{font-weight:750;font-size:18px;color:var(--accent);letter-spacing:.05em;display:flex;align-items:center;gap:12px}
.logo:before{content:"";width:22px;height:24px;background:linear-gradient(to top,var(--accent) 40%,transparent 40%) left,
linear-gradient(to top,var(--accent) 70%,transparent 70%) center,linear-gradient(to top,var(--accent) 100%,transparent 100%) right;background-size:25% 100%;background-repeat:no-repeat}
.sub{border-left:1px solid var(--line);padding-left:14px;font-size:13px;color:var(--muted)}
main{padding:34px 0}
h1,h2,h3,p{margin:0}
h1{font-size:clamp(24px,3vw,31px);line-height:1.3;letter-spacing:.02em}
.heading span{color:var(--muted);border:1px solid #bfced1;border-radius:5px;padding:2px 10px;font-size:13px}
.project{margin:8px 0 17px;font-size:17px;font-weight:550}
.notice,.empty{background:var(--soft);border-left:3px solid var(--accent);padding:12px 16px;color:#37535a;font-size:14px}
.empty{background:#fff5e6;border-color:#a1580d;margin:24px 0}
.tools,.caption{justify-content:space-between;flex-wrap:wrap}
.tools{margin-top:25px}
.tools>div{gap:5px;flex-wrap:wrap}
button,input{font:inherit;color:inherit;background:transparent;border:none}
button,summary{cursor:pointer}
button{padding:8px 13px;border-radius:7px;font-size:14px;font-weight:550}
button:hover,summary:hover{background:#e8f3f1}
:focus-visible{outline:3px solid #128885;outline-offset:2px}
button b{margin-left:4px;font-size:13px;opacity:.9}
button[aria-pressed=true]{background:#125d59;color:white}
#print{margin-left:auto;border:1px solid #b8c9cb;padding:6px 15px}
label{border:1px solid #c8d6da;border-radius:7px;background:white;padding:0 13px;gap:14px}
label span{width:13px;height:13px;border:1.7px solid var(--muted);border-radius:50%;position:relative}
label span:after{content:"";position:absolute;width:6px;height:1.6px;background:var(--muted);transform:rotate(45deg);top:11px;left:9px}
input{padding:8px 0;font-size:14px;width:190px}
.caption,footer,.ids,small,.expand,.item p,.docs p,.mobile{color:var(--muted);font-size:13px}
.caption{margin:13px 0 9px}
.sheet,.docs{background:white;border:1px solid var(--line);border-radius:10px;overflow:hidden}
.grid{display:grid;grid-template-columns:minmax(180px,2.1fr) repeat(2,minmax(96px,1fr)) .65fr minmax(100px,1fr) 70px;align-items:center;gap:12px;text-align:center;padding:12px 20px}
.head{background:#223f4c;color:white;font-size:14px}
.head :first-child,.name{text-align:left}
.entry+.entry,.detail{border-top:1px solid var(--line)}
summary{list-style:none}
summary::-webkit-details-marker{display:none}
.entry[open] summary{background:#f0f7f6}
.name i{color:#69808a;font:13px Consolas,monospace;flex:none}
.name strong{font-weight:600}
.amount>b,.delta{font-size:17px;font-weight:600}
.amount>small,.flag{display:block;font-size:12px}
.amount b small{font-weight:400}
.consistent{--tone:#116857;--fill:#e7f5ef}
.different{--tone:#ac351c;--fill:#fff0e9}
.insufficient{--tone:#935807;--fill:#fff6dc}
.different .delta,.flag{color:#a73721}
.badge{font-size:13px;color:var(--tone);background:var(--fill);padding:4px 10px;border-radius:5px;display:inline-block;font-weight:600}
.expand,a{color:var(--accent)}
.expand:after,.docs summary:after{content:"";display:inline-block;width:6px;height:6px;border:solid currentColor;border-width:0 1.5px 1.5px 0;transform:rotate(45deg);vertical-align:3px;margin-left:9px}
details[open]>summary .expand:after,.docs[open] summary:after{transform:rotate(225deg);vertical-align:0}
.detail,.docs summary,.docs .pair{padding:14px 20px}
.detail{background:#f8fafb}
.detail>p{margin-bottom:10px;color:var(--tone);font-size:14px}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:12px}
section{background:white;padding:13px 16px;border:1px solid var(--line);border-radius:7px;font-size:14px}
h3{font-size:14px;color:var(--muted);margin-bottom:5px}
.item+.item{margin-top:14px;border-top:1px dashed var(--line);padding-top:12px}
.item p,.docs p{margin:6px 0}
.ids{gap:4px;flex-wrap:wrap}
code{font:12px/1.5 Consolas,monospace;overflow-wrap:anywhere}
.ids code{background:#f2f5f6;padding:1px 5px;border-radius:3px}
a{font-size:13px;text-underline-offset:3px;margin-left:8px}
.docs{margin:18px 0}
.docs summary{color:var(--accent);font-size:14px}
.docs .pair{padding-top:0}
footer{margin-top:22px}
#empty{padding:32px;text-align:center;color:var(--muted)}
.mobile,[hidden]{display:none!important}
@media screen and (max-width:780px){
  .head{display:none}
  .grid{grid-template-columns:1fr 1fr .7fr auto;grid-template-rows:auto auto;padding:15px 12px;gap:10px 6px}
  .name{grid-column:1/4;gap:6px}
  .state{grid-area:1/4}
  .mobile{display:block!important;font-size:12px;font-weight:400}
  .delta{align-self:start}
  .pair{grid-template-columns:1fr}
  .detail,.docs summary,.docs .pair{padding:12px}
  main{padding:22px 0}
  button{padding:6px 8px;font-size:13px}
  .tools{margin-top:18px}
  label,input{width:100%}
  .sub{display:none}
  .caption{gap:4px;font-size:12px}
  .badge{padding:3px 7px}
}
@media print{
  @page{size:A4;margin:14mm}
  body{background:white;font-size:10pt}
  header>div,main{width:100%;padding:0}
  header>div{height:36px;margin-bottom:16px}
  #print,.tools,.expand,.head :last-child,a{display:none}
  .grid{grid-template-columns:2fr 1fr 1fr .6fr 1fr;gap:4px;padding:6px}
  .head{background:white;color:var(--ink);border-bottom:1px solid #777}
  .caption{margin-top:12px}
  .sheet,.docs{overflow:visible}
  details,section{break-inside:avoid}
  .detail,.docs .pair,section{padding:7px}
  .ids code,code{font-size:8pt}
  .amount>b,.delta,.badge,.item p,h3{font-size:10pt}
}
"""
