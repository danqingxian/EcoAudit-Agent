"""VeriGraph tools hosted on a separate MCP endpoint from the original agent."""
from __future__ import annotations

from collections import Counter
import json
import os
from decimal import Decimal
import re

from ecoaudit.core import operations
from ecoaudit.evolve import rules
from ecoaudit.ontology.governance import proposal_rows, stage_candidates
from ecoaudit.ontology.graph_store import compile_ledger
from ecoaudit.ontology.phyreg_aligner import diagnose_ledger
from ecoaudit.reason.builders import build_ledger
from ecoaudit.reason.counterfactual import plan_summary
from ecoaudit.reason.sandbox_cases import CASES
from ecoaudit.scope import DocumentScope

from . import v2_projects as projects, v2_public as public


def _bounds(offset, limit):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("offset 从 0 开始，limit 为 1 至 10 的整数")


def _page(items, offset, limit):
    _bounds(offset, limit)
    return dict(total=len(items), offset=offset, items=items[offset:offset+limit],
                next_offset=offset+limit if offset+limit < len(items) else None)


def _select(row, *keys):
    return {k: row[k] for k in keys if k in row}


def _quantity_anchors(variable, value):
    """The lifecycle adapter appends the target cell after its supporting headers.

    Require a numeric cell and agreement after normalisation. Never substitute a
    neighbouring number just because it agrees with the expected value.
    """
    anchors = variable["anchors"]
    keys = ("asset_id", "chapter", "page", "table")
    last = anchors[-1]
    text = str(last.get("quote", "")).strip()
    units = {"fill_kg": ("t", "1000"), "times_per_year": ("次/年", "1"),
             "ratio": ("kg/t", ".001"), "removed_kg_y": ("t/a", "1000")}
    metric = variable["label"].split()[-1]
    if (metric not in units or not re.search(r"_R\d+C\d+$", last["asset_id"])
            or not re.fullmatch(r"\d+(?:\.\d+)?", text) or value is None
            or Decimal(text)*Decimal(units[metric][1]) != Decimal(str(value))):
        return [_select(a, *keys) for a in anchors[:5]]
    primary = dict(_select(last, *keys), role="value_cell", raw=text, raw_unit=units[metric][0],
                   normalized=value, unit=variable["unit"])
    return [primary] + [dict(_select(a, *keys), role="context") for a in anchors[:-1][-4:]]


def _sandbox_evidence(result):
    values = result["original"]["values"]
    return {k: _quantity_anchors(var, values.get(k)) for k, var in result["variables"].items()
            if var["anchors"]}


def _outlet_summary(physical):
    # The requested annual removal is the load, even when no extra capacity is needed.
    rows = []
    for key, capacity in physical.items():
        if not re.fullmatch(r"capDA\d+", key) or capacity is None:
            continue
        outlet = key[3:]
        demand = physical.get("R" + outlet)
        if demand is not None:
            rows.append(dict(outlet=outlet, unit="kg/年", 年需削减量=demand, 年吸附容量=capacity,
                             额外容量缺口=max(0, demand-capacity), 余量=max(0, capacity-demand)))
    return rows


def _compact(row):
    result = dict(row)
    if "ids" in row:
        result.update(id_count=len(row["ids"]), ids=row["ids"][:5])
    if "residuals" in row:
        result["residuals"] = [_compact(r) for r in row["residuals"][:5]]
    return result


def _proposal(row):
    return _compact(_select(row, "id", "status", "document", "source", "target", "channel",
                            "relation", "confidence", "priority", "ids"))


def _stage(row):
    return dict(stage=row["stage"], status=row["status"], documents=[d["code"] for d in row["documents"]])


def _real_case(host, case, version):
    if case not in CASES:
        raise ValueError("场景限 demo、dahua、huainan")
    session, v = projects.session(host, CASES[case]["eia"], version)
    paths = {k: host._resolve(d.source_pdf) for k, d in session.indexes.items()}
    return session, v, paths


