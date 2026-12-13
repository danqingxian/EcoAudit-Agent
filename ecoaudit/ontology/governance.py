"""Version-bound semantic proposals. No proposal can replace an observation."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import re

from ecoaudit.evolve.rules import current_version
from .graph_store import add_anchor, digest
from .snapshots import SnapshotStore

KINDS = {"SYNONYM": ("Process","Process"), "TREATED_BY": ("Process","TreatmentFacility"),
         "DERIVES_POLLUTANT": ("Material","Pollutant"), "ALIGNS_WITH": ("Outlet","Outlet")}
RISK = {"SYNONYM": 1, "TREATED_BY": 2, "DERIVES_POLLUTANT": 2, "ALIGNS_WITH": 3}
COST = {"SYNONYM": 1, "TREATED_BY": 2, "DERIVES_POLLUTANT": 2, "ALIGNS_WITH": 3}


def _entity_id(kind, code, name):
    prefix = {"Process":"process","TreatmentFacility":"facility","Outlet":"outlet"}.get(kind,kind.lower())
    return f"{prefix}:{code}:{name}"


def _apply(g, key):
    proposal = g.nodes[key]
    a,b = proposal["endpoints"]
    for endpoint, kind, label in zip((a,b), KINDS[proposal["relation"]], (proposal["source"],proposal["target"])):
        if endpoint not in g:
            if proposal["relation"] == "ALIGNS_WITH":
                raise ValueError("原始排口不存在")
            g.add_node(endpoint, kind=kind, layer="L2", label=label, document=proposal["document"])
        g.add_edge(key,endpoint,relation="proposes",status="inferred")
    g.add_edge(a,b,key=key, relation=proposal["relation"], status="inferred", proposal_id=key,
               decision=proposal["status"], ids=proposal["ids"], confidence=proposal["confidence"])


def alignment_candidates(g, ranked):
    """A cross-stage candidate is never an assertion of as-built identity."""
    for item in ranked:
        left, right = item["left"], item["right"]
        if left not in g or right not in g:
            continue
        docs = [g.nodes[k]["document"] for k in (left,right)]
        yield dict(source=left, target=right, document=docs[0], documents=docs, ids=item["ids"],
                   confidence=max(0., min(1., item["score"])), basis=item["reason"], relation="ALIGNS_WITH",
                   channel="alignment", eligible=item["status"]=="auto", q=item["q"], identity=item["identity"])


def stage_candidates(g, indexes, candidates, *, auto_threshold=.95, risks=None, costs=None):
    """Install high-support rule observations; queue ambiguity rather than deleting evidence."""
    if type(auto_threshold) not in (int,float) or not .95 <= auto_threshold <= 1:
        raise ValueError("自动入图阈值越界")
    risks, costs = {**RISK, **(risks or {})}, {**COST, **(costs or {})}
    counters = Counter()
    for c in candidates:
        relation, code, source, target = (c[k] for k in ("relation","document","source","target"))
        ids = list(dict.fromkeys(c["ids"]))
        documents = c.get("documents", [code])
        confidence = float(c["confidence"])
        if (not ids or relation not in KINDS or source == target or not source or not target
                or not 0 <= confidence <= 1 or code not in documents):
            raise ValueError("无效候选")
        key = "proposal:" + digest([relation, code, source, target])[:32]
        anchors = []
        for aid in ids:
            matches = [indexes[d] for d in documents if d in indexes and indexes[d].exists(aid)]
            if len(matches)!=1:
                raise ValueError("候选没有唯一的原件锚点")
            anchors.append(add_anchor(g,matches[0],aid))
        if {g.nodes[a]["document"] for a in anchors} != set(documents):
            raise ValueError("跨档建议缺少某侧证据")
        channel = c["channel"]
        if key in g:
            # A different excerpt supports the same suggestion. Keep it separate
            # from previously reviewed evidence and never inherit its decision.
            old = g.nodes[key]
            known = set(old["ids"]) | {v["id"] for v in old.get("supplementary", [])}
            for aid, anchor in zip(ids, anchors):
                if aid not in known:
                    old.setdefault("supplementary", []).append(dict(id=aid,channel=channel))
                    g.add_edge(key,anchor,relation="additional_evidence",status="observed")
                    if old["status"] == "pending":
                        old["unlocked"] += 1
                        old["priority"] = round(old["unlocked"]*old["risk"]/old["cost"],6)
            counters["reused"] += 1
            continue
        if relation == "ALIGNS_WITH":
            endpoints = [source, target]
            if not all(v in g and g.nodes[v].get("document")==d for v,d in zip(endpoints,documents,strict=True)):
                raise ValueError("跨阶段实体与编号不符")
            trusted = channel == "alignment" and c.get("eligible") is True
        else:
            endpoints = [_entity_id(kind,code,name) for kind,name in zip(KINDS[relation],(source,target))]
            trusted = channel in {"rule","table","topology","flow"}
        status = "auto" if trusted and confidence >= auto_threshold else "pending"
        cost, risk = float(costs[relation]), float(risks[relation])
        if not math.isfinite(cost) or not math.isfinite(risk) or cost<=0 or risk<0:
            raise ValueError("审核成本或风险无效")
        priority = round(len(anchors)*risk/cost,6)
        g.add_node(key,layer="L4",kind="OntologyProposal",source=source,target=target,endpoints=endpoints,
                   document=code,documents=documents,ids=ids,channel=channel,relation=relation,status=status,
                   priority=priority,confidence=confidence,risk=risk,cost=cost,unlocked=len(anchors),
                   basis=c.get("basis",""), figure_ids=c.get("figure_ids",[]),
                   q=c.get("q"),identity=c.get("identity"),threshold=auto_threshold)
        for anchor in anchors:
            g.add_edge(key,anchor,relation="supported_by",status="observed")
        if status=="auto":
            _apply(g,key)
        counters[status]+=1
    return dict(counters)


def proposal_rows(g, *, include_auto=False):
    rows = []
    for key,node in g.nodes(data=True):
        if node.get("kind")!="OntologyProposal" or (node.get("status")=="auto" and not include_auto):
            continue
        by_id = {g.nodes[b]["asset_id"]:g.nodes[b]["text"] for _,b,e in g.out_edges(key,data=True)
                 if e["relation"] in ("supported_by","additional_evidence")}
        ids = node["ids"] + [v["id"] for v in node.get("supplementary", [])]
        rows.append(dict(node, id=key, ids=ids, project=g.graph["project"], version=g.graph.get("snapshot_version"),
                         excerpts=[by_id[aid][:250] for aid in ids]))
    return sorted(rows,key=lambda r:(r["status"]!="pending", -r["priority"], r["id"]))


def _store(out_dir, bundle):
    if not isinstance(bundle,str) or not re.fullmatch("[0-9a-f]{64}",bundle):
        raise ValueError("图谱项目无效")
    directory = Path(out_dir)/"ontology"/bundle
    if directory.is_symlink():
        raise ValueError("无效图谱目录")
    return SnapshotStore(directory)


def queue_preview(out_dir: Path,limit=50):
    rows = []
    for log in sorted((Path(out_dir)/"ontology").glob("*/history.json")):
        bundle = log.parent.name
        store = _store(out_dir,bundle)
        g = store.load()
        rows.extend(dict(r,bundle=bundle) for r in proposal_rows(g))
    rows.sort(key=lambda r:(r["status"]!="pending",-r["priority"],r["id"]))
    return rows[:max(0,min(500,limit))]


def decide(out_dir, bundle, version, proposal_id, *, decision, actor, reason, metrics=None):
    """One human decision, one child snapshot. Never mutate rule-KG state or original files."""
    store = _store(out_dir,bundle)
    if decision not in ("approve","reject") or not actor.strip() or not reason.strip():
        raise ValueError("需要复核决定、复核人及原因")
    if store.head()!=version or not version:
        raise ValueError("图谱版本已变化，请刷新队列")
    g = store.load(version)
    if g.graph["kg_version"]!=current_version():
        raise ValueError("规则版本变化，需重新核对")
    if proposal_id not in g:
        raise ValueError("无此候选")
    node = g.nodes[proposal_id]
    if node.get("kind")!="OntologyProposal" or node.get("status")!="pending":
        raise ValueError("该候选不可审批")
    from ecoaudit.studio.manual import _read, index_path
    reports = Path(os.environ.get("ECOAUDIT_REPORTS", Path(out_dir).parent/"reports"))
    for code in node["documents"]:
        path = index_path(Path(out_dir),code)
        if path is None:
            raise ValueError("原件索引已缺失")
        doc,_ = _read(path,code,reports)
        for _,anchor,e in g.out_edges(proposal_id,data=True):
            if e["relation"] in ("supported_by","additional_evidence") and g.nodes[anchor]["document"]==code:
                if anchor!=add_anchor(g,doc,g.nodes[anchor]["asset_id"]):
                    raise ValueError("证据版本不一致")
    if metrics is not None:
        if (not isinstance(metrics,dict) or set(metrics)!={"elapsed_ms","clicks"}
                or any(type(value) is not int or value<0 for value in metrics.values())):
            raise ValueError("审核计时无效")
        node["metrics"] = dict(metrics,source="client")
    node.update(status="approved" if decision=="approve" else "rejected",
                actor=actor.strip(),reason=reason.strip(),at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    if decision=="approve":
        _apply(g,proposal_id)
    saved = store.save(g,parent=version,actor=actor,reason=reason)
    return dict(id=proposal_id, version=saved, status=node["status"])


def review_metrics(g):
    rows = proposal_rows(g, include_auto=True)
    measurements = [r["metrics"] for r in rows if r.get("metrics")]
    return dict(status_counts=dict(Counter(r["status"] for r in rows)), measured=len(measurements),
                elapsed_ms=sum(r["elapsed_ms"] for r in measurements) if measurements else None,
                clicks=sum(r["clicks"] for r in measurements) if measurements else None,
                manual_baseline=None, savings=None)
