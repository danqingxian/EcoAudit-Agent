"""Content-addressed project graphs, append-only transitions and portable exports.

The hash chain detects damaged data. It is not a signature against a writer with
access to the whole store. A rollback moves only this store's graph pointer.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import quote

import networkx as nx

from ecoaudit.evolve import rules


def _pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _digest(value):
    return hashlib.sha256(_pack(value).encode("utf8")).hexdigest()


def _payload(g, *, snapshot=False):
    if not isinstance(g, nx.MultiDiGraph) or not isinstance(g.graph.get("project"), str) or not g.graph["project"].strip():
        raise ValueError("快照需要项目标识和有向多重图")
    meta = dict(g.graph)
    ignored = set()
    if snapshot:
        # Version annotations are projections of history. Hashing them again
        # would give a new version on every load-save round trip.
        meta.pop("snapshot_version", None)
        meta.setdefault("kg_version", rules.current_version())
        ignored = {n for n, d in g.nodes(data=True) if d.get("_version_annotation") is True
                   and d.get("kind") == "SnapshotVersion" and str(n).startswith("snapshot:vg:")}
    nodes = []
    for n, data in g.nodes(data=True):
        if n in ignored:
            continue
        if not isinstance(n, str) or (snapshot and n.startswith("snapshot:vg:")):
            raise ValueError("节点 ID 必须为字符串且不能占用版本编号")
        nodes.append(dict(id=n, attrs=data))
    edges = []
    for src, dst, key, data in g.edges(keys=True, data=True):
        if src in ignored or dst in ignored:
            continue
        if type(key) not in (str, int):
            raise ValueError("边的键必须是字符串或整数")
        edges.append(dict(source=src, target=dst, key=key, attrs=data))
    nodes.sort(key=lambda n: n["id"])
    edges.sort(key=lambda e: (e["source"], e["target"], _pack(e["key"])))
    return {"graph": meta, "nodes": nodes, "edges": edges}


@contextmanager
def _writer(root):
    """Serialize the parent check and head update across local processes."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".writer.lock").open("a+b") as fh:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield  # closing the handle releases the lock, including on exceptions


class SnapshotStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.log = self.root / "history.json"

    def history(self) -> list[dict]:
        if not self.log.is_file():
            return []
        events = json.loads(self.log.read_text(encoding="utf8"))
        if not isinstance(events, list) or not events:
            raise ValueError("快照审计记录损坏")
        last = previous = None
        for event in events:
            if (event.get("previous") != previous or event.get("parent") != last
                    or event["project"] != events[0]["project"]
                    or not re.fullmatch(r"[0-9a-f]{64}", event["version"])
                    or _digest({k: v for k, v in event.items() if k != "hash"}) != event["hash"]):
                raise ValueError("快照审计链校验失败")
            previous, last = event["hash"], event["version"]
        return events

    def head(self) -> str | None:
        events = self.history()
        return events[-1]["version"] if events else None

    def _read(self, version, project):
        if not isinstance(version, str) or not re.fullmatch(r"[0-9a-f]{64}", version):
            raise ValueError("快照编号无效")
        body = json.loads((self.root / (version + ".json")).read_text(encoding="utf8"))
        if _digest(body) != version or body["graph"]["project"] != project:
            raise ValueError("快照内容或项目不一致")
        return body

    def _record(self, events, meta, version, op, actor, reason):
        if not all(isinstance(value, str) and value.strip() for value in (actor, reason)):
            raise ValueError("版本操作需要操作人和原因")
        event = dict(operation=op, project=meta["project"], kg_version=meta["kg_version"],
                     version=version, parent=events[-1]["version"] if events else None,
                     at=datetime.now(timezone.utc).isoformat(), actor=actor, reason=reason,
                     previous=events[-1]["hash"] if events else None)
        event["hash"] = _digest(event)
        rules.write_json(self.log, [*events, event])

    @rules.serialized
    def save(self, g: nx.MultiDiGraph, *, parent: str | None = None,
             actor="system", reason="保存本体快照") -> str:
        body = _payload(g, snapshot=True)
        version = _digest(body)
        project = body["graph"]["project"]
        with _writer(self.root):
            events = self.history()
            head = events[-1]["version"] if events else None
            if head:
                if events[-1]["project"] != project:
                    raise ValueError("不能覆盖其他项目的快照")
                self._read(head, project)
                if version == head:
                    return version
            if head != parent or g.graph.get("snapshot_version", parent) != parent:
                raise ValueError("父版本已变化，请刷新并重新审核")
            path = self.root / (version + ".json")
            if not path.exists():
                rules.write_json(path, body)
            self._read(version, project)
            self._record(events, body["graph"], version, "save", actor, reason)
        return version

    def load(self, version=None) -> nx.MultiDiGraph:
        events = self.history()
        if not events:
            raise FileNotFoundError("尚无本体快照")
        if version is None:
            version = events[-1]["version"]
        # The first creation fixes the lineage even if a prior graph is restored.
        creation = {}
        for event in events:
            creation.setdefault(event["version"], event)
        if not isinstance(version, str) or version not in creation:
            raise ValueError("未找到本项目快照")
        body = self._read(version, events[0]["project"])
        g = nx.MultiDiGraph()
        g.graph.update(body["graph"], snapshot_version=version)
        for node in body["nodes"]:
            g.add_node(node["id"])
            g.nodes[node["id"]].update(node["attrs"])
        for edge in body["edges"]:
            triplet = edge["source"], edge["target"], edge["key"]
            g.add_edge(*triplet)
            g.edges[triplet].update(edge["attrs"])
        while version:
            record = creation[version]
            key = "snapshot:vg:" + version
            g.add_node(key, layer="L4", kind="SnapshotVersion", version=version,
                       kg_version=record["kg_version"], _version_annotation=True)
            version = record["parent"]
            if version:
                g.add_edge(key, "snapshot:vg:" + version, relation="PARENT_VERSION", status="observed")
        return g

    @rules.serialized
    def rollback(self, version, *, actor, reason, expected_head=None) -> str:
        with _writer(self.root):
            events = self.history()
            if expected_head is not None and (not events or events[-1]["version"] != expected_head):
                raise ValueError("待回滚的快照已变化")
            if not any(e["version"] == version for e in events):
                raise ValueError("不能回滚到未知或其他项目版本")
            body = self._read(version, events[0]["project"])
            if events[-1]["version"] != version:
                self._record(events, body["graph"], version, "rollback", actor, reason)
            return version