class V2Tools:
    """Host paths and access checks come from the same baseline service implementation."""
    def __init__(self, host):
        self.host = host

    def register(self, mcp):
        for name in V2_NAMES:
            fn = getattr(self, name)
            mcp.tool(name=name, description=fn.__doc__)(fn)

    def v2_archive(self, documents: dict[str, str] | None = None, real_project: str = "") -> dict:
        """跨档建档。documents 按编码映射到 reports 内文件名，或仅传 real_project 为 G1、M1、M2、M3_quote、M3_contract。"""
        if bool(documents) == bool(real_project):
            raise ValueError("仅选 documents 或 real_project")
        if real_project:
            _, indexes, _, _ = public.sources(real_project, self.host.OUT)
        else:
            if len(documents) > 8 or any(code in public.BY_CODE for code in documents):
                raise ValueError("每批最多 8 档，请勿使用已登记的实档编码")
            files = {code: self.host._document(code, file) for code, file in documents.items()}
            indexes = {}
            for code, file in files.items():
                if not (self.host.OUT / f"{code}_assets.json").exists():
                    self.host.t_parse_report(file.name, code)
                idx = self.host._index(code)
                if not idx.source_sha256 or idx.source_pdf != file.name:
                    raise ValueError("已有索引缺少原件摘要或文件名不匹配，不能复用")
                indexes[code] = idx
        return dict(documents=[dict(project_code=k, pages=d.n_pages, assets=len(d.assets),
                                    sha256=d.source_sha256) for k, d in indexes.items()])

    def v2_search(self, project_code: str, keyword: str = "", page: int = 0,
                  offset: int = 0, limit: int = 5, asset_id: str = "") -> dict:
        """按原档编码、关键词、物理页或精确 asset_id 查逐字引文。page=0 不限页，实档仅开放业务核查字段。"""
        _bounds(offset, limit)
        if project_code in public.BY_CODE:
            idx, entries = public.public_assets(project_code, self.host.OUT)
        else:
            idx = self.host._index(project_code)
            entries = idx.assets
        if page < 0 or page > idx.n_pages:
            raise ValueError("物理页超出原件范围")
        query = "".join(keyword.casefold().split())
        hits = [a for a in entries if (not page or a.page == page) and (not asset_id or asset_id == a.asset_id)
                and query in "".join(a.text.casefold().split())]
        rows = _page(hits, offset, limit)
        rows["items"] = [dict(asset_id=a.asset_id, page=a.page, kind=a.kind, quote=a.text,
                              table=a.table, row=a.row, col=a.col) for a in rows["items"]]
        return dict(project_code=idx.project_code, sha256=idx.source_sha256, **rows)

    def v2_build(self, project: str, documents: dict[str, str] | None = None, flow: bool = False) -> dict:
        """建四层图谱。project 为环评编码，documents 将 eia/procurement/permit/acceptance 映射到已建档编码。flow 可补矢量图。"""
        return projects.build(self.host, project, documents, flow)

    def v2_inspect(self, project: str, version: str = "") -> dict:
        """读四层图谱及四阶段缺证摘要。project 为 AEIA、GEIA、HN266、DEMO 或已建项目。version 留空读当前版本。"""
        s, v = projects.session(self.host, project, version)
        result = s.inspect(v)
        flow = result.pop("flow_checks")
        ledger = compile_ledger(s._read(v))
        return dict(result, version=v, head=s.store.head(), claims=len(ledger.claims),
                    stages=[_stage(row) for row in ledger.lifecycle["stages"]],
                    flow_status={code: r["status"] for code, r in flow.items()})

    def v2_flow(self, project: str, version: str = "", offset: int = 0, limit: int = 5) -> dict:
        """核对 PDF 矢量流程箭头和表格工序、设施、排口拓扑。无箭头为证据不足，临时抽取不改快照。"""
        _bounds(offset, limit)
        s, v = projects.session(self.host, project, version)
        g = s._read(v)
        stored = set(g.graph.get("flows", {}))
        flows = projects.diagrams(self.host, s.indexes, g)
        details = [dict(item, document=code) for code, r in flows.items() for item in r["findings"]]
        summary = {code: dict(_select(r, "status", "nodes", "routes", "matched", "flow_edges", "pages"),
                              in_snapshot=code in stored) for code, r in flows.items()}
        return dict(version=v, documents=summary, unavailable=sorted(s.indexes.keys()-flows.keys()),
                    **_page(details, offset, limit))

    def v2_evidence(self, project: str, version: str = "", context: dict | None = None) -> dict:
        """提取跨阶段项目装填总量的原件引文、摘要、差值。将非空 finding 原样传给原 verify_finding，假设不构成合规结论。"""
        s, v = projects.session(self.host, project, version)
        packet = projects.evidence(s, v, context)
        if packet.get("finding") and os.getenv("ECOAUDIT_MCP_PROJECTION") != "study":
            # Independently check the untouched packet before any lossy inter-agent
            # transcription. This certificate cannot validate a rewritten finding.
            proof = self.host.t_verify_finding(finding=packet["finding"])
            packet["source_verification"] = dict(_select(proof, "passed", "checks", "errors"),
                scope="仅核验随附原始 finding。转述、增删或改写后的疑点须重新终审，不能沿用此结果。")
        return packet

    def v2_match(self, project: str, context: dict, standard_id: str = "", version: str = "",
                 offset: int = 0, limit: int = 5) -> dict:
        """六步匹配标准。context 含 region、industry、process、as_of、medium、mode、monitor、pollutant。传 standard_id 可只查一项。"""
        _bounds(offset, limit)
        s, v = projects.session(self.host, project, version)
        r = s.match(v, context, standard_id or None)
        page = _page(r.pop("candidates"), offset, limit)
        return dict(r, version=v, candidates=page.pop("items"), **page)

    def v2_major_change(self, project: str, version: str = "", context: dict | None = None) -> dict:
        """三层重大变动摘要。区分事实、工程筛查、法定要件与缺证。用 v2_change_page 读取各层。"""
        s, v = projects.session(self.host, project, version)
        data = s.major_change(v, context)
        law = data["legal"]
        return dict(version=v, policy_hash=data["policy_hash"], complete=data["coverage"]["complete"],
                    facts=dict(total=len(data["facts"]), by_category=dict(Counter(r["category"] for r in data["facts"]))),
                    screening=dict(total=len(data["screening"]), by_status=dict(Counter(r["status"] for r in data["screening"]))),
                    legal=dict(_select(law, "status", "determination", "reference", "sector_check", "unreviewed"),
                               total=len(law["elements"]), missing_count=len(law["missing"]),
                               missing=law["missing"][:5]))

    def v2_change_page(self, project: str, layer: str = "facts", version: str = "", context: dict | None = None,
                       offset: int = 0, limit: int = 5) -> dict:
        """分页读取重大变动 facts、screening 或 legal。切换层次时保持版本和 context 一致。"""
        _bounds(offset, limit)
        s, v = projects.session(self.host, project, version)
        page = s.change_page(v, layer=layer, context=context, offset=offset, limit=limit)
        for row in page["items"]:
            for side in ("before", "after"):
                if isinstance(row.get(side), dict):
                    row[side] = _compact(row[side])
        return page

    def v2_checks(self, project: str, version: str = "", offset: int = 0, limit: int = 5) -> dict:
        """从快照动态编译 Ledger。无直接约束且有已注册沙盘时，明确按物理态复算并返回假设，冲突优先。"""
        _bounds(offset, limit)
        s, v = projects.session(self.host, project, version)
        page = s.checks(v, offset, limit)
        case = next((name for name, docs in CASES.items() if docs["eia"] == project), None)
        if page["total"] or not case or "sandbox:" + case not in s._read(v):
            return dict(version=v, mode="ledger", **page)
        paths = {k: self.host._resolve(d.source_pdf) for k, d in s.indexes.items()}
        simulation = s.sandbox(v, case, paths, "base")
        checks = sorted(simulation["physical"]["checks"], key=lambda r: r["status"] != "conflict")
        return dict(version=v, mode="sandbox_physical", case=case, assumptions=simulation["assumptions"],
                    gate=_select(simulation["gate"], "checks", "passed"), **_page(checks, offset, limit))

    def v2_evaluate(self, domain_id: str, rule_id: str, facts: dict) -> dict:
        """按已注册领域 DSL 计算。facts 将规则变量名映射到含 value、unit 的对象，只做算术，实档需另做门禁。"""
        try:
            return dict(operations.evaluate(domain_id, rule_id, facts), provenance_verified=False)
        except KeyError as e:
            raise ValueError("未知领域规则或必填字段缺失") from e

    def v2_demo(self, domain_id: str, offset: int = 0, limit: int = 5) -> dict:
        """运行 mfg_bom_audit 或 gov_budget_audit 的合成迁移回归。禁止把结果当成真实原件。"""
        _bounds(offset, limit)
        if domain_id not in ("mfg_bom_audit", "gov_budget_audit"):
            raise ValueError("仅支持已登记的制造和财政合成样例")
        page = _page(operations.run_demo(domain_id), offset, limit)
        for row in page["items"]:
            row.pop("expected")
        return dict(domain_id=domain_id, synthetic=True, **page)

    def v2_review_page(self, project: str, offset: int = 0, limit: int = 5) -> dict:
        """按原件实算 G1、M1、M2、M3_quote 或 M3_contract 分页结果，offset 从 0 起。记录单项 offset 和 review_id。"""
        _bounds(offset, limit)
        return public.review(project, self.host.OUT, offset, limit)

    def v2_verify_review(self, project: str, offset: int, review_id: str = "") -> dict:
        """按项目与单项 offset 从原件重验五关，支持比对 review_id。passed 表示证据与计算复验通过，须另看 calculation.status。"""
        _bounds(offset, 1)
        page = public.review(project, self.host.OUT, offset, 1, excerpts=True)
        if not page["rows"]:
            raise ValueError("核查项序号越界")
        row = page["rows"][0]
        if review_id and row["review_id"] != review_id:
            raise ValueError("核查项版本或编号已变化，请重新读取")
        return dict(row, project=project, domain=page["domain"], documents=page["documents"],
                    limitations=page["limitations"], legal_determination=None)


    def v2_align(self, project: str, version: str = "", offset: int = 0, limit: int = 5,
                 q_min: float = .6, identity_min: float = .8) -> dict:
        """双通道实体对齐。覆盖率 q_min、身份门槛 identity_min 仅影响排序，候选不能替代原始事实。"""
        _bounds(offset, limit)
        if not (0 <= q_min <= 1 and 0 <= identity_min <= 1):
            raise ValueError("门槛须介于 0 和 1")
        s, v = projects.session(self.host, project, version)
        page = s.align(v, offset, limit, q_min, identity_min)
        page["items"] = [_compact(r) for r in page["items"]]
        return dict(version=v, **page)

    def v2_diagnose(self, project: str, version: str = "", offset: int = 0, limit: int = 5) -> dict:
        """Reiter 根因排序。跨档显示 before/after 及补证锚点。DEMO 等单档冲突保留原始证据，结论仅供复核。"""
        _bounds(offset, limit)
        s, v = projects.session(self.host, project, version)
        page = s.diagnose(v, offset, limit)
        if page["total"]:
            return dict(version=v, mode="cross_document", **page)
        # Sandbox extractions may have multiple contradictory observations in one
        # source. The cross-stage graph intentionally does not collapse these.
        first = s.indexes[project]
        ledger = build_ledger(first)
        diagnostic = diagnose_ledger(ledger, first)
        return dict(version=v, mode="source_ledger", document=project, preserved_claims=len(ledger.claims),
                    note=diagnostic["note"], conflicts=diagnostic["conflicts"][:3],
                    **_page(diagnostic["rankings"], offset, limit))

    def v2_sandbox(self, case: str = "demo", mode: str = "base", version: str = "") -> dict:
        """原件沙盘。case 可用 demo、huainan、dahua。demo 可用 mode=upgrade。回传三态、权限及 Pareto 摘要。"""
        s, v, files = _real_case(self.host, case, version)
        result = s.sandbox(v, case, files, mode)
        repair = result["repair"]
        outputs = dict(case=case, mode=mode, version=v, status=result["status"], errors=result["errors"],
                    gate=_select(result["gate"], "checks", "passed"), diagnosis=result["diagnosis"],
                    anchors={k: [_select(a, "asset_id", "chapter", "page", "table")
                                 for a in var["anchors"][:5]]
                             for k, var in result["variables"].items() if var["anchors"]},
                    physical_conflicts=[r for r in result["physical"]["checks"] if r["status"] == "conflict"][:5],
                    assumptions=result["assumptions"], original=result["original"]["values"],
                    physical=result["physical"]["values"], repair=repair["values"] if repair else None,
                    selected=repair["id"] if repair else None,
                    permissions={k: var["permission"] for k, var in result["variables"].items()},
                    cost_basis=result["cost_basis"],
                    pareto=[plan_summary(p, result["cost_basis"]) for p in result["pareto"]],
                    report_only=[plan_summary(p, result["cost_basis"]) for p in result["corrections"]],
                    search=_select(result["search"], "evaluated", "feasible", "complete"),
                    legal_determination=None)

        if os.getenv("ECOAUDIT_MCP_PROJECTION") != "study":
            outlets = _outlet_summary(outputs["physical"])
            if outlets:
                outputs["anchors"] = _sandbox_evidence(result)
                outputs["outlets"] = outlets
            cycles = [dict(plan_id=p["id"], 年更换次数=p["values"]["n"],
                           平均换炭间隔月=p["values"]["cycle"])
                      for p in outputs["pareto"] if {"n", "cycle"} <= p["values"].keys()]
            if cycles:
                outputs["更换安排"] = cycles
        return outputs

    def v2_counterfactual(self, project: str, scenario: dict, version: str = "") -> dict:
        """指定账图变量和 LOCKED、CORRIGIBLE、TUNABLE、DERIVED 权限做假设试算。scenario 由调用者提供，不能签发原件门禁。"""
        s, v = projects.session(self.host, project, version)
        if len(json.dumps(scenario, allow_nan=False)) > 64000:
            raise ValueError("场景过大")
        data = s.counterfactual(v, scenario)
        repair = data["repair"]
        return dict(version=v, status=data["status"], errors=data["errors"], limitations=data["limitations"],
                    cost_basis=data["cost_basis"], repair=plan_summary(repair, data["cost_basis"]),
                    values=repair["values"] if repair else None, provenance_verified=False,
                    pareto=_page(data["pareto"], 0, 5),
                    report_only=[plan_summary(p, data["cost_basis"]) for p in data["report_only"][:5]],
                    search=_select(data["search"], "evaluated", "feasible", "complete"))

    def v2_plan_page(self, case: str = "demo", mode: str = "base", plan_id: str = "", version: str = "",
                     offset: int = 0, limit: int = 5) -> dict:
        """按 v2_sandbox 的 case、mode、version、plan_id 读取全书级联修改。省略 plan_id 读取推荐方案，翻页看 edits.next_offset。"""
        _bounds(offset, limit)
        s, v, files = _real_case(self.host, case, version)
        return s.plan_page(v, case, files, mode=mode, plan_id=plan_id or None, offset=offset, limit=limit)

    def v2_mine(self, project: str, version: str = "", max_chunks: int = 0,
                offset: int = 0, limit: int = 5, enqueue: bool = False) -> dict:
        """规则抽取，max_chunks=1..10 时对盲区调用本机 Nexent 模型。仅传已授权材料。enqueue=true 仅可提交待审，须提供当前完整版本。"""
        from ecoaudit.ontology.mining import mine_candidates
        _bounds(offset, limit)
        if type(max_chunks) is not int or not 0 <= max_chunks <= 10:
            raise ValueError("max_chunks 必须在 0 到 10 之间")
        s, v = projects.session(self.host, project, version)
        if enqueue and (not version or version != s.store.head()):
            raise ValueError("提交待审项必须绑定当前完整版本")
        g = s._read(v)
        model = None
        if max_chunks:
            from scripts.nexent_extraction import NexentExtractor
            model = NexentExtractor()
        mined = mine_candidates(s.indexes, g, llm=model, max_chunks=max_chunks)
        candidates = mined["candidates"]
        changes = {}
        if enqueue:
            if mined["stats"]["llm_errors"]:
                raise ValueError("抽取未完整完成，未提交候选")
            changes = stage_candidates(g, s.indexes, candidates, auto_threshold=1)
            if changes.get("auto"):
                raise ValueError("MCP 不能自动审定实体关系，未保存")
            v = s.store.save(g, parent=v, actor="MCP", reason="原件候选进入人工审核队列")
        page = _page(candidates, offset, limit)
        page["items"] = [_compact(row) for row in page["items"]]
        return dict(version=v, stats=mined["stats"], changes=changes, approval_url=self.host.APPROVAL_URL,
                    **page)

    def v2_proposals(self, project: str, version: str = "", offset: int = 0, limit: int = 5) -> dict:
        """只读查看待审及已处理本体候选。审批只在 /approve 由专家完成。"""
        _bounds(offset, limit)
        s, v = projects.session(self.host, project, version)
        page = s.proposals(v, offset, limit)
        page["items"] = [_proposal(row) for row in page["items"]]
        return dict(version=v, approval_url=self.host.APPROVAL_URL, **page)

    def v2_get_approval_status(self, project: str, version: str = "", proposal_id: str = "") -> dict:
        """只读查询提案及版本状态。可选 proposal_id，禁止代理审批、回滚或代填口令。"""
        s, v = projects.session(self.host, project, version)
        graph = s._read(v)
        rows = proposal_rows(graph, include_auto=True)
        selected = next((_proposal(row) for row in rows if row["id"] == proposal_id), None)
        if proposal_id and selected is None:
            raise ValueError("该版本无此提案")
        return dict(version=v, head=s.store.head(), kg_version=graph.graph["kg_version"],
                    current_kg_version=rules.current_version(), proposal=selected,
                    counts=dict(Counter(row["status"] for row in rows)), approval_url=self.host.APPROVAL_URL,
                    can_approve=False)

    def v2_backscan(self, project: str, version: str = "", kg_version: str = "",
                    offset: int = 0, limit: int = 5) -> dict:
        """仅回扫本项目快照绑定的原件，使用当前或指定已批 kg_version 规则。hits 含相符及缺证项，待核文档数见 review_report_count。"""
        _bounds(offset, limit)
        s, v = projects.session(self.host, project, version)
        graph = s._read(v)
        ledger = compile_ledger(graph)
        approved = [r for r in ledger.lifecycle["semantic"] if r["decision"] == "approved"]
        current = rules.current_version()
        kg = kg_version or current
        if kg == current:
            active = rules.active_rules()
        else:
            if not re.fullmatch(r"KG_v[0-9]+\.[0-9]+", kg):
                raise ValueError("知识库版本格式错误")
            path = rules.SNAP_DIR / kg / "rules__active.json"
            if not path.is_file():
                raise ValueError("该版本无已审批的规则快照")
            entries = json.loads(path.read_text(encoding="utf8"))
            active = [r for r in entries if r.get("status") == "active" and rules.validated(r)[0] == "可提交审批"]
        # _read verified these source hashes against the session. Never discover
        # extra documents by listing the host's shared output directory.
        scope = DocumentScope({node["document"]: node["sha256"]
                               for _, node in graph.nodes(data=True) if node["kind"] == "Document"})
        scan = scope.backscan(s.indexes.__getitem__, active)
        skipped = scan["skipped"]
        return dict(version=v, snapshot_kg=graph.graph["kg_version"], kg_version=kg,
                    active_rules=[r["rule_id"] for r in active], scanned=scan["scanned"],
                    document_count=len(scope.codes), check_counts=scan["counts"],
                    review_report_count=len(scan["review_reports"]),
                    skipped_count=len(skipped), skipped=skipped[:5],
                    approved=_page([_compact(r) for r in approved], offset, limit),
                    hits=_page(scan["records"], offset, limit))


V2_NAMES = tuple(name for name in vars(V2Tools) if name.startswith("v2_"))
