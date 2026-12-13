"""Four-stage ledger view. Only verified local indexes enter the live graph."""
from __future__ import annotations

from html import escape
from pathlib import Path
import re

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

from ecoaudit.reason.lifecycle import LABEL, STAGES, build_lifecycle_ledger
from ecoaudit.studio import manual, pages
from ecoaudit.studio.data import CODE_RE

CHECKS = {"consistent": "核算一致", "conflict": "核算冲突", "unknown": "证据不足"}
CSS = """
main{padding-block:28px 50px}h1{font:700 28px var(--serif);margin:8px 0}
h2{font-size:18px;margin:26px 0 10px}p{margin:4px 0 16px;color:var(--ink2)}
.track,form{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
form{margin:16px 0}input{width:100%;margin-top:4px;padding:6px;border-radius:6px;
border:1px solid var(--line2);background:var(--bg)}.slot{padding:15px;border-radius:9px;
border:1px solid var(--line);border-top:3px solid var(--blue);background:var(--panel)}
.slot b{display:block;margin-bottom:6px}.slot.missing{border-top:3px dashed var(--line2)}
.scroll{overflow:auto;border:1px solid var(--line);border-radius:9px}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;vertical-align:top;padding:9px 12px;min-width:92px;border-bottom:1px solid var(--line)}
th{background:var(--panel);white-space:nowrap}tr:last-child td{border:none}
summary{color:var(--blue);cursor:pointer;white-space:nowrap}
code{font:12px/1.5 var(--mono);overflow-wrap:anywhere;display:block}
.warn{color:var(--amber)}.conflict{color:var(--red)}.ok{color:var(--blue)}
@media(max-width:760px){.track,form{grid-template-columns:repeat(2,minmax(0,1fr))}}
"""


def _h(value):
    return escape(str(value)) if value is not None else "—"


def _ids(items, kind="条证据"):
    if not items:
        return "—"
    body = "".join(f"<code>{_h(i)}</code>" for i in items)
    return f"<details><summary>{len(items)} {kind}</summary>{body}</details>"


def _table(title, headers, rows, empty):
    heading = f"<h2>{title}</h2>"
    if not rows:
        return heading + f"<p>{empty}</p>"
    head = "".join(f'<th scope="col">{h}</th>' for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in rows)
    return heading + f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def render_timeline(graph: dict, *, interactive: bool = False) -> str:
    """Render a portable offline HTML snapshot, or include the local lookup form."""
    data = graph["lifecycle"]
    stages = {s["stage"]: s for s in data["stages"]}
    slots, inputs, present = [], [], []
    for num, (key, label) in enumerate(STAGES.items(), 1):
        stage = stages.get(key, {})
        docs = stage.get("documents", [])
        available = stage.get("status") == "available" and docs
        if available:
            present.append(label)
        info = "".join(f'<details><summary>{_h(d["code"])}</summary>SHA-256<code>{_h(d.get("sha256"))}</code></details>'
                       for d in docs) if available else '<span class="warn">待补证</span>'
        slots.append(f'<div class="slot {"" if available else "missing"}"><b>0{num}　{label}</b>{info}</div>')
        code = _h(docs[0]["code"]) if docs else ""
        inputs.append(f'<label>{label}<input name="{key}" maxlength="32" pattern="[A-Za-z0-9_\\-]{{1,32}}" '
                      f'value="{code}" placeholder="原件编码"></label>')
    lookup = ('<form action="/lifecycle" method="get">' + "".join(inputs) +
              '<button class="btn pri">核验并加载</button></form>') if interactive else ""
    summary = "、".join(present) or "暂无已核验原件"
    version = data.get("snapshot_version")
    version_note = ""
    if version:
        layers = " · ".join(f"{k} {v}" for k,v in sorted(data["layers"].items()))
        version_note = (f'<details><summary>图谱快照 {_h(version[:12])} · {_h(layers)}</summary>'
                        f'<code>{_h(version)}</code>规则版本 {_h(data["kg_version"])}'
                        f'<code>{_h(data["domain_version"])}</code></details>')
    project = _h(data.get("project") or "项目账本")
    intro = (f'<h1>四阶段账本 · {project}</h1>{version_note}{lookup}<p>当前已验证阶段范围　{summary}</p>'
             f'<div class="track">{"".join(slots)}</div>'
             '<p>原件校验仅确认文件版本。阶段归属由录入者指定，转引设计值不能证明建成实测值。'
             '未证实的设施对应关系和缺失阶段需补证，核算一致不代表合规。</p>')

    def source(item):
        return f'{_h(STAGES.get(item["stage"]))}<br><code>{_h(item["document"])}</code>'

    labels = {v["id"]: v["label"] for v in graph.get("vars", [])}
    observations = []
    for item in data.get("observations", []):
        scope = item.get("outlet_or_facility") or ("项目整体" if item.get("association") == "project" else "未定位")
        candidates = "、".join(item.get("candidate_outlets") or [])
        extra = f'<br><span class="warn">候选排口　{_h(candidates)}</span>' if candidates else ""
        observations.append((source(item), _h(item["nature"]), _h(scope) + extra, _h(item["scope"]),
                             _h(LABEL.get(item["field"], item["field"])), f'{_h(item["value"])} {_h(item["unit"])}',
                             _ids([*item["ids"], *item.get("period_ids", [])])))
    topology = [(source(e), _h(e["process"]), _h(e["facility"] or "未标号"), _h(e["outlet"]),
                 "原件明确" if e["status"] == "observed" else '<span class="warn">候选 · 待核实</span>',
                 _ids(e["ids"])) for e in data.get("topology", [])]
    checks = []
    for check in graph.get("checks", []):
        status = check.get("status")
        color = {"consistent": "ok", "conflict": "conflict"}.get(status, "warn")
        inputs = [labels.get(k, k) for k in check.get("variables", [])]
        checks.append((_h(check["label"]) + _ids(inputs, "项变量"), _h(check["formula"]),
                       _h(check.get("lhs")), _h(check.get("rhs")),
                       f'<b class="{color}">{CHECKS.get(status, "证据不足")}</b>'))
    body = intro + _table("工程参数与证据性质", ("阶段 / 原件", "证据性质", "设施或排口", "统计范围", "指标", "填报值", "溯源"),
                          observations, "尚无可定位的填报值。")
    body += _table("工序、治理设施与排口", ("阶段 / 原件", "工序", "设施", "排口", "关联依据", "溯源"),
                   topology, "暂无可核对的工序和排口关系。")
    links = [(_h(" ↔ ".join(e["documents"])), _h(e["process"]), _h(e["outlet"]),
              '<span class="warn">待核实同一设施及统计范围</span>', _ids(e["ids"])) for e in data.get("links", [])]
    body += _table("跨阶段关联候选", ("原件", "工序", "排口", "尚需核对", "溯源"),
                   links, "未找到同工序、同排口的跨阶段候选。")
    body += _table("核算检查", ("核算项", "公式", "左值", "右值", "状态"), checks, "尚无可核算关系，请补充同口径证据。")
    relations = data.get("semantic", [])
    if relations:
        relation_names = {"TREATED_BY":"治理设施", "SYNONYM":"同义工序", "DERIVES_POLLUTANT":"潜在污染物",
                          "ALIGNS_WITH":"跨阶段对应"}
        records = [(_h(r["source"].split(":",1)[-1]), _h(relation_names.get(r["relation"],r["relation"])),
                    _h(r["target"].split(":",1)[-1]), "人工通过" if r["decision"]=="approved" else "自动推断",
                    _ids(r["ids"])) for r in relations]
        body += _table("已入图的语义关系", ("来源实体", "关系", "目标实体", "来源", "原文"), records, "")
        if interactive:
            body += '<p><a href="/approve#ontology">查看待审关系和原文</a></p>'
    flow_checks = data.get("flow_checks", {})
    if flow_checks:
        labels = {"insufficient": "缺少可比路径", "consistent": "可比路径一致", "review": "需复核", "conflict": "连接冲突"}
        results = [(_h(k), _h(v["nodes"]), _h(v["flow_edges"]), _h(labels.get(v["status"], "需复核")))
                   for k,v in flow_checks.items()]
        body += _table("原生流程图与正文", ("原件", "图元", "矢量箭头", "路径核验"), results, "")
    top = pages.topbar({"home": "/", "lifecycle": "/lifecycle"}, "lifecycle") if interactive else ""
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>环评智核 · 四阶段账本</title>'
            f'<style>{pages.css()}{CSS}</style></head><body>{top}<main class="wrap">{body}</main></body></html>')


