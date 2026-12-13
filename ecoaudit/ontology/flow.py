"""Treat vector arrows as observations, and text/figure joins as inferences."""
from __future__ import annotations

from collections import deque
from copy import deepcopy
from pathlib import Path
import re

import networkx as nx

from ecoaudit.asset_graph import extract_asset_graph
from ecoaudit.parser.loader import fingerprint
from ecoaudit.reason.topology import _codes, _processes, _text


_CAPTION = re.compile(r"工艺流程|流程图|产污(?:节点|环节)|图.{0,35}(?:废气|生产|治理|处理|收集|工艺).{0,30}图")


def extract_flow(idx, path) -> dict:
    """Select likely diagram pages from the verified index. Keep the original graph intact."""
    path = Path(path)
    if not idx.source_sha256 or fingerprint(path) != idx.source_sha256:
        raise ValueError("流程图原件与索引版本不符")
    pages = sorted({a.page for a in idx.assets if a.kind in ("TXT", "TBL")
                    and _CAPTION.search(_text(a.text))})
    with path.open("rb") as f:
        is_pdf = f.read(5) == b"%PDF-"
    if not is_pdf:
        return dict(project_code=idx.project_code, document_sha256=idx.source_sha256,
                    nodes=[], edges=[], pages=[], warnings=["未提供可提取原生矢量箭头的 PDF。"])
    # Short stand-alone drawings and uncaptained documents may have no text matches.
    raw = extract_asset_graph(path, idx.project_code, pages or None)
    if raw["document_sha256"] != idx.source_sha256 or fingerprint(path) != idx.source_sha256:
        raise ValueError("流程图提取期间原件已变更")
    return raw


def _entity(node):
    label = _text(node["label"])
    outlet, facility = _codes(label, "DA"), _codes(label, "TA")
    if len(outlet) + len(facility) == 1:
        return ("Outlet", outlet[0]) if outlet else ("Facility", facility[0])
    if not outlet and not facility:
        names = _processes(label)
        if len(names) == 1 and node["kind"] in ("process", "label"):
            return "Process", names[0]
        if not names and node["kind"] == "control":
            return "UnnumberedControl", label
    if outlet or facility or node["kind"] in ("process", "outlet"):
        return "Ambiguous", ""
    return "", ""


def _routes(arrows, entities):
    """Walk directed paths on one page. Never jump through another named process."""
    for source, (kind, process) in entities.items():
        if kind != "Process":
            continue
        queue = deque([(source, "", [source])])
        visited = set()
        while queue:
            u, facility, path = queue.popleft()
            if (u, facility) in visited:
                continue
            visited.add((u, facility))
            for v in arrows.successors(u):
                role, label = entities[v]
                if v in path or role in ("Process", "Ambiguous"):
                    continue
                if role == "Outlet":
                    yield dict(process=process, facility=facility, outlet=label, figure_ids=path+[v])
                elif role != "Facility" or not facility or facility == label:
                    queue.append((v, label if role == "Facility" else facility, path+[v]))


def _compare(routes, rows):
    findings, matched = [], 0
    for route in routes:
        process, facility, outlet = (route[k] for k in ("process", "facility", "outlet"))
        local = [e for e in rows if e["process"] == process]
        compatible = [e for e in local if not facility or not e.get("facility") or e["facility"] == facility]
        if any(e["outlet"] == outlet for e in compatible):
            matched += 1
            continue
        # A common process or TA provides a join key. Do not declare a missing
        # branch a contradiction when the text itself has multiple outlets.
        basis = compatible or local
        unique = len({(e.get("facility"), e["outlet"]) for e in basis}) == 1
        kind = "connection_conflict" if unique else "missing_in_text"
        findings.append(dict(kind=kind, **route,
                             text_outlets=sorted({e["outlet"] for e in basis}),
                             ids=sorted({aid for e in basis for aid in e["ids"]})))
    for row in rows:
        local = [r for r in routes if r["process"] == row["process"]]
        if not local or any(r["outlet"] == row["outlet"] for r in local):
            continue
        if any(r["kind"] == "connection_conflict" and r["process"] == row["process"]
               and row["outlet"] in r["text_outlets"] for r in findings):
            continue
        findings.append(dict(kind="missing_in_diagram", process=row["process"], outlet=row["outlet"],
                             ids=row["ids"], figure_ids=local[0]["figure_ids"]))
    return matched, findings


