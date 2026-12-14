"""Source references enter once. Each ledger is rebuilt exclusively from graph nodes and edges."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from pathlib import Path

import networkx as nx

from ecoaudit.core.domain_registry import digest, load_domain
from ecoaudit.core.declarative_dsl import compile_rule
from ecoaudit.evolve.rules import current_version
from ecoaudit.reason.ledger import Ledger


def anchor_id(code, aid):
    return f"anchor:{code}:{aid}"


def _edge(g, a, b, relation, status="observed", **data):
    if a not in g or b not in g:
        raise ValueError("语义边缺少端点")
    g.add_edge(a, b, relation=relation, status=status, **data)


def add_anchor(g, idx, aid):
    """Reference only an asset in the supplied version. Never mutate source objects."""
    code = idx.project_code
    doc, key = "doc:"+code, anchor_id(code, aid)
    if g.nodes[doc]["sha256"] != idx.source_sha256:
        raise ValueError("原件版本不符")
    asset = idx.get(aid)
    if not asset:
        raise ValueError("原件锚点缺失")
    if key not in g:
        section = f"section:{code}:{asset.page}"
        if section not in g:
            g.add_node(section, layer="L1", kind="Section", page=asset.page, document=code)
            _edge(g, doc, section, "contains")
        g.add_node(key, layer="L1", kind="TableCell" if asset.kind == "CELL" else "EvidenceAnchor",
                   asset_id=aid, page=asset.page, document=code, asset_type=asset.kind, text=asset.text,
                   bbox=list(asset.bbox or []), table=asset.table, row=asset.row, col=asset.col)
        _edge(g, section, key, "contains")
    elif g.nodes[key]["text"] != asset.text:
        raise ValueError("锚点内容漂移")
    return key


def _seed(g, seed):
    g.graph["standards_version"] = digest(seed)
    g.graph["seed_metadata"] = deepcopy({k:v for k,v in seed.items() if k != "standards"})
    for seq, std in enumerate(seed["standards"]):
        key = "standard:"+std["id"]
        g.add_node(key, layer="L3", kind="StandardDoc",
                   **{k: v for k, v in std.items() if k not in {"clauses","exclusions","kind"}},
                   standard_kind=std.get("kind"), seq=seq)
        if previous := std.get("supersedes"):
            earlier = "standard:" + previous
            if earlier not in g:
                g.add_node(earlier, layer="L3", kind="StandardDoc", id=previous, historical=True)
            _edge(g, key, earlier, "SUPERSEDES", effective=std["start"])
        for ordinal, item in enumerate(std.get("clauses", [])):
            nid = key + ":" + str(item["id"]) + ":" + str(ordinal)
            g.add_node(nid, layer="L3", kind="LimitClause", clause=deepcopy(item), seq=ordinal)
            _edge(g, key, nid, "contains")
        for i, exclusion in enumerate(std.get("exclusions", [])):
            nid = key + ":exclude:" + str(i)
            g.add_node(nid, layer="L3", kind="ExclusionCondition", condition=deepcopy(exclusion), seq=i)
            _edge(g, key, nid, "excludes")
    for link in seed.get("relations", []):
        a, b = ("standard:" + link.get(name, "") for name in ("source", "target"))
        if a in g and b in g:
            _edge(g, a, b, link["type"], conditions=link.get("conditions"))


def _project_graph(domain, project, docs):
    g = nx.MultiDiGraph(project=project, domain_id=domain.id, domain_version=domain.version,
                          kg_version=current_version(), format_version=1)
    g.add_node("project", layer="L2", kind="Project", label=project)
    for order, (stage, doc) in enumerate(docs):
        code = doc.project_code
        g.add_node("doc:"+code, layer="L1", kind="Document", document=code, stage=stage, order=order,
                   sha256=doc.source_sha256, pages=doc.n_pages)
        _edge(g, "project", "doc:"+code, "documented_by")
    return g


def resolve_snapshot(g, context, standard_id=None):
    """Reconstruct the catalog from this graph, even after changes to the installed package."""
    from .standard_resolver import resolve_catalog
    seed = deepcopy(g.graph["seed_metadata"])
    standards = seed["standards"] = []
    for key, node in _nodes(g, "StandardDoc"):
        if node.get("historical"):
            continue
        std = {k:v for k,v in node.items() if k not in {"layer","kind","standard_kind","seq"}}
        std["kind"] = node["standard_kind"]
        children = sorted((g.nodes[v] for v in g.successors(key)), key=lambda n:n.get("seq",0))
        std["clauses"] = [n["clause"] for n in children if n["kind"] == "LimitClause"]
        std["exclusions"] = [n["condition"] for n in children if n["kind"] == "ExclusionCondition"]
        standards.append(std)
    if digest(seed) != g.graph["standards_version"]:
        raise ValueError("法规子图与种子版本不一致")
    return resolve_catalog(seed, context, standard_id)


def _variable(g, doc, r, seq):
    key, address = r["var"], r["address"]
    g.add_node(key, layer="L2", kind="Quantity", label=r["label"], unit=r["unit"], address=deepcopy(address))
    oid = f"observation:{seq}"
    g.add_node(oid, layer="L2", kind="Observation", seq=seq, **deepcopy({
        k: v for k,v in r.items() if k not in {"var","address","ids","period_ids","label","unit"}}))
    _edge(g, oid, key, "reports")
    for name in ("ids","period_ids"):
        for i, aid in enumerate(r.get(name, [])):
            _edge(g, oid, add_anchor(g, doc, aid), "supported_by", field=name, order=i)
    loc = address.get("outlet") or address.get("facility")
    identity = ("outlet:" if address.get("outlet") else "facility:")+doc.project_code+":"+str(loc)
    _edge(g, key, identity if loc and identity in g else "project", "scoped_to")


def _operator(g, seq, cid, rule, aliases):
    key = "rule:"+cid
    g.add_node(key, layer="L4", kind="ConstraintOperator", cid=cid, seq=seq, rule=deepcopy(rule))
    for name, vid in aliases.items():
        _edge(g, key, vid, "binds", alias=name)


def build_graph(documents, *, flows=None):
    from ecoaudit.reason.lifecycle import parse_lifecycle
    items = list(documents.items() if hasattr(documents, "items") else documents)
    return _materialize(items, parse_lifecycle(items), flows=flows)


def _materialize(items, parsed, *, flows=None, bind=None, pin_review=True):
    """Persist one validated set of observations, without a second document extraction."""
    from domains.eco_eia.rules import bind_constraints
    from ecoaudit.reason.lifecycle import _key
    from ecoaudit.ontology.standard_resolver import load_seed
    domain = load_domain("eco_eia")
    g = _project_graph(domain, parsed["project"], items)
    indexes = {d.project_code: d for _, d in items}
    for slot in parsed["stages"]:
        for doc in slot["documents"]:
            if "cover" in doc:
                node = "doc:" + doc["code"]
                g.nodes[node]["cover"] = deepcopy(doc["cover"])
                for aid in doc["cover"]["ids"]:
                    _edge(g, node, add_anchor(g, indexes[doc["code"]], aid), "scope_evidence")
    for code, aids in parsed["project_evidence"].items():
        for aid in aids:
            _edge(g, "project", add_anchor(g, indexes[code], aid), "identity_evidence")
    for i, edge in enumerate(parsed["topology"]):
        code = edge["document"]
        chain = []
        for name, kind in (("process","Process"), ("facility","TreatmentFacility"), ("outlet","Outlet")):
            if not edge.get(name):
                continue
            nid = name+":"+code+":"+edge[name]
            g.add_node(nid, layer="L2", kind=kind, label=edge[name], document=code, stage=edge["stage"])
            chain.append(nid)
        observed = edge["status"] == "observed"
        for a, b in zip(chain, chain[1:]):
            _edge(g, a, b, "routes_to", "observed" if observed else "inferred", ids=edge["ids"])
        # The association is a hyperedge. A shared outlet can carry multiple processes.
        association = f"route:{i}"
        g.add_node(association, layer="L2", kind="Route", seq=i, **deepcopy(edge))
        for nid in chain:
            _edge(g, association, nid, "participant", "observed" if observed else "inferred")
        for aid in edge["ids"]:
            _edge(g, association, add_anchor(g, indexes[code], aid), "supported_by")
    for link in parsed["links"]:
        a, b = ["outlet:"+code+":"+link["outlet"] for code in link["documents"]]
        _edge(g, a, b, "candidate_same_as", "inferred", evidence=deepcopy(link))
    for i, r in enumerate(parsed["observations"]):
        _variable(g, indexes[r["document"]], r, i)
    binder = bind or bind_constraints
    for i, (cid, rule, aliases) in enumerate(binder(parsed["observations"], domain, _key)):
        _operator(g, i, cid, rule, aliases)
    _seed(g, load_seed())
    g.graph["flows"] = {}
    for raw in flows or ():
        from ecoaudit.ontology.flow import add_flow
        code = raw["project_code"]
        g.graph["flows"][code] = add_flow(g, raw, [e for e in parsed["topology"] if e["document"]==code])
    if pin_review and {"eia","acceptance"} <= {stage for stage,_ in items}:
        from ecoaudit.reason.major_change import pin_major_change
        pin_major_change(g,items)
    return g


def _nodes(g, kind):
    return sorted(((k,v) for k,v in g.nodes(data=True) if v.get("kind")==kind),
                  key=lambda row: row[1].get("seq", row[1].get("order", 0)))


def compile_ledger(g, ledger=None):
    """Only pinned, typed graph relations supply claims and executable operators."""
    from ecoaudit.reason.lifecycle import STAGES
    ledger = ledger if ledger is not None else Ledger("lifecycle")
    stages = {k: dict(stage=k, label=v, status="missing", documents=[]) for k,v in STAGES.items()}
    pending, records, routes, links, anchors = [], [], [], [], {}
    for _, doc in _nodes(g, "Document"):
        slot = stages.get(doc["stage"])
        value = dict(code=doc["document"], sha256=doc["sha256"])
        if "cover" in doc:
            value["cover"] = deepcopy(doc["cover"])
        if slot:
            slot["documents"].append(value)
            slot["status"] = "available"
        else:
            pending.append(value)
    for a,b,e in g.edges(data=True):
        if e.get("relation") == "identity_evidence":
            anchor = g.nodes[b]
            anchors.setdefault(anchor["document"], []).append(anchor["asset_id"])
        if e.get("relation") == "candidate_same_as":
            links.append(deepcopy(e["evidence"]))
    for _, route in _nodes(g, "Route"):
        routes.append(deepcopy({k:v for k,v in route.items() if k not in {"layer","kind","seq"}}))
    for vid, node in _nodes(g, "Quantity"):
        ledger.var(vid, node["label"], node["unit"])
        ledger.vars[vid].address = deepcopy(node["address"])
    for oid, node in _nodes(g, "Observation"):
        outgoing = list(g.out_edges(oid, data=True))
        vid, = [v for _,v,e in outgoing if e["relation"]=="reports"]
        var = ledger.vars[vid]
        row = deepcopy({k:v for k,v in node.items() if k not in {"layer","kind","seq"}})
        row.update(var=vid, label=var.label, unit=var.unit, address=var.address, ids=[], period_ids=[])
        for _,key,edge in sorted(outgoing, key=lambda x: x[2].get("order", 0)):
            if edge["relation"] != "supported_by":
                continue
            asset = g.nodes[key]
            if asset["document"] != node["document"] or var.address["document"] != node["document"]:
                raise ValueError("原件与变量归属不一致")
            row[edge["field"]].append(asset["asset_id"])
            if edge["field"] == "ids":
                ledger.observe(vid,node["value"],asset["asset_id"],asset["page"],
                               "param_table" if asset["asset_type"]=="CELL" else "text",asset["text"][:90])
        if not row["ids"]:
            raise ValueError("没有原文的观测不能进入账图")
        records.append(row)
    for key, node in _nodes(g, "ConstraintOperator"):
        bindings = {e["alias"]:v for _,v,e in g.out_edges(key,data=True) if e["relation"]=="binds"}
        if not compile_rule(ledger,node["rule"],bindings,cid=node["cid"]):
            raise ValueError("图谱约束缺少变量")
    semantic = [dict(source=a, target=b, relation=e["relation"], decision=e["decision"],
                     ids=e["ids"]) for a,b,e in g.edges(data=True)
                if e.get("decision") in ("approved","auto") and "proposal_id" in e]
    ledger.lifecycle = dict(project=g.graph["project"], project_evidence=anchors, stages=list(stages.values()),
                            pending=pending, topology=routes, links=links, observations=records,
                            semantic=semantic, **summary(g))
    return ledger


def summary(g):
    return dict(domain_id=g.graph["domain_id"], domain_version=g.graph["domain_version"],
                kg_version=g.graph["kg_version"], snapshot_version=g.graph.get("snapshot_version"),
                standards_version=g.graph.get("standards_version"), flow_checks=deepcopy(g.graph.get("flows", {})),
                layers=dict(Counter(n["layer"] for _,n in g.nodes(data=True))), edges=g.number_of_edges())


def workspace(out_dir, documents):
    from .snapshots import SnapshotStore
    key = digest(sorted((stage, idx.project_code) for stage,idx in documents.items()))
    return SnapshotStore(Path(out_dir) / "ontology" / key)


def replay(documents, store, version=None):
    """A historical read never silently switches the source document set."""
    g = store.load(version)
    stored = {(n["stage"], n["document"], n["sha256"]) for _,n in _nodes(g, "Document")}
    if stored != {(stage, doc.project_code, doc.source_sha256) for stage,doc in documents.items()}:
        raise ValueError("快照不对应本次原件")
    return compile_ledger(g)
