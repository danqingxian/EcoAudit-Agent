"""Small agent-facing steps. Mutations require an explicit project and parent version."""
from __future__ import annotations

from time import perf_counter

from .governance import alignment_candidates, stage_candidates, review_metrics, proposal_rows
from .graph_store import compile_ledger, resolve_snapshot, summary
from .mining import mine_candidates
from .phyreg_aligner import align_graph, diagnose_graph


def _page(rows, offset, limit):
    if type(limit) is not int or type(offset) is not int or not 1 <= limit <= 100 or offset < 0:
        raise ValueError("请求的分页范围无效")
    return dict(total=len(rows), items=rows[offset:offset+limit],
                next_offset=offset+limit if offset+limit<len(rows) else None)


class ProjectSession:
    """The server supplies trusted indexes, storage and an optional client. No caller paths or code."""
    def __init__(self, store, indexes, *, llm=None):
        self.store, self.indexes, self.llm = store, indexes, llm

    def _read(self, version):
        g = self.store.load(version)
        expected = {node["document"]:node["sha256"] for _,node in g.nodes(data=True) if node["kind"]=="Document"}
        if expected != {code:doc.source_sha256 for code,doc in self.indexes.items() if doc.project_code==code}:
            raise ValueError("快照原件不匹配")
        return g

    def inspect(self, version=None):
        g = self._read(version)
        return dict(project=g.graph["project"], **summary(g), review=review_metrics(g))

    def match(self, version, context, standard_id=None):
        return resolve_snapshot(self._read(version),context,standard_id)

    def major_change(self, version, context=None):
        from ecoaudit.reason.major_change import assess_major_change
        g = self._read(version)
        sources = [(n["stage"], self.indexes[n["document"]]) for _,n in g.nodes(data=True)
                   if n["kind"] == "Document"]
        return assess_major_change(g, sources, context=context)

    def counterfactual(self, version, scenario):
        """Run an explicit hypothesis. Source-backed cases additionally use the five checks."""
        from ecoaudit.reason.counterfactual import plan_summary, solve_counterfactual
        result = solve_counterfactual(compile_ledger(self._read(version)), scenario)
        return dict(version=version, status=result["status"], errors=result["errors"],
                    limitations=result["limitations"], repair=result["repair"],
                    cost_basis=result["cost_basis"],
                    pareto=[plan_summary(p, result["cost_basis"]) for p in result["pareto"]],
                    report_only=result["corrections"], search=result["search"])

    def sandbox(self, version, case, originals, mode="base"):
        from ecoaudit.reason.sandbox_cases import simulate
        return simulate(self._read(version),self.indexes,originals,case,mode)

    def change_page(self, version, *, layer="facts", context=None, offset=0, limit=5):
        """Stable fact_ids join paged facts, screening and checklist elements."""
        r = self.major_change(version,context)
        rows = {"facts":r["facts"],"screening":r["screening"],"legal":r["legal"]["elements"]}
        if layer not in rows:
            raise ValueError("未知变动核查层")
        return dict(version=version,layer=layer,policy_hash=r["policy_hash"],
                    complete=r["coverage"]["complete"], applicability=r["legal"]["status"],
                    determination=r["legal"]["determination"], **_page(rows[layer],offset,limit))

    def plan_page(self, version, case, originals, *, mode="base", plan_id=None, offset=0, limit=5):
        """Compact proof with one selected alternative. The host supplies trusted originals."""
        from ecoaudit.reason.counterfactual import plan_summary
        r = self.sandbox(version,case,originals,mode)
        plans = r["pareto"] + r["corrections"]
        selected = r["repair"] if plan_id is None else next((p for p in plans if p["id"]==plan_id),None)
        if plan_id is not None and not selected:
            raise ValueError("方案不在当前场景和图谱版本内")
        return dict(version=version,status=r["status"],errors=r["errors"],assumptions=r["assumptions"],
                    checks=r["gate"]["checks"],original=r["original"]["values"],physical=r["physical"]["values"],
                    selected=selected["id"] if selected else None, values=selected["values"] if selected else None,
                    cost_basis=r["cost_basis"], choices=[plan_summary(p, r["cost_basis"]) for p in plans],
                    edits=_page(selected["blast_radius"] if selected else [],offset,limit))

    def checks(self, version, offset=0, limit=20):
        return _page(compile_ledger(self._read(version)).checks(), offset, limit)

    def align(self, version, offset=0, limit=20, q_min=.6, identity_min=.8):
        ranked = align_graph(self._read(version),q_min=q_min,identity_min=identity_min)
        return _page(ranked,offset,limit)

    def diagnose(self, version, offset=0, limit=20):
        result = diagnose_graph(self._read(version),self.indexes)
        return dict(preserved_claims=result["preserved_claims"], **_page(result["comparisons"],offset,limit))

    def mine(self, version, max_chunks=0, offset=0, limit=20):
        if max_chunks and self.llm is None:
            raise ValueError("请配置抽取模型或将 max_chunks 设为零")
        data = mine_candidates(self.indexes, self._read(version),llm=self.llm,max_chunks=max_chunks)
        return dict(stats=data["stats"], **_page(data["candidates"],offset,limit))

    def proposals(self, version, offset=0, limit=20):
        return _page(proposal_rows(self._read(version)),offset,limit)

    def expand(self, version, *, max_chunks=0, auto_threshold=.95):
        """Re-extract from source only. Never accept an LLM/client's own eligibility or score."""
        if max_chunks and self.llm is None:
            raise ValueError("未配置候选模型")
        g = self._read(version)
        if version != self.store.head():
            raise ValueError("只能从当前版本扩充")
        start = perf_counter()
        data = mine_candidates(self.indexes, g, llm=self.llm, max_chunks=max_chunks)
        return self._install(g, data, start, auto_threshold)

    def _install(self, g, data, start, auto_threshold):
        parent = g.graph["snapshot_version"]
        original = compile_ledger(g)
        changes = stage_candidates(g,self.indexes,data["candidates"],auto_threshold=auto_threshold)
        ranked = align_graph(g)
        best = [r for r in ranked if r["rank"] == 1]
        links = stage_candidates(g,self.indexes,alignment_candidates(g,best),auto_threshold=auto_threshold)
        updated = compile_ledger(g)
        if original.claims != updated.claims or original.checks() != updated.checks():
            raise ValueError("候选不能改写原件或改变已绑定的硬约束")
        new = self.store.save(g,parent=parent, actor="PhyReg-Onto", reason="候选分流，待审关系仅入队")
        return dict(version=new, previous=parent, stats=data["stats"], changes=changes,
                    alignment=links, review=review_metrics(g), seconds=round(perf_counter()-start,3))
