"""One project, one evidence graph, one version shared by Studio and Nexent."""

import os
from pathlib import Path

from ecoaudit.ontology.graph_store import add_anchor
from ecoaudit.ontology.intake_graph import compile_review, review_snapshot
from ecoaudit.ontology.snapshots import SnapshotStore
from ecoaudit.park_review import track
from ecoaudit.parser.document_consistency import findings as consistency
from ecoaudit.review_emissions import assess
from ecoaudit.review_gate import anchors, digest


def _material(rows):
    # Expose arithmetic from the compiled ledger only. Keep the local legacy
    # checklist as a separate record, never certify it as a recalculated claim.
    for x in rows:
        if x["evidence"] and not any(k in x["text"] for k in (" × ", "相加为", " = ")):
            yield x


def build_reviews(projects, documents, indexes, root, previous=()):
    for p in projects:
        docs = [d for d in documents if d["code"] in p["codes"]]
        scoped = {c: indexes[c] for c in p["codes"]}
        g, view = compile_review(docs, scoped)
        issues, refs, coverage = assess(docs, scoped)
        if next((x for x in issues if x["screen"] == "route"), None):
            p["action"] = "请先核对废气来源、排口变更和监测点位，确认适用的工况。" + p["action"]
        group = digest(sorted(p["codes"]))[:20]
        folder = (Path(root) / "graphs" / group).resolve()
        if os.name == "nt" and len(str(folder)) > 175 and folder.drive.endswith(":"):
            folder = Path("\\\\?\\" + str(folder))
        store = SnapshotStore(folder)
        rows = []
        document_checks = [item for d in docs if d.get("structure") for item in consistency(d, scoped[d["code"]])]
        for category, source in (
            ("materials", [*_material(p["checks"]), *document_checks]),
            ("standards", issues),
            ("graph", view["diagnostics"] + view["checks"]),
        ):
            for item in source:
                row = dict(item, category=category, id=f"F{len(rows)+1}")
                row["quote_digest"] = digest(list(anchors(row, scoped)))
                rows.append(row)
                node = "finding:" + row["id"]
                g.add_node(node, layer="L4", kind="ReviewFinding", finding=row)
                g.add_edge("project", node, relation="has_finding", status="observed")
                for e in row["evidence"]:
                    for a in e["ids"]:
                        g.add_edge(
                            node,
                            add_anchor(g, scoped[e["code"]], a),
                            relation="supported_by",
                            status="observed",
                        )
        g.graph["review_references"] = refs
        version = store.save(g, parent=store.head(), actor="intake", reason="新材料与历史档案复核")
        saved = store.load(version)
        replay = review_snapshot(saved)

        # Plan IDs include the final graph hash. Only compare the payloads
        # across the pre-save and post-save versions, never re-use draft IDs.
        def plans(data):
            return [{k: v for k, v in r.items() if k != "id"} for r in data["sandbox"]["plans"]]

        if (
            any(view[k] != replay[k] for k in ("checks", "diagnostics"))
            or plans(view) != plans(replay)
            or view["sandbox"]["status"] != replay["sandbox"]["status"]
        ):
            raise ValueError("图谱复放与初算不一致")
        rows = [saved.nodes["finding:" + r["id"]]["finding"] for r in rows]
        past = [x for x in previous if set(x["codes"]) & set(p["codes"])]
        before = {f["text"] for x in past for f in x.get("audit", {}).get("findings", [])}
        now = {f["text"] for f in rows}
        changes = (
            ["新增核查项：" + s for s in sorted(now - before)]
            + ["原核查项已更新：" + s for s in sorted(before - now)]
            if past
            else ["首次建档，没有先前任务版本。"]
        )
        p["audit"] = dict(
            key="P" + version[:12],
            snapshot=version,
            graph=group,
            metrics=replay["metrics"],
            rankings=[d["hypotheses"] for d in replay["diagnostics"]],
            coverage=coverage,
            references=refs,
            sandbox=replay["sandbox"],
            findings=rows,
            tracking=track(previous, p, rows),
            changes=changes or ["核查结论未变。"],
        )
        p["findings"] = list(dict.fromkeys(p["findings"] + [r["text"] for r in rows]))
    return projects
