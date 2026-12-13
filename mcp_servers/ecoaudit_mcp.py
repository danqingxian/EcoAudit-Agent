"""环评智核 MCP 服务（策划书 3.3 的 5 个服务 + 一个全流程工具），按 Nexent 官方方式以 SSE 启动。

启动（在宿主机上）：
    python mcp_servers/ecoaudit_mcp.py --service all --port 8900          # 全部工具挂在一个服务上（演示最省事）
    python mcp_servers/ecoaudit_mcp.py --service v2 --port 8901           # 第二代专用工具，与基线共享原件与快照
    python mcp_servers/ecoaudit_mcp.py --service env-calc --port 8901     # 或按策划书拆成 5 个服务分别启动
在 Nexent 中添加（Nexent 跑在 Docker 里时，127.0.0.1 要换成容器能到达宿主机的地址）：
    http://host.docker.internal:8900/sse          # Docker Desktop
    仅增加 Docker Desktop 的宿主机名，默认仍监听回环地址。

报告文件放在环境变量 ECOAUDIT_REPORTS 指定的目录（默认 ./reports），工具里只传文件名；
仅接受该目录中已存在的单个文件名。输出写到 ECOAUDIT_OUT（默认 ./out）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path
from dataclasses import dataclass
from typing import Annotated

from pydantic import Field

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ecoaudit.calc.carbon import CarbonScenario, audit_activated_carbon as _audit, replacement_cycle_days  # noqa: E402
from ecoaudit.checks.common import calc_text, load_kg  # noqa: E402
from ecoaudit.checks.pollutants import parse_composition, STD  # noqa: E402
from ecoaudit.parser.assets import AssetIndex  # noqa: E402

HAS_CTX = True
try:                                    # Nexent 官方文档使用独立的 fastmcp 包
    from fastmcp import Context, FastMCP
except ImportError:
    HAS_CTX = False
    Context = object                     # 退回 mcp SDK
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        from mcp.server.mcpserver import MCPServer as FastMCP

REPORTS = Path(os.environ.get("ECOAUDIT_REPORTS", ROOT / "reports"))
OUT = Path(os.environ.get("ECOAUDIT_OUT", ROOT / "out"))
APPROVAL_URL = os.environ.get("ECOAUDIT_APPROVAL_URL", "http://127.0.0.1:8900/approve")
STUDIO_URL = os.environ.get("ECOAUDIT_STUDIO_URL", "http://127.0.0.1:8900").rstrip("/")
HW = load_kg("hazwaste.json")
KG_C = load_kg("carbon_params.json")


def _code(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", value):
        raise ValueError("文件编码请使用 1 至 32 个英文字母、数字、下划线或短横线。")
    return value


def _resolve(report: str) -> Path:
    if not report or any(c in report for c in ("/", "\\", ":", "\x00")) or report in (".", ".."):
        raise ValueError("请传入报告目录下的文件名，不能使用路径或网址。")
    p = (REPORTS / report).resolve()
    if p.parent != REPORTS.resolve() or not p.is_file() or p.suffix.lower() not in {
            ".pdf", ".doc", ".docx", ".txt", ".rtf", ".htm", ".html"}:
        raise FileNotFoundError("报告未找到或格式不支持，请通过 list_reports 查看文件。")
    return p


def _document(code: str, file: str) -> Path:
    code = _code(code)
    path = _resolve(file)
    if (OUT / f"{code}_assets.json").exists() and _index(code).source_pdf != path.name:
        raise ValueError("该编码已绑定其他文档，请为新文档选用独立编码。")
    return path


def _index(code: str) -> AssetIndex:
    from ecoaudit.parser.loader import fingerprint
    p = OUT / f"{_code(code)}_assets.json"
    if not p.exists():
        raise FileNotFoundError(f"项目 {code} 尚未建档，请先调用 parse_report 或 audit_report")
    idx = AssetIndex.from_json(p)
    if idx.project_code != code:
        raise ValueError("文件编码与索引不匹配，请重新建档。")
    if idx.source_sha256 and fingerprint(_resolve(idx.source_pdf)) != idx.source_sha256:
        raise ValueError("原件内容已变更，旧索引已停用。请为新版本使用独立编码重新建档。")
    return idx


# ============ 工具实现（与 MCP 无关，便于单测） ============

def t_list_reports() -> list[str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    return sorted(x.name for x in REPORTS.iterdir() if x.is_file() and not x.is_symlink()
                  and x.suffix.lower() in {".pdf", ".doc", ".docx", ".txt", ".rtf", ".htm", ".html"})


def t_audit_report(report: str, project_code: str, crop_evidence: bool = True, use_llm: bool = False) -> dict:
    from ecoaudit.cli import audit_file
    r = audit_file(str(_document(project_code, report)), project_code, OUT, crop_evidence, use_llm)
    brief = [{"audit_id": f["audit_id"], "severity": f["severity"], "category": f["category"],
              "capability": f["capability"], "conclusion": f["conclusion"],
              "evidence": [f"{e['asset_id']}（第{e['page']}页）{e['summary']}：“{e['quote'][:60]}”" for e in f["traceable_evidence"]][:8],
              "calculation": calc_text(f.get("calculation_trace")) or "定性比对，无数值计算",
              "standard_reference": f["standard_reference"], "evidence_images": [Path(x).name for x in f.get("evidence_images", [])]}
             for f in r["findings"]]
    from ecoaudit.checks.common import SEVERITY_CN
    rows = ["| 序号 | 疑点 | 核查能力 | 等级 | 证据页 |", "|---|---|---|---|---|"]
    for i, f in enumerate(r["findings"], 1):
        pages = "、".join(str(p) for p in sorted({e["page"] for e in f["traceable_evidence"]}))
        rows.append(f"| {i} | {f['category'].replace('|', '/')} | {f['capability']} | {SEVERITY_CN[f['severity']]} | 第 {pages} 页 |")
    studio = f"{STUDIO_URL}/report/{project_code}"
    return {"studio_url": studio,
            "studio_note": f"回答最后单独一行写：在核查工作台查看原文高亮和根因账图：{studio}（原样给出链接，不要改写）",
            "coverage_note": r["meta"]["coverage"]["message"],
            "gate_note": "检查了证据编号与引文格式，推断仍需人工确认。先说明覆盖范围及缺失字段，零疑点不能证明合规。",

            "summary_table_md": "\n".join(rows),
            "meta": {k: v for k, v in r["meta"].items() if k != "dual_extraction"},
            "dual_extraction": {k: v for k, v in (r["meta"].get("dual_extraction") or {}).items() if k != "only_llm_items"} or None,
            "routing": r["routing"], "findings": brief,
            "passed_checks": [{k: v for k, v in c.items() if k != "asset_ids"} for c in r["passed_checks"]],
            "blocked_by_gate": len(r["blocked"]), "files": {k: Path(v).name for k, v in r["files"].items()},
            "root_cause_note": "候选按预设权重和守恒关系排序，尚未经真实错例校准。核实建议按预期信息增益选择。仅在用户问核查顺序时引用。",
            "root_cause_md": r.get("root_cause_md", "")}


def t_diagnose_root_cause(
        report: Annotated[str, Field(description="报告文件名（PDF、Word 或文本版），与 audit_report 相同")],
        project_code: Annotated[str, Field(description="项目编码，如 NJ2025")],
        show_graph: Annotated[bool, Field(description="是否返回账图的 Mermaid 源码（用于画图）")] = False) -> dict:
    """账图根因诊断：数字为节点、守恒关系为边，求最可能出错的最少几处填报。"""
    from ecoaudit.reason.builders import load_ledger
    from ecoaudit.reason.report import compact, to_markdown
    L = load_ledger(_document(project_code, report), project_code)
    rc = L.diagnose()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{project_code}_rootcause.json").write_text(json.dumps({"diagnosis": rc, "graph": L.graph()},
                                                                   ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    mmd = L.mermaid(L.suspect_vars(rc))
    (OUT / f"{project_code}_ledger.mmd").write_text(mmd, encoding="utf-8")
    res = {"studio_url": f"{STUDIO_URL}/report/{project_code}#rootcause",
           "note": "fault_probability 由预设先验和当前约束推算，只用于复核排序，尚未经真实错例校准。答复中仅列顺序和证据。"
                   "suggested_value 由 derived_from 所列守恒关系推得；next_check 是最值得先核实的一处。",
           **compact(rc), "markdown": to_markdown(rc)}
    if show_graph:
        res["mermaid"] = mmd
    return res


def t_parse_report(report: str, project_code: str) -> dict:
    from ecoaudit.parser.loader import index_any
    idx, routing = index_any(_document(project_code, report), project_code, core_only=False)
    OUT.mkdir(parents=True, exist_ok=True)
    idx.to_json(OUT / f"{project_code}_assets.json")
    tables = sorted({a.table for a in idx.assets if a.table and not a.table.startswith("p")})
    return {"project_code": project_code, "pages": idx.n_pages, "assets": len(idx.assets), "sha256": idx.source_sha256,
            "tables": tables[:200], "routing": routing}


def t_search_assets(project_code: str, keyword: str, limit: int = 20, page: int | None = None,
                    carbon_candidates: bool = False) -> list[dict]:
    idx = _index(project_code)
    if page is not None and not 1 <= page <= idx.n_pages:
        raise ValueError("请使用原件范围内的物理页码。")
    rx = re.compile(re.escape(keyword), re.IGNORECASE)
    limit = min(max(1, limit), 100)
    if carbon_candidates:
        from ecoaudit.candidates import candidates
        options = [r for r in candidates(idx, page=page) if rx.search(r["text"].replace(" ", "")) or rx.search(r["label"])]
        return [{**r, "sha256": idx.source_sha256, "requires_confirmation": True} for r in options[:limit]]
    hits = [a for a in idx.assets if (page is None or a.page == page)
            and (rx.search(a.text.replace(" ", "")) or rx.search(a.text))]
    return [{"asset_id": a.asset_id, "page": a.page, "table": a.table, "text": a.text,
             "sha256": idx.source_sha256} for a in hits[:limit]]


def t_get_table(project_code: str, table: str) -> list[dict]:
    idx = _index(project_code)
    return [{"asset_id": a.asset_id, "page": a.page, "kind": a.kind, "row": a.row, "col": a.col, "text": a.text}
            for a in idx.assets if a.table == table]


def t_audit_carbon(
        R_kg_per_a: Annotated[float, Field(description="活性炭需削减的 VOCs 量，kg/a（0.5274 t/a 填 527.4）")],
        s: Annotated[float, Field(description="动态吸附比例，小数（15% 填 0.15）")],
        m_fill_kg: Annotated[float, Field(description="一次装填量，kg（0.8 t 填 800；多级串联时填各级合计）")],
        n_per_a: Annotated[float, Field(description="年更换次数（一年 1 次填 1，每季度填 4）")],
        c_mg_m3: Annotated[float | None, Field(description="可选：活性炭削减的 VOCs 浓度 mg/m³（进口−出口；只有进口浓度时用进口×去除效率）")] = None,
        Q_m3_h: Annotated[float | None, Field(description="可选：风量 m³/h")] = None,
        t_h_d: Annotated[float | None, Field(description="可选：日运行小时数 h/d")] = None,
        reported_waste_kg_per_a: Annotated[float | None, Field(description="可选：报告填报的废活性炭量 kg/a，用于核对")] = None,
        s_source: Annotated[str, Field(description="s 的出处，如“报告第 48 页”或“浙江省指南 0.15”")] = "报告自取值") -> dict:
    return _audit(CarbonScenario("tool", m_fill_kg, s, s_source, n_per_a, R_kg_per_a, c_mg_m3, Q_m3_h, t_h_d,
                                 reported_waste_kg_per_a)).to_dict()


def t_cycle(
        m_fill_kg: Annotated[float, Field(description="活性炭装填量，单位 kg（0.8 t 填 800，不要换算成 mg）")],
        s: Annotated[float, Field(description="动态吸附比例，小数（15% 填 0.15）")],
        c_mg_m3: Annotated[float, Field(description="VOCs 浓度 mg/m³。应为活性炭削减的浓度（进口−出口）；只有进口/产生浓度时同时填 removal_eff")],
        Q_m3_h: Annotated[float, Field(description="风量 m³/h")],
        t_h_d: Annotated[float, Field(description="日运行小时数 h/d（按小时算周期时填 1，结果的 cycle_days 即小时数）")],
        removal_eff: Annotated[float, Field(description="去除效率，小数。c_mg_m3 已是削减浓度时保持 1；填进口浓度时填如 0.9")] = 1.0) -> dict:
    c_removed = c_mg_m3 * removal_eff
    T = replacement_cycle_days(m_fill_kg, s, c_removed, Q_m3_h, t_h_d)
    lim = KG_C["replacement_cycle_upper_bound"]
    hourly = t_h_d == 1                      # 按小时口径计算时，cycle_days 实为小时数，不比较 3 个月
    eff_txt = f" × {removal_eff:g}" if removal_eff != 1 else ""
    return {"cycle_days": round(T, 2), "cycle_hours": round(T * t_h_d, 1),
            "within_3_months": None if hourly else T <= lim["days"], "within_500_hours": T * t_h_d <= lim["hours"],
            "calculation": (f"T = m·s ÷ (c × 10⁻⁶ × Q × t) = {m_fill_kg:g} kg × {s:g} ÷ ({c_mg_m3:g}{eff_txt} mg/m³ × 10⁻⁶ × "
                            f"{Q_m3_h:g} m³/h × {t_h_d:g} h/d) = "
                            + (f"{T:.0f} h（按小时计）" if t_h_d == 1 else f"{T:.1f} d（累计运行 {T * t_h_d:.0f} h）")),
            "limit_source": lim["source"]}


def t_mass_balance(inputs: dict, outputs: dict, rel_tol: float = 0.01) -> dict:
    si, so = sum(float(v) for v in inputs.values()), sum(float(v) for v in outputs.values())
    return {"input_sum": round(si, 4), "output_sum": round(so, 4), "diff": round(so - si, 4),
            "ratio": round(so / si, 4) if si else None, "pass": abs(so - si) <= rel_tol * max(si, 1e-9)}


def t_component_mass(materials: list[dict]) -> dict:
    nv = set(STD["non_volatile"])
    by, rows = {}, []
    for m in materials:
        comp = parse_composition(m["composition"])
        vol = [(c, w) for c, w in comp if c not in nv and "树脂" not in c and "颜料" not in c]
        voc = sum(w for _, w in vol) * float(m["usage_kg"])
        rows.append({"material": m["name"], "voc_kg": round(voc, 3), "volatile": vol})
        for c, w in vol:
            by[c] = round(by.get(c, 0) + w * float(m["usage_kg"]), 3)
    return {"materials": rows, "by_substance": dict(sorted(by.items(), key=lambda x: -x[1])),
            "voc_total_kg": round(sum(r["voc_kg"] for r in rows), 3)}


def t_screen_tvoc(by_substance: dict, standard: str = "DB32/4439-2022") -> dict:
    std = STD[standard]
    total = sum(by_substance.values())
    if total <= 0 or any(v < 0 for v in by_substance.values()):
        raise ValueError("成分量须非负，合计必须大于零。")
    norm = {}
    for k, v in by_substance.items():
        name = STD["synonyms"].get(k, k)
        norm[name] = norm.get(name, 0) + v
    in_a = {k: v for k, v in norm.items() if k in std["appendix_a"]}
    rec, cum = list(in_a), sum(in_a.values())
    for k, v in sorted(norm.items(), key=lambda x: -x[1]):
        if cum / total >= std["tvoc_share_rule"]["share"]:
            break
        if k not in rec:
            rec.append(k); cum += v
    return {"appendix_a_hits": in_a, "appendix_a_share": round(sum(in_a.values()) / total, 4),
            "recommended": rec, "recommended_share": round(cum / total, 4),
            "sources": [std["appendix_a_source"], std["tvoc_share_rule"]["source"]]}


def t_query_standard(standard: str = "DB32/4439-2022") -> dict:
    return STD.get(standard) or {"error": f"知识库暂无 {standard}", "available": [k for k in STD if "/" in k]}


def t_match_hazwaste(code: str, process: str = "", name: str = "", materials: str = "") -> dict:
    rule = HW["entries"].get(code)
    if not rule:
        return {"code": code, "known": False, "note": "知识库暂无该条目（KG_v0.1 只收录涂装常见条目），请如实告知用户，不要凭印象给出名录原文",
                "known_codes": sorted(HW["entries"])}
    ok, why = True, []
    if "require_any" in rule:
        hay = process if rule["field"] == "process" else process + name
        if not any(k in hay for k in rule["require_any"]):
            ok = False; why.append(f"产生源“{process}”不满足条目条件（需含：{'/'.join(rule['require_any'])}）")
    for k in rule.get("exclude_if_material", []):
        if k in materials:
            ok = False; why.append(f"条目排除“{k}”，但物料含“{k}”")
    return {"code": code, "known": True, "category": rule.get("category"), "desc": rule["desc"], "conditions_met": ok,
            "issues": why, "note": rule.get("note", ""), "source": HW["source"]}


def t_verify_finding(
        project_code: Annotated[str, Field(description="单文档编码，如 HN2024。跨档时逐项传 project_code")] = "",
        asset_ids: Annotated[list[str] | None, Field(description="证据 Asset_ID 列表，至少 2 个，原样使用工具返回的 ID，如 [\"HN2024_P130_TXT_L007\", \"HN2024_P227_TXT_L011\"]")] = None,
        standard_reference: Annotated[str | list[str] | None, Field(description="法规/标准依据，如“《建设项目环境影响报告书（表）编制监督管理办法》第二十六条”")] = None,
        calculation: Annotated[str | dict | list[dict] | None, Field(description="跨档必填 expression、result、unit 或其列表。e0、e1 按证据顺序绑定，如 e1 - e0")] = None,
        quotes: Annotated[dict[str, str] | None, Field(description="可选：{Asset_ID: 逐字引文}；填了就必须与原文一致")] = None,
        finding: Annotated[dict | None, Field(description="可选：整条疑点对象。evidence/asset_ids/traceable_evidence、standard_reference/basis 等写法都能识别")] = None,
        evidence: Annotated[list[dict] | None, Field(description="跨档逐项给出 project_code、asset_id、sha256、quote、field、value、unit。版本用原件完整小写摘要")] = None,
        comparison_scope: Annotated[str | None, Field(description="跨档核验范围 project、facility 或 outlet，排口不代表设施")] = None,
        standard_context: Annotated[dict | None, Field(description="跨档需 region、industry、as_of、medium 及对应的 sector_list 或 mode、process")] = None,
) -> dict:
    from ecoaudit.tracer import check_finding, is_cross_document
    f = dict(finding or {})
    for key, value in (("evidence", evidence), ("comparison_scope", comparison_scope),
                       ("standard_context", standard_context), ("standard_reference", standard_reference),
                       ("calculation", calculation)):
        if value is not None:
            if key in f and f[key] != value:
                return {"passed": False, "errors": [f"{key} 参数与 finding 冲突"]}
            f[key] = value
    if is_cross_document(f):
        if project_code:
            if f.get("project_code", project_code) != project_code:
                return {"passed": False, "errors": ["主文档编号冲突"]}
            f["project_code"] = project_code
        if quotes or asset_ids:
            return {"passed": False, "errors": ["跨档只允许 evidence 中的逐项引文和原件编号"]}
        rows = f.get("evidence")
        indices, originals = {}, {}
        for row in rows if isinstance(rows, list) and len(rows) <= 64 else []:
            code = row.get("project_code") if isinstance(row, dict) else None
            if not isinstance(code, str) or code in indices:
                continue
            try:
                index = _index(code)
                originals[code] = _resolve(index.source_pdf)
                indices[code] = index
            except (ValueError, OSError, TypeError, KeyError):
                # Unresolved entries remain in evidence. The version check will reject them.
                continue
        return check_finding(f, indices=indices, originals=originals)
    if asset_ids:
        f["asset_ids"] = list(asset_ids) + list(f.get("asset_ids") or [])
    if quotes:
        f["quotes"] = {**(f.get("quotes") or {}), **quotes}
    if not project_code:
        return check_finding(f)
    return check_finding(f, _index(project_code))


def t_crop_evidence(report: str, project_code: str, asset_ids: list[str]) -> list[str]:
    from ecoaudit.tracer import crop_pdf_evidence
    return crop_pdf_evidence(_document(project_code, report), _index(project_code), asset_ids, OUT / "evidence", prefix=f"{project_code}_adhoc")


def t_propose_rules(notice: str, item: int, positive_report: str, positive_code: str,
                    negative_codes: list[str] | None = None) -> dict:
    """场景三：通报 → 候选规则 → 三重验证 → 提案卡。"""
    from ecoaudit.evolve import rules as R
    from ecoaudit.evolve.notice import parse_notice, make_meta
    from ecoaudit.evolve.scenario import wording_checks
    from ecoaudit.parser.loader import index_any
    nt = parse_notice(_resolve(notice))
    it = next((x for x in nt["items"] if x["item"] == item), None)
    if not it:
        raise ValueError("没有找到该通报条目，请核对编号和格式。")
    meta = make_meta(nt, it)
    pp = _document(positive_code, positive_report)

    pos, _ = index_any(pp, positive_code)
    OUT.mkdir(parents=True, exist_ok=True)
    pos.to_json(OUT / f"{positive_code}_assets.json")
    if negative_codes is None:
        negative_codes = [p.name.replace("_assets.json", "") for p in OUT.glob("*_assets.json") if not p.name.startswith(positive_code)]
    negs = [_index(c) for c in dict.fromkeys(negative_codes) if c != positive_code]
    hyps = R.propose_hypotheses(it["problem"], meta, None)
    v = R.verify(hyps, pos, negs)
    affected = sorted({x["report"] for x in R.backscan([pos] + negs, [vars(h) for h in hyps])})
    card = R.proposal_card(meta, hyps, v, affected)
    R.save_proposed(hyps)
    from ecoaudit.evolve import approval as AP
    verdicts = {h.rule_id: R.accept(v, h.rule_id) for h in hyps}
    rec = AP.save_proposal(meta, [vars(h) for h in hyps], verdicts, card, affected)
    card_path = OUT / f"{meta['id']}_提案卡.md"
    card_path.write_text(card, encoding="utf-8")
    bundle = {"notice": meta, "hypotheses": [vars(h) for h in hyps], "verification": v,
              "verdicts": verdicts, "extra": wording_checks(pos), "status": rec["status"]}
    (OUT / f"{meta['id']}_evolution.json").write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"notice": meta, "hypotheses": [{"rule_id": h.rule_id, "statement": h.statement,
            "verdict": verdicts[h.rule_id]} for h in hyps], "status": rec["status"],
            "extra_findings": bundle["extra"], "proposal_card": card_path.name, "card_markdown": card,
            "approval_url": APPROVAL_URL,
            "next_step": ("缺少原始证据或有效对照，请按提案卡补证。当前不可批准。"
                          if rec["status"] == "needs_evidence" else
                          "只提交已满足条件的候选，由复核人员在审批台决定。请查询实际状态。")}


def t_approval_status(
        query: Annotated[str, Field(description="提案编号（如 R-CQ2025-01）或规则编号（如 R-CQ2025-01-H1）；留空返回全部提案")] = "") -> dict:
    """只读：查询规则审批台上的审批状态、审批人、意见、版本变化和生效后的回扫结果。"""
    from ecoaudit.evolve import approval as AP
    r = AP.status(query)
    r["approval_url"] = APPROVAL_URL
    if any(p["status"] in ("待审批", "已退回补充") for p in r["proposals"]):
        r["note"] = f"仍有提案待审批，请审批专家在 {APPROVAL_URL} 提交审批；智能体无法代为批准。"
    return r


@dataclass
class ConfirmForm:
    approver: str
    agree: bool


async def t_test_confirm_form(ctx: Context) -> dict:
    """测试 Nexent 是否支持 MCP 征询表单（elicitation）。仅在用户要求测试时调用；不改变任何数据。"""
    try:
        r = await asyncio.wait_for(ctx.elicit("【环评智核】这是一张测试表单，用来检测平台是否支持 MCP 征询：请填写姓名并选择是否同意。",
                                              response_type=ConfirmForm), timeout=120)
    except Exception as e:  # noqa: BLE001
        return {"supported": False, "detail": f"{type(e).__name__}: {e}"[:300],
                "meaning": "当前平台不支持（或未开启）MCP 征询表单，规则审批请使用审批台网页。"}
    data = getattr(r, "data", None)
    return {"supported": True, "action": getattr(r, "action", None),
            "data": (data.__dict__ if hasattr(data, "__dict__") else data),
            "meaning": "平台支持 MCP 征询表单：工具可以直接向用户弹出表单，填写结果不经过模型。"}


def t_graph(report: str, project_code: str, pages: list[int] | None = None) -> dict:
    from ecoaudit.asset_graph import extract_asset_graph
    if pages is not None and (not pages or len(pages) > 20 or min(pages) < 1):
        raise ValueError("请指定 1 到 20 个有效页码。")
    path = _document(project_code, report)
    if path.suffix.lower() != ".pdf":
        raise ValueError("图文关联仅支持原生 PDF。")
    return extract_asset_graph(path, project_code, pages)


def t_equipment(eia_code: str, acceptance_code: str, offset: int = 0, limit: int = 20) -> dict:
    """Use full asset indexes, returning bounded rows with traceable original cell IDs."""
    from ecoaudit.equipment import compare_equipment
    result = compare_equipment(_index(eia_code), _index(acceptance_code))
    if not 1 <= limit <= 30 or offset < 0:
        raise ValueError("请使用非负 offset 及 1 至 30 的 limit。")
    rows = result["rows"]
    result.update(total=len(rows), offset=offset, rows=rows[offset:offset + limit],
                  next_offset=offset + limit if offset + limit < len(rows) else None)
    changes = [
        dict(equipment=row["name"], side=side, page=row[side]["page"], **row[side]["change_note"])
        for row in result["rows"] for side in ("eia", "spec")
        if (row.get(side) or {}).get("change_note")
    ]
    counts = result["counts"]
    summary = (f"设备清单共 {len(rows)} 行，数量相符 {counts.get('consistent', 0)} 项，"
               f"数量不同 {counts.get('different', 0)} 项，缺证 {counts.get('insufficient', 0)} 项。"
               "变更备注属于已有行，不另计。" if rows else "未能比对清单，请核实原件和项目范围。")
    return {"count_summary": summary, "total": len(rows), "counts": counts, "change_notes": changes, **result}


def t_compare_carbon(eia_code: str, acceptance_code: str, offset: int = 0, limit: int = 20) -> dict:
    """Extract all supported parameters without requiring a known facility or page number."""
    from ecoaudit.carbon_compare import compare_carbon
    if not 1 <= limit <= 30 or offset < 0:
        raise ValueError("请使用非负 offset 及 1 至 30 的 limit。")
    result = compare_carbon(_index(eia_code), _index(acceptance_code))
    records = result.pop("evidence")
    return dict(**result, evidence_total=len(records), evidence=records[offset:offset+limit],
                next_offset=offset+limit if offset+limit < len(records) else None)


def t_reconcile(report_codes: list[str], facility_id: str) -> dict:
    from ecoaudit.reconcile import reconcile
    indices = [_index(c) for c in report_codes]
    result = reconcile(indices, facility_id)
    result["source_sha256"] = {idx.project_code: idx.source_sha256 for idx in indices}
    if result["status"] == "insufficient":
        result["next_step"] = "请按原文核对项目名、设备范围和计量单位。按页检索补证候选并由复核人确认，不得自动合并。"
    return result


def t_review(project_code: str, fill_id: str = "", cycles_id: str = "", removal_id: str = "",
             waste_id: str = "", selection: dict | None = None) -> dict:
    if selection is not None:
        if any((fill_id, cycles_id, removal_id, waste_id)):
            raise ValueError("人工补证和自动提取不能同时使用。")
        from ecoaudit.supplement import supplement
        return supplement(_index(project_code), selection)
    from ecoaudit.reconcile import review_balance
    return review_balance(_index(project_code), fill_id, cycles_id, removal_id, waste_id)


def t_backscan() -> dict:
    from ecoaudit.evolve import rules as R
    idxs, skipped = [], []
    for path in OUT.glob("*_assets.json"):
        code = path.name.removesuffix("_assets.json")
        try:
            idxs.append(_index(code))
        except (ValueError, KeyError, OSError, TypeError):
            skipped.append(code)
    return {"kg_version": R.current_version(), "active_rules": [r["rule_id"] for r in R.active_rules()],
            "hits": R.backscan(idxs), "skipped_documents": sorted(skipped)}


# ============ 按策划书 3.3 组织成 5 个服务 ============
SERVICES = {
    "eia-parser": [("extract_asset_graph", t_graph, "按指定 PDF 物理页提取工艺图节点、连线和正文、表格的证据。候选关系需要确认。"),
                   ("compare_equipment_inventory", t_equipment, "核对同项目环评与竣工验收设备数量。eia_code 传环评编码，acceptance_code 传验收编码。每页先读取 change_notes 变更备注。counts 为全表统计，按 next_offset 翻页。"),
                   ("compare_carbon_parameters", t_compare_carbon, "自动核对已建档的环评和验收文件，无需指定排口、页码或数值。识别活性炭装填量、换炭间隔、频次、年废炭量。保留设计下限、估算、单箱和多排口限制。"),
                   ("reconcile_carbon_documents", t_reconcile, "先独立建档，在项目名称和设施编号明确匹配时跨文件比较活性炭参数。"),
                   ("review_carbon_balance", t_review, "用同一文档的装填量、年更换次数、年吸附量、废炭量四条证据编号重新核算。无编号时可提供 selection 原文补证，仅可由复核人明确确认后使用。"),
                   ("list_reports", t_list_reports, "列出可核查的报告文件名（支持 PDF、Word .doc/.docx、RTF、文本）"),
                   ("parse_report", t_parse_report, "把环评报告（PDF、Word .doc/.docx 或文本版，Word 用纯 Python 直读）资产化：签发行级/单元格级 Asset_ID，长文档先按目录锁定核心章节"),
                   ("search_assets", t_search_assets, "按关键词、可选页码 page 检索证据。carbon_candidates=true 时列出废炭复核候选，keyword 为空时列全字段。不可自动确认。"),
                   ("get_table", t_get_table, "按表号取出整张表的全部行/单元格（含 Asset_ID）")],
    "env-calc": [("audit_activated_carbon", t_audit_carbon, "活性炭“削减量—用炭量—废炭量”确定性对账：年吸附上限、能否支撑削减量、最低装填量、更换周期。质量一律用 kg，比例用小数"),
                 ("check_replacement_cycle", t_cycle, "按 T=m·s/(c·10⁻⁶·Q·t) 计算活性炭更换周期（m 用 kg，c 为削减浓度 mg/m³，Q 为 m³/h，t 为 h/d），"
                                                     "并与 3 个月/500 小时经验上限比较；返回带代入数字的 calculation，可直接写进计算过程"),
                 ("check_mass_balance", t_mass_balance, "平衡表守恒校验：入方之和 vs 出方之和"),
                 ("diagnose_root_cause", t_diagnose_root_cause,
                  "账图根因诊断：把报告里的数字（装填量、削减量、平衡表各项、固废量…）作节点、守恒关系作边，"
                  "在多处矛盾同时出现时，按守恒关系给出复核顺序和待核实的候选值。"
                  "用户问“到底哪个数错了 / 为什么判断是这个数错 / 先核实哪里”时调用")],
    "chem-msds": [("compute_component_mass", t_component_mass,
                   "按原辅料年用量与成分（如“二甲苯5%、丁醇5%”）计算各挥发性物质年投入量")],
    "kg-standard": [("query_standard", t_query_standard, "查询排放标准本体：表 1 污染物与限值、附录 A、适用范围排除条款"),
                    ("screen_tvoc", t_screen_tvoc, "按 DB32/4439 附录 A 与第 3.4 条（≥90%）筛选计入 TVOC 的物质"),
                    ("match_hazwaste_code", t_match_hazwaste, "核对危废代码的名录适用条件（产生源、排除物料）"),
                    ("propose_rules_from_notice", t_propose_rules, "复核通报（Word .doc/.docx、PDF 或文本均可）→ 候选核查规则 → 核验原始证据、适用对照及一致性，证据不足时停止审批 → 规则变更提案卡"),
                    ("get_approval_status", t_approval_status, "只读查询规则审批台：提案是否已批准/驳回/退回补充、审批人、意见、知识库版本变化和生效后的回扫结果。"
                                                               "规则只能由审批专家在审批台网页上批准，智能体无法批准"),
                    ("backscan", t_backscan, "用当前生效规则对已入库报告定向回扫，输出新疑点及通报出处")],
    "evidence-tracer": [("verify_finding", t_verify_finding,
                         "溯源门禁，只用于你自己新组织的疑点（audit_report 返回的疑点已过门禁，不要再校验）。"
                         "最简调用：verify_finding(project_code=\"HN2024\", asset_ids=[\"HN2024_P130_TXT_L007\", \"HN2024_P227_TXT_L011\"], "
                         "standard_reference=\"《建设项目环境影响报告书（表）编制监督管理办法》第二十六条\")。"
                         "单档兼容检查至少两个真实 ID、引文及依据。跨档请传 evidence、comparison_scope、calculation、standard_reference、standard_context。"
                         "跨档逐项检查原件版本、引文、范围、算式及条款适用性，passed 仅覆盖 verified_scope 内的事实。"
                         "未通过时按 errors 修正后最多再试 1 次，仍不通过就不要输出该疑点"),
                        ("crop_evidence", t_crop_evidence, "把证据行在 PDF 页面上高亮并裁图")]
                       + ([("test_confirm_form", t_test_confirm_form, "测试平台是否支持 MCP 征询表单（elicitation）：调用后若弹出表单即支持。仅在用户要求测试时调用")]
                          if HAS_CTX else []),
    "pipeline": [("audit_report", t_audit_report, "一键核查整份报告（PDF、Word 或文本版）：资产化 → 四类核查 → 溯源门禁 → 疑点清单（含证据页码、计算过程、法规依据）")],
}


if HAS_CTX:
    from fastmcp.server.middleware import Middleware
    from mcp.types import TextContent

    class EmptyListContent(Middleware):
        """Keep empty lists readable by Nexent's text-only SmolAgentsAdapter."""

        async def on_call_tool(self, context, call_next):
            result = await call_next(context)
            if not result.is_error and not result.content and result.structured_content == {"result": []}:
                result.content = [TextContent(type="text", text="[]")]
            return result


