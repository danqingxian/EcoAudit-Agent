"""Operator-reviewed table layouts, published in the existing graph snapshot store."""
from pathlib import Path
import json

import networkx as nx

from ecoaudit.core.domain_registry import digest
from ecoaudit.ontology.snapshots import SnapshotStore
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.header_inference import learn_layout
from ecoaudit.parser.loader import fingerprint
from ecoaudit.parser.relation_experience import validate
from ecoaudit.parser.relation_reader import observations

PROJECT = "park-table-layouts"


def store(out_dir):
    return SnapshotStore(Path(out_dir) / "park-review" / "table-layouts")


def _profiles(g):
    for _, node in g.nodes(data=True):
        if node.get("kind") == "OntologyProposal" and node["status"] == "approved":
            profile = node["profile"]
            validate(profile)
            if profile["status"] != "approved":
                raise ValueError("正式经验缺少批准状态")
            yield profile


def active(out_dir):
    """Pin one snapshot for an entire upload. No source values enter the parser."""
    db = store(out_dir)
    if not (head := db.head()):
        return None
    profiles = list(_profiles(db.load(head)))
    if profiles:
        return dict(snapshot=head, profiles=profiles, version=digest(profiles))


def status(out_dir):
    """Public projection. Never include actors, source paths, quotes or table values."""
    db = store(out_dir)
    events = db.history()
    head = events[-1]["version"] if events else None
    g = db.load(head) if head else nx.MultiDiGraph()
    profiles = list(_profiles(g))
    return dict(
        version=head or "未发布",
        active=bool(profiles),
        profile_sha256=digest(profiles) if profiles else None,
        pending=sum(d.get("status") == "pending" for _, d in g.nodes(data=True)),
        history=[dict(version=e["version"], action=e["operation"] if e["operation"] == "rollback"
                      else db.load(e["version"]).graph["decision"],
                      previous=e["parent"], timestamp=e["at"]) for e in events[-5:]],
        approval="/approve",
    )


def _candidate(path, code, examples):
    """Derive again at signature time. Reject edited snapshots and unsupported model claims."""
    path = Path(path).resolve(strict=True)
    receipt = fingerprint(path)
    docs = json.loads(path.read_text("utf8"))["documents"]
    selected = [d for d in docs if d["code"] == code]
    if len(selected) != 1 or Path(code).name != code:
        raise ValueError("请选择本次建档的一份原件")
    doc = selected[0]
    source = path.parent / (code + doc["suffix"])
    index = path.parent / (code + ".json")
    if source.parent != path.parent or fingerprint(source) != doc["sha256"] or fingerprint(index) != doc["index_sha256"]:
        raise ValueError("来源原件或索引发生变化")
    idx = AssetIndex.from_json(index)
    if idx.project_code != code:
        raise ValueError("原件与索引不符")
    rows = [r for r in observations(doc, idx) if r["series_group"] in examples]
    profile = learn_layout(doc, idx, examples, reviewer="pending")
    if fingerprint(path) != receipt or set(profile["examples"]) != {r["series_group"] for r in rows}:
        raise ValueError("来源快照或实例不符")
    samples = [
        dict(group=r["series_group"], page=r["page"], label=r["series_label"],
             anchors=[x["ids"][-1] for x in rows if x["series_group"] == r["series_group"]])
        for r in rows if r["series_index"] == 0
    ]
    return dict(path=str(path), receipt=receipt, code=code, profile=profile, samples=samples)


def propose(out_dir, path, code, examples):
    if not isinstance(examples, list) or not 1 <= len(examples) <= 24 or not all(isinstance(k, str) for k in examples):
        raise ValueError("请选择一至二十四组表格实例")
    candidate = _candidate(path, code, examples)
    db = store(out_dir)
    head = db.head()
    graph = db.load(head) if head else nx.MultiDiGraph(project=PROJECT)
    key = "layout-" + digest([candidate["profile"]["source"], candidate["profile"]["examples"]])
    if key in graph:
        raise ValueError("这组表格实例已提交")
    graph.add_node(key, layer="L4", kind="OntologyProposal", relation="TABLE_LAYOUT",
                   status="pending", **candidate)
    graph.graph.update(decision="propose", proposal=key)
    version = db.save(graph, parent=head, actor="Studio", reason="提交已定位的模型读表分组，尚未授权复用")
    return dict(proposal=key, version=version, status="pending")


def _rollback(db, events, graph, actor, reason):
    # Never discard newer unrelated proposals. For an untouched approval the
    # exact previous snapshot is restored and the proposal becomes pending again.
    head = events[-1]["version"]
    for event in reversed(events):
        if event["operation"] != "save":
            continue
        old = db.load(event["version"])
        key = old.graph["proposal"]
        if old.graph["decision"] != "approve" or graph.nodes[key].get("status") != "approved":
            continue
        if event["version"] == head:
            return db.rollback(event["parent"], actor=actor, reason=reason, expected_head=head)
        prior = db.load(event["parent"]).nodes[key]
        graph.nodes[key].clear()
        graph.nodes[key].update(prior)
        graph.graph.update(decision="rollback", proposal=key)
        return db.save(graph, parent=head, actor=actor, reason=reason)
    raise ValueError("当前版本没有可回滚的正式发布")


def decide(out_dir, version, key, action, actor, reason):
    db = store(out_dir)
    events = db.history()
    if not version or not events or version != events[-1]["version"]:
        raise ValueError("审核版本已变化，请刷新")
    if not actor.strip() or not reason.strip() or len(actor) > 100 or len(reason) > 2000:
        raise ValueError("请填写操作人和理由")
    g = db.load(version)
    if action == "rollback":
        return _rollback(db, events, g, actor, reason)
    if (action not in ("approve", "reject") or key not in g or
            g.nodes[key].get("status") != "pending"):
        raise ValueError("无效候选或决定")
    node = g.nodes[key]
    if action == "approve":
        current = _candidate(node["path"], node["code"], node["profile"]["examples"])
        if any(node[k] != v for k, v in current.items()):
            raise ValueError("来源或表头有变化，请重新复核")
        data = dict(current["profile"], status="approved", reviewer_hash=digest(actor))
        data.pop("version")
        node["profile"] = dict(data, version=digest(data))
        validate(node["profile"])
    node.update(status="approved" if action == "approve" else "rejected", actor=actor, reason=reason)
    g.graph.update(decision=action, proposal=key)
    return db.save(g, parent=version, actor=actor, reason=reason)