def export_jsonld(g) -> dict:
    """Use @json for arbitrary nested evidence. Parallel edges keep their separate identities."""
    data = _payload(g)
    scope = "urn:verigraph:" + _digest(data)
    prefix = scope + ":node:"
    nodes = [{"@id": prefix + quote(n["id"], safe=""), "@type": "Entity",
              "nodeId": n["id"], "attributes": n["attrs"]} for n in data["nodes"]]
    edges = [{"@id": scope + ":edge:" + _digest(e), "@type": "Relation",
              "source": prefix + quote(e["source"], safe=""), "target": prefix + quote(e["target"], safe=""),
              "edgeKey": e["key"], "attributes": e["attrs"]} for e in data["edges"]]
    return {"@context": {"@version": 1.1, "@vocab": "urn:verigraph:ontology:",
                         "attributes": {"@type": "@json"}, "source": {"@type": "@id"}, "target": {"@type": "@id"}},
            "@id": scope, "attributes": data["graph"], "@graph": nodes + edges}


def export_cypher(g) -> dict:
    """Fixed Cypher text with parameterized labels, ids and nested data serialized to JSON."""
    data = _payload(g)
    params = {"scope": _digest(data), "metadata": _pack(data["graph"]),
              "nodes": [dict(id=n["id"], layer=n["attrs"].get("layer"), kind=n["attrs"].get("kind"),
                             attrs=_pack(n["attrs"])) for n in data["nodes"]],
              "edges": [dict(source=e["source"], target=e["target"], key=_pack(e["key"]),
                             relation=e["attrs"].get("relation"), attrs=_pack(e["attrs"])) for e in data["edges"]]}
    query = """MERGE (g:VGGraph {scope:$scope}) SET g.metadata=$metadata
UNWIND $nodes AS node
MERGE (n:VGNode {scope:$scope, id:node.id})
SET n.layer=node.layer, n.kind=node.kind, n.attrs=node.attrs
MERGE (g)-[:CONTAINS]->(n)
WITH count(*) AS nodes
UNWIND $edges AS edge
MATCH (a:VGNode {scope:$scope, id:edge.source}), (b:VGNode {scope:$scope, id:edge.target})
MERGE (a)-[r:VGRelation {key:edge.key}]->(b)
SET r.relation=edge.relation, r.attrs=edge.attrs
RETURN count(*) AS edges"""
    return dict(query=query, parameters=params)