def build_server(service: str):
    mcp = FastMCP(f"ecoaudit-{service}")
    if HAS_CTX:
        mcp.add_middleware(EmptyListContent())
    if service == "v2":
        # Keep the original service catalogue intact for existing Nexent imports.
        from mcp_servers.v2_tools import V2Tools
        V2Tools(sys.modules[__name__]).register(mcp)
        return mcp
    names = list(SERVICES) if service == "all" else [service]
    for n in names:
        for tool_name, fn, desc in SERVICES[n]:
            mcp.tool(name=tool_name, description=desc)(fn)
    if ("kg-standard" in names) and hasattr(mcp, "custom_route"):       # 规则审批台网页挂在同一端口
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import approval_page
        approval_page.register(mcp, OUT, lambda: t_backscan()["hits"])
    if service == "all" and hasattr(mcp, "custom_route"):                # 核查工作台（总览、疑点、根因账图、规则进化、上传）
        from ecoaudit.studio import web as studio_web
        n_tools = sum(len(SERVICES[n]) for n in names)
        studio_web.register(mcp, OUT, REPORTS, os.environ.get("ECOAUDIT_SSE_URL", "http://127.0.0.1:8900/sse"), n_tools)
    return mcp


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--service", default="all", choices=["all", "v2", *SERVICES])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8900)
    ap.add_argument("--transport", default="sse", choices=["sse", "stdio", "streamable-http"])
    a = ap.parse_args()
    if a.service != "v2" and "ECOAUDIT_APPROVAL_URL" not in os.environ:
        APPROVAL_URL = f"http://127.0.0.1:{a.port}/approve"
    if a.service != "v2" and "ECOAUDIT_STUDIO_URL" not in os.environ:
        STUDIO_URL = f"http://127.0.0.1:{a.port}"
    os.environ.setdefault("ECOAUDIT_SSE_URL", f"http://127.0.0.1:{a.port}/sse")
    srv = build_server(a.service)
    if a.transport != "stdio" and a.service in ("all", "kg-standard"):
        import approval_page
        if a.service == "all":
            print(f"核查工作台：{STUDIO_URL}/（在本机浏览器打开：总览、疑点与原文、根因账图、规则进化、上传核查）", flush=True)
        print(f"规则审批台：{APPROVAL_URL}（在本机浏览器打开）", flush=True)
        print(f"规则审批台口令：{approval_page.pin()}（提交审批时输入；只显示在这个窗口里，智能体看不到。"
              f"想固定口令可设置环境变量 ECOAUDIT_APPROVAL_PIN）", flush=True)
    if a.transport == "stdio":
        srv.run()
    else:
        srv.run(transport=a.transport, host=a.host, port=a.port, allowed_hosts=["host.docker.internal"])