def _lookup(out_dir, reports_dir, codes, version=None):
    indexes = {}
    for stage, code in codes.items():
        path = manual.index_path(out_dir, code)
        if path is None:
            return {"error": "找不到原件索引，请核对编码。"}, 404
        indexes[stage], _ = manual._read(path, code, reports_dir)
    from ecoaudit.ontology.graph_store import workspace, replay
    store = workspace(out_dir, indexes)
    if version or store.head():
        return replay(indexes, store, version).graph(), 200
    return build_lifecycle_ledger(indexes).graph(), 200


def register(mcp, out_dir: Path, reports_dir: Path):
    headers = {"Cache-Control": "no-store"}

    async def load(request: Request, api: bool):
        params = request.query_params
        version = params.get("version")
        codes = {key: value for key, value in params.items() if value and key != "version"}
        if (any(key not in {*STAGES, "version"} or len(params.getlist(key)) != 1 for key in params)
                or (version is not None and (not re.fullmatch("[0-9a-f]{64}", version) or not codes))
                or any(not CODE_RE.fullmatch(code) for code in codes.values())
                or len(set(codes.values())) != len(codes) or (api and not codes)):
            graph, status = {"error": "请为各阶段填写不同的有效原件编码，缺少的阶段留空。"}, 400
        elif not codes:
            graph, status = {"lifecycle": {"stages": []}}, 200
        else:
            try:
                graph, status = await run_in_threadpool(_lookup, out_dir, reports_dir, codes, version)
            except manual.StaleSource:
                graph, status = {"error": "原件已变更、缺失或未记录摘要，请重新建档。"}, 409
            except (OSError, TypeError, KeyError, ValueError, AttributeError):
                graph, status = {"error": "索引或阶段信息不一致，请复核项目与文件版本。"}, 409
        if api:
            return JSONResponse(graph, status_code=status, headers=headers)
        body = _h(graph["error"]) if status != 200 else render_timeline(graph, interactive=True)
        return HTMLResponse(body, status_code=status, headers=headers)

    @mcp.custom_route("/lifecycle", methods=["GET"])
    async def timeline(request: Request):
        return await load(request, False)

    @mcp.custom_route("/api/lifecycle", methods=["GET"])
    async def graph_data(request: Request):
        return await load(request, True)
