"""Read-only park review over a server-bound Studio revision.

A notice excerpt suggests questions, never a new active rule. No client parameter
is a document path, a document allowlist, a rule definition or an approval.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from pathlib import Path
import hashlib
import json
import re

import networkx as nx

from ecoaudit.evolve import rules
from ecoaudit.evolve.evidence import compact, run_rule
from ecoaudit.ontology.mining import mine_candidates, _residual
from ecoaudit.scope import DocumentScope, Loader

_PAGE = 5


def _check_offset(offset):
    if type(offset) is not int or offset < 0:
        raise ValueError("分页起点须为非负整数")


def _page(rows, offset):
    return dict(
        total=len(rows),
        items=rows[offset : offset + _PAGE],
        next_offset=offset + _PAGE if offset + _PAGE < len(rows) else None,
    )


def _evidence(idx, asset_id, term=""):
    """Return a verbatim span, even when the matching text contains whitespace."""
    a = idx.get(asset_id)
    if not a or not 1 <= a.page <= idx.n_pages:
        raise ValueError("线索缺少可复查的原件位置")
    start, end = 0, 140
    if term:
        match = re.search(r"\s*".join(map(re.escape, compact(term))), a.text, re.I)
        if match:
            start, end = max(0, match.start() - 35), match.end() + 65
    return dict(
        asset_id=asset_id,
        page=a.page,
        quote=a.text[start:end],
        ocr=a.kind.startswith("OCR") or "_OCR_" in asset_id,
    )


def _targets(state, scope):
    """Validate the *whole* manifest before opening the first document."""
    docs = {d["code"]: d for d in state["documents"]}
    if (
        len(docs) != len(state["documents"])
        or set(docs) != set(scope.codes)
        or any(d["sha256"].lower() != scope.digests[c] for c, d in docs.items())
    ):
        raise ValueError("待回查的材料与授权范围不符")
    owners = {}
    for project in state["projects"]:
        for code in project["codes"]:
            scope.require(code)
            if code in owners:
                raise ValueError("同一材料对应多个项目，请先确认归属")
            owners[code] = project
    return docs, owners


PARK_REGISTRY = Path(__file__).resolve().parents[1] / "out" / "park-review" / "rulebook"


def _published():
    """Read only the dedicated park approval store. Never switch process-wide KG globals."""
    registry = PARK_REGISTRY / "rules"
    version_file = PARK_REGISTRY / "kg_version.json"
    if not version_file.exists():
        if (registry / "active.json").exists():
            raise ValueError("园区规则版本缺失，暂停回查")
        return "KG_v0.1", []
    version = json.loads(version_file.read_text("utf8"))
    log, current = version["log"], version["version"]
    if not log or log[-1]["to"] != current:
        raise ValueError("园区规则版本日志不完整")
    approvals = json.loads((registry / "approvals.json").read_text("utf8"))
    entries = json.loads((registry / "active.json").read_text("utf8"))
    for r in entries:
        rid, pid = r["rule_id"], r["source"]["id"]
        if not re.fullmatch("[A-Za-z0-9_-]{1,100}", pid):
            raise ValueError("提案编号异常")
        prop = json.loads((registry / "proposals" / (pid + ".json")).read_text("utf8"))
        record = next((a for a in reversed(approvals)
                       if a.get("decision") == "approve" and a["proposal_id"] == pid
                       and rid in a["rules"] and a["approver"] == r.get("approved_by")), None)
        if (not record or r.get("status") != "active" or rules.validated(r)[0] != "可提交审批"
                or prop["status"] not in ("approved", "partially_approved", "closed")
                or not any(c.get("approved") and c["rule_id"] == rid and c["digest"] == rules._digest(r)
                           for c in prop["rules"])
                or not any(x["to"] == record["kg_to"] and x["change"] == f"新增规则 {rid}" for x in log)):
            raise ValueError("园区规则与提案、审批记录或快照不一致")
        r["approval_record"] = record["record_id"]
    if version != json.loads(version_file.read_text("utf8")):
        raise ValueError("园区规则版本已变更，请重新核查。")
    return current, entries


def _plan(keyword, version, park_registry=False):
    if not isinstance(keyword, str) or len(keyword) > 600 or not isinstance(version, str):
        raise ValueError("请提供不超过 600 字的通报摘录或关键词")
    if keyword and not keyword.strip():
        raise ValueError("请输入有效关键词")
    if keyword:
        if version:
            raise ValueError("关键词预查和已生效规则回查请分开执行")
        key = "preview-" + hashlib.sha256(keyword.encode()).hexdigest()[:12]
        # Do not persist drafts or fetch external material on a user's behalf.
        proposed = rules.propose_hypotheses(keyword, {"id": key})
        if proposed:
            return (
                "notice_preview",
                "",
                [asdict(r) for r in proposed if not r.source.get("review_only")] or [asdict(proposed[0])],
            )
        if not 2 <= len(compact(keyword)) <= 48:
            raise ValueError("暂不能提取此通报的检查条件，请提供 2 到 48 字的具体线索词")
        return "keyword", "", []
    current, entries = _published() if park_registry else (rules.current_version(), rules.active_rules())
    if version and version != current:
        raise ValueError("仅可回查当前生效版本，请确认规则版本")
    if any(not r.get("approved_by") or not r.get("approved_at") for r in entries):
        raise ValueError("生效规则缺少审批信息，请到审批台核实")
    return "approved", current, entries


def _term_matches(idx, term):
    """Two different matching pages maximum per document."""
    hits, pages = [], set()
    needle = compact(term).casefold()
    for a in idx.assets:
        if a.page in pages or a.kind == "OCR_RAW" or needle not in compact(a.text).casefold():
            continue
        hits.append(_evidence(idx, a.asset_id, term))
        pages.add(a.page)
        if len(hits) == 2:
            break
    return hits


def _basis_pages(doc, idx):
    # These are navigation hints, never evidence that a missing value was
    # recovered, or that the same facility owns fields from different tables.
    fields = {
        "单次装填": {"fill_kg"},
        "更换": {"times_per_year", "cycle_days", "cycle_months"},
        "废炭": {"waste_kg_y"},
    }
    pages = {}
    for label, keys in fields.items():
        found = sorted(
            {
                f["page"]
                for f in doc.get("facts", [])
                if f["field"] in keys
                and any(idx.exists(a) and idx.get(a).page == f["page"] for a in f["ids"])
            }
        )
        if found:
            pages[label] = found[:3]
    return pages


def _condition(idx, stage, entry, partial, preview):
    if stage in {"permit", "acceptance", "purchase", "procurement", "operation", "operation_log"}:
        return dict(status="excluded", reason="此项核对环评报告，不以其他阶段文件替代。", evidence=[])
    result = run_rule(entry, idx)
    proof = [_evidence(idx, h["asset_id"], h["keyword"]) for h in result["scope_hits"][:4]]
    code = result["status"]
    reason = result["reason"]
    if partial:
        code, reason = "UNKNOWN", "报告有未读或文字稀少的页面，需核对原页后再判断。"
    if preview and code == "UNKNOWN" and not proof:
        # Retain the actual trigger terms, e.g. where formal checks have to
        # abstain because the uploaded report has multiple project names.
        for word in entry["scope"].get("process_any", []):
            proof = _term_matches(idx, word)
            if proof:
                break
    status = {
        "NOT_APPLICABLE": "excluded",
        "UNKNOWN": "need_evidence",
        "VIOLATION": "lead" if preview else "recheck",
        "PASS": "condition_found",
    }[code]
    return dict(status=status, reason=reason, evidence=proof)


def _company_review(rows):
    """Include all companies in the small park summary, even if detail is paginated."""
    companies = {}
    for r in rows:
        if not r["company"]:
            continue
        item = companies.setdefault(r["company"], dict(
            company=r["company"], status=r["status"], reason=r["reason"], code=r["code"],
            pages=sorted({e["page"] for e in r["evidence"]}), counts=Counter(),
            action=r.get("action", "按原文核实适用范围，不据此判断合规。"),
        ))
        item["counts"][r["status"]] += 1
        if r.get("parameter_pages") and item["code"] == r["code"]:
            item["parameter_pages"] = r["parameter_pages"]
    return list(companies.values())


def park_backscan(
    state: dict,
    scope: DocumentScope,
    load: Loader,
    *,
    keyword: str = "",
    version: str = "",
    offset: int = 0,
    park_registry: bool = False,
) -> dict:
    """One row per document and rule, including exclusions and unread inputs."""
    _check_offset(offset)
    docs, owners = _targets(state, scope)
    mode, kg, entries = _plan(keyword, version, park_registry)
    result = dict(
        mode=mode, revision=state["revision"], version=kg, can_approve=False, approval_url="/approve"
    )
    if mode == "approved":
        result["boundary"] = (
            "仅为本次授权档案中的复核提示，条件已找到不等于全项合规。"
            if entries
            else "当前没有生效的已验证规则，未检查任何原件，不能据此排除风险。"
        )
    else:
        result["boundary"] = (
            "仅按提供的线索预查。通报来源及适用范围须另核，原文命中不表示违规，未匹配不表示无问题。"
        )
    coverage = Counter(
        authorized_documents=len(docs),
        authorized_projects=len(state["projects"]),
        authorized_companies=len({p["company"] for p in state["projects"] if p["company"]}),
        scanned_documents=0,
        unread_documents=0,
        partial_documents=0,
        unassigned_documents=0,
        not_scanned=0,
        conditions=len(entries),
    )
    rows = []
    seen_companies, seen_projects = set(), set()
    for code in scope.codes:
        if not entries and mode == "approved":
            coverage["not_scanned"] += 1
            continue
        p = owners.get(code)
        if not p:
            coverage["unassigned_documents"] += 1
            rows.append(
                dict(
                    code=code,
                    company="",
                    key="",
                    status="unassigned",
                    reason="请先确认材料归属，暂不计入企业结果。",
                    evidence=[],
                )
            )
            continue
        base = dict(key=p.get("audit", {}).get("key", ""), company=p["company"], code=code)
        try:
            idx = scope.load(code, load)
        except (OSError, ValueError, KeyError, TypeError):
            coverage["unread_documents"] += 1
            rows.append(
                dict(base, status="unread", reason="原件或索引读取失败，请复核授权版本。", evidence=[])
            )
            continue
        pages = {
            a.page
            for a in idx.assets
            if 1 <= a.page <= idx.n_pages and a.text.strip() and a.kind != "OCR_RAW"
        }
        if not pages:
            coverage["unread_documents"] += 1
            rows.append(dict(base, status="unread", reason="尚无可读文字，请补清晰原页。", evidence=[]))
            continue
        coverage["scanned_documents"] += 1
        if base["company"]:
            seen_companies.add(base["company"])
        if base["key"]:
            seen_projects.add(base["key"])
        missing = idx.n_pages - len(pages)
        partial = bool(
            missing
            or any(re.search(r"未做识别|未完成|文字仍少", w) for w in docs[code].get("warnings", []))
        )
        coverage["partial_documents"] += int(partial)
        base.update(partial=partial, pages_without_text=missing)
        if mode == "keyword":
            hits = _term_matches(idx, keyword)
            status = "lead" if hits else "need_evidence" if partial else "not_found"
            reason = {
                "lead": "仅定位到相同字词，需核对工序、设施及实际适用条件。",
                "not_found": "已识别内容未匹配此关键词，不能据此排除同义表达。",
                "need_evidence": "已读部分未匹配，仍有页面需要核对。",
            }[status]
            rows.append(dict(base, status=status, reason=reason, evidence=hits))
        for r in entries:
            # Use the same evaluator as DocumentScope.backscan, preserving
            # NOT_APPLICABLE together with its reason instead of dropping it.
            row = _condition(idx, docs[code].get("stage"), r, partial, mode == "notice_preview")
            if "碘值" in keyword and row["status"] != "excluded":
                row["iodine_references"] = _term_matches(idx, "碘值")
                row["iodine_scope"] = "仅定位碘值原文，设计要求不能证明采购批次实测值。"
            if r["scope"].get("check") == "carbon_fill_scope":
                row["action"] = {
                    "recheck": "请运维负责人提供逐箱称重记录、设备编号、总箱数和更换台账，核对单箱与整套。",
                    "condition_found": "已核一组计算。运行时另查同一设备更换记录和废炭转移台账。",
                    "excluded": "该材料不替代环评正文，不计为已排除企业风险。",
                }.get(row["status"], "请编制单位和运维人员核对设施清单及装填、更换台账。")
                if row["status"] == "need_evidence":
                    row["parameter_pages"] = _basis_pages(docs[code], idx)
            if r["scope"].get("check") == "carbon_basis" and row["status"] == "need_evidence":
                hints = _basis_pages(docs[code], idx)
                if hints:
                    row["parameter_pages"] = hints
                    row["reason"] = "已定位参数页，须按同一装置核实装填、更换和废炭量。暂不能断定漏项。"
                    row["limitation"] = (
                        "部分页未读或文字稀少。" if partial else "尚未满足单套设施及环评身份核验条件。"
                    )
            if mode == "approved":
                row["source"] = f"{r['source']['title']} 附件第 {r['source']['item']} 条"
            rows.append(dict(base, rule_id=r["rule_id"], condition=r["statement"], **row))
    if kg and kg != (_published()[0] if park_registry else rules.current_version()):
        raise ValueError("回查期间生效版本已变动，请重新执行")
    order = (
        "recheck",
        "lead",
        "need_evidence",
        "unread",
        "unassigned",
        "condition_found",
        "excluded",
        "not_found",
    )
    rows.sort(key=lambda row: order.index(row["status"]))
    leads = [r for r in rows if r["status"] in ("lead", "recheck")]
    coverage["scanned_companies"] = len(seen_companies)
    coverage["scanned_projects"] = len(seen_projects)
    coverage["companies_with_leads"] = len({r["company"] for r in leads if r["company"]})
    coverage["documents_with_leads"] = len({r["code"] for r in leads})
    if mode == "approved" and park_registry:
        result["company_review"] = _company_review(rows)
        result["approvals"] = [dict(rule_id=r["rule_id"], record=r["approval_record"],
                                    source=r["source"].get("url", ""), condition=r["statement"])
                               for r in entries]
    return dict(
        result,
        coverage=dict(coverage),
        counts=dict(Counter(r["status"] for r in rows)),
        **_page(rows, offset),
    )


def _bound_graph(project, scope, root):
    from ecoaudit.ontology.snapshots import SnapshotStore
    from ecoaudit.review_gate import digest

    audit = project["audit"]
    group = digest(sorted(scope.codes))[:20]
    if audit.get("graph") != group or not audit.get("snapshot"):
        raise ValueError("项目图谱与本次授权不一致")
    root = Path(root).resolve()
    folder = (root / "graphs" / group).resolve()
    if folder != root / "graphs" / group:
        raise ValueError("快照不在本次授权目录")
    graph = SnapshotStore(folder).load(audit["snapshot"])
    pinned = {
        node["document"]: node["sha256"]
        for _, node in graph.nodes(data=True)
        if node.get("kind") == "Document"
    }
    if pinned != scope.digests:
        raise ValueError("图谱原件版本与授权范围不符")
    return graph


def park_learning(
    project: dict,
    scope: DocumentScope,
    load: Loader,
    *,
    offset: int = 0,
    root: Path | None = None,
    llm=None,
) -> dict:
    """Preview proposals in memory. Only a trusted host may attach an opt-in LLM.

    Return residual rows to the calling specialist, even when using no extra
    model. Never grant the agent publication rights or cross-project access.
    """
    from ecoaudit.ontology.governance import stage_candidates

    _check_offset(offset)
    if set(project["codes"]) != set(scope.codes):
        raise ValueError("学习只允许读取此项目本次授权的材料")
    indexes = scope.indexes(load)
    graph = nx.MultiDiGraph()
    for code, idx in indexes.items():
        graph.add_node("doc:" + code, kind="Document", document=code, sha256=idx.source_sha256)
    source = _bound_graph(project, scope, root) if root is not None else graph
    batch = mine_candidates(indexes, source, llm=llm, max_chunks=6)
    # No candidate is installed in the actual project graph. Use the existing
    # proposal validator against a disposable view to verify asset ownership.
    stage_candidates(graph, indexes, batch["candidates"], auto_threshold=1.0)
    rows, residual = [], []
    for key, node in graph.nodes(data=True):
        if node["kind"] != "OntologyProposal":
            continue
        code = node["document"]
        rows.append(
            dict(
                candidate=key,
                code=code,
                relation=node["relation"],
                source=node["source"],
                target=node["target"],
                basis=node["basis"],
                channel=node["channel"],
                evidence=[_evidence(indexes[code], a) for a in node["ids"][:4]],
            )
        )
    for code, idx in indexes.items():
        covered = {
            a
            for c in batch["candidates"]
            if c["document"] == code and c["channel"] != "llm"
            for a in c["ids"]
        }
        chunks, _ = _residual(idx, covered, 6)
        if chunks:
            residual.append(dict(code=code, **_evidence(idx, chunks[0][0].asset_id)))
    stats = batch["stats"]
    return dict(
        key=project["audit"]["key"],
        snapshot=project["audit"].get("snapshot", ""),
        graph_verified=root is not None,
        proposals_saved=False,
        can_approve=False,
        approval_url="/approve",
        stats={k: stats[k] for k in ("documents", "rule_only", "llm_calls", "llm_errors", "net_new")},
        uncovered_examples=residual[:3],
        boundary="本次仅预览。未覆盖片段供专家读表，不表示原文有错。跨企业推广须脱敏、验证和人工确认。",
        **_page(rows, offset),
    )
