"""Project binding, immutable replay and evidence preparation shared by v2 endpoints."""
from __future__ import annotations

from decimal import Decimal
import json

from ecoaudit.ontology.flow import add_flow, extract_flow
from ecoaudit.ontology.graph_store import build_graph, compile_ledger, workspace
from ecoaudit.ontology.operations import ProjectSession
from ecoaudit.reason.lifecycle import STAGES
from ecoaudit.reason.sandbox_cases import CASES, prepare_case

REGISTERED = {"AEIA": {"eia": "AEIA", "acceptance": "ASPEC"},
              **{stages["eia"]: stages for stages in CASES.values()}}


def _bindings(host, project, documents=None):
    code = host._code(project)
    mapping = host.OUT / "ontology" / "mcp" / (code + ".json")
    fixed = REGISTERED.get(code)
    if not fixed and mapping.is_file():
        fixed = json.loads(mapping.read_text(encoding="utf8"))
    if documents and fixed and documents != fixed:
        raise ValueError("已有项目不能重绑阶段或替换原件")
    stages = fixed or documents
    if (not stages or set(stages) - STAGES.keys() or stages.get("eia") != code
            or len(set(stages.values())) != len(stages)):
        raise ValueError("以环评文档编码命名项目，每份原件只能绑定一个阶段。请先 v2_build")
    docs = {stage: host._index(stages[stage]) for stage in STAGES if stage in stages}
    if not all(d.source_sha256 for d in docs.values()):
        raise ValueError("缺少原件摘要，需重新建档")
    session = ProjectSession(workspace(host.OUT, docs), {d.project_code: d for d in docs.values()})
    return docs, session, mapping


def session(host, project, version=""):
    _, current, _ = _bindings(host, project)
    selected = version or current.store.head()
    if not selected:
        raise ValueError("本项目尚无快照，请先 v2_build")
    return current, selected


def diagrams(host, docs, g):
    """On an in-memory graph only. Save a new snapshot solely via an explicit build."""
    routes = compile_ledger(g).lifecycle["topology"]
    flows = g.graph.setdefault("flows", {})
    for idx in docs.values():
        code = idx.project_code
        if code not in flows and idx.source_pdf.lower().endswith(".pdf"):
            raw = extract_flow(idx, host._resolve(idx.source_pdf))
            flows[code] = add_flow(g, raw, [r for r in routes if r["document"] == code])
    return flows


def build(host, project, documents, flow):
    docs, current, mapping = _bindings(host, project, documents)
    before = current.store.head()
    version = before
    # Preserve pending and expert-reviewed semantics. Never replace an existing graph.
    case = next((key for key, link in CASES.items() if link["eia"] == project), None)
    if case and (not version or "sandbox:" + case not in current._read(version)):
        version = prepare_case(host.OUT, host.REPORTS, case)
    graph = current._read(version) if version else build_graph(docs)
    old = set(graph.graph.get("flows", {}))
    if flow:
        diagrams(host, docs, graph)
    if not version or old != set(graph.graph.get("flows", {})):
        version = current.store.save(graph, parent=version, actor="VeriGraph",
                                     reason="建档绑定文档，构建图谱或补充矢量流向")
    if project not in REGISTERED and not mapping.exists():
        mapping.parent.mkdir(parents=True, exist_ok=True)
        with mapping.open("x", encoding="utf8") as stream:
            json.dump({k: v.project_code for k, v in docs.items()}, stream)
    return dict(project=project, previous=before, version=version, created=before != version,
                stages={k: v.project_code for k, v in docs.items()})


def evidence(current, version, context):
    """A complete project-total citation pair. No model-supplied values, IDs or math."""
    pairs, offset = [], 0
    while offset is not None and len(pairs) < 2:
        page = current.diagnose(version, offset=offset, limit=100)
        pairs.extend(r for r in page["items"] if r["status"] in ("consistent", "review")
                     and [r[k]["stage"] for k in ("left", "right")] == ["eia", "acceptance"]
                     and all(r[k]["scope"] == "合计" and r[k]["unit"] == "kg" for k in ("left", "right")))
        following = page["next_offset"]
        if following is not None and following <= offset:
            raise ValueError("诊断分页未前进，不能确认汇总口径唯一")
        offset = following
    if len(pairs) != 1:
        return dict(version=version, finding=None, status="needs_evidence",
                    reason="未找到唯一的环评与验收项目装填总量，不能拿排口、单箱数替代")
    pair = pairs[0]
    facts = []
    for side in ("left", "right"):
        source = pair[side]
        idx = current.indexes[source["document"]]
        asset = idx.get(source["asset_id"])
        if not asset:
            raise ValueError("快照中的项目总量缺少原件引文")
        facts.append(dict(project_code=idx.project_code, asset_id=asset.asset_id, quote=asset.text,
                          value=source["value"], unit=source["unit"], field="fill_kg", sha256=idx.source_sha256))
    legal = current.major_change(version)["legal"]
    selected = {k: legal.get("context", {}).get(k) for k in ("region", "industry", "medium", "as_of")}
    selected.update(context or {})
    assumptions = ["仅比较两份文档列示的项目合计。验收报告转引设计值不能认定为实测。"]
    if "sector_list" not in selected:
        selected["sector_list"] = False
        assumptions.append("按无行业专项清单的条件试算，适用性需另核实，不能据此认定法定重大变动。")
    delta = Decimal(str(facts[1]["value"])) - Decimal(str(facts[0]["value"]))
    finding = dict(domain_id="eco_eia", evidence=facts, comparison_scope="project",
                   standard_reference="环办环评函〔2020〕688号 第8条", standard_context=selected,
                   calculation=dict(expression="e1 - e0", result=float(delta), unit="kg"))
    return dict(version=version, finding=finding, status="requires_verify_finding",
                supplementary_ids=pair["supplementary_ids"], assumptions=assumptions)