def add_flow(graph: nx.MultiDiGraph, raw: dict, topology: list[dict]) -> dict:
    """Load L1 anchors and inferred L2 links, then compare only this document's observed rows."""
    code, digest = raw["project_code"], raw["document_sha256"]
    doc = "doc:" + code
    if not digest or doc not in graph or graph.nodes[doc].get("sha256") != digest:
        raise ValueError("流程图与语义图原件指纹不一致")
    rows = [e for e in topology if e.get("document") == code and e.get("status") == "observed"
            and e.get("ids") and e.get("process") and e.get("outlet")]
    labels = {n["id"]: n for n in raw["nodes"] if n["evidence"].get("modality") == "figure_text"}
    arrows = nx.DiGraph()
    arrows.add_nodes_from(labels)
    entities = {key: _entity(n) for key, n in labels.items()}
    for key, n in labels.items():
        ev = deepcopy(n["evidence"])
        node = "figure:" + key
        graph.add_node(node, kind="FlowDiagramNode", layer="L1", document=code, asset_id=key,
                       label=n["label"], sha256=digest, page=ev["page"], evidence=ev)
        graph.add_edge(doc, node, key="contains", relation="contains", status="observed")
        kind, label = entities[key]
        if kind and kind != "Ambiguous":
            target = f"{kind.lower()}:{code}:{label}"
            if kind == "UnnumberedControl":
                target = "unnumbered:" + key
            if kind in ("Facility", "UnnumberedControl"):
                kind = "TreatmentFacility"
            if target not in graph:
                graph.add_node(target, kind=kind, layer="L2", document=code, label=label,
                               stage=graph.nodes[doc].get("stage"))
            graph.add_edge(node, target, key="denotes", relation="denotes", status="inferred", ids=[key])
    count = 0
    for edge in raw["edges"]:
        if edge.get("relation") != "flow_to" or edge.get("status") != "observed":
            continue
        u, v, ev = edge["source"], edge["target"], edge["evidence"]
        if (ev.get("modality") != "vector_arrow" or u not in labels or v not in labels
                or any(labels[k]["evidence"]["page"] != ev.get("page") for k in (u, v))):
            continue
        graph.add_edge("figure:"+u, "figure:"+v, key=f"arrow:{count}", relation="flow_to",
                       status="observed", document=code, evidence=deepcopy(ev))
        arrows.add_edge(u, v)
        count += 1
    routes = list(_routes(arrows, entities))
    for route in routes:
        u, v = f"process:{code}:{route['process']}", f"outlet:{code}:{route['outlet']}"
        graph.add_edge(u, v, key="via:" + "|".join(route["figure_ids"]), relation="diagram_route",
                       status="inferred", ids=route["figure_ids"], facility=route["facility"])
    if not routes or not rows:
        matched = 0
        findings = [dict(kind="insufficient", reason=(
            "未提取到可定位矢量箭头" if not count else
            "缺少工序至明确排口的有向路径" if not routes else "正文缺少同份原件的明确排口关系"))]
        status = "insufficient"
    else:
        matched, findings = _compare(routes, rows)
        status = ("conflict" if any(f["kind"] == "connection_conflict" for f in findings)
                  else "review" if findings else "consistent")
    return dict(document=code, flow_edges=count, nodes=len(labels), routes=len(routes), matched=matched,
                findings=findings, status=status, pages=raw.get("pages", []), warnings=raw.get("warnings", []))
