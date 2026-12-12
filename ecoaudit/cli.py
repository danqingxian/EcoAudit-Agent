"""命令行入口：python -m ecoaudit.cli <pdf> --code NJ2025 --out out/

流水线：资产化（行级 + 单元格级 Asset_ID）→ 四类核查 → 溯源门禁 → 排序编号 → 证据切片 → 疑点清单
"""
from __future__ import annotations

import argparse
import json
import time
import re
import hashlib
from pathlib import Path

from ecoaudit.checks import balance, carbon_audit, cross_chapter, hazwaste, pollutants
from ecoaudit.parser.loader import read_report, chapter_view
from ecoaudit.checks.common import SEVERITY_CN, SEVERITY_ORDER, calc_text
from ecoaudit.tracer import crop_pdf_evidence, verify_finding

CAP_ORDER = {"守恒跨表对账": 0, "守恒对账": 0, "特征污染物": 1, "危废定性": 2, "标准适用": 3}


def check_report(idx, tables, routing, code, llm=None):
    """同一组业务规则处理各格式。只有读取及原文裁图依赖格式。"""
    findings, passes, warnings = [], [], []
    view = chapter_view(idx)

    def evaluate(label, fn, fallback=None):
        # 单项缺列、数值异常只影响该项，避免将未完成的核查显示为通过。
        try:
            return fn()
        except (IndexError, KeyError, ValueError, ArithmeticError, TypeError) as exc:
            warnings.append(f"{label}未完成（{type(exc).__name__}），请复核表头、单位与输入数值。")
            return fallback

    carbon = evaluate("活性炭核算", lambda: carbon_audit.run(idx, llm=llm), {})
    if carbon.get("finding"):
        findings.append(carbon["finding"])
    passes.extend(dict(c, module="活性炭对账") for c in carbon.get("consistency_checks", []))
    if carbon.get("missing") and any("活性炭" in a.text for a in idx.assets):
        warnings.append("活性炭通用核算未取齐" + "、".join(carbon["missing"]) + "。请对照设施参数表复核。")
    tv, info = evaluate("特征污染物", lambda: pollutants.check_tvoc(idx, tables, code, 0), (None, {}))
    if tv:
        findings.append(tv)
    if info.get("materials"):
        checks = evaluate("成分账", lambda: pollutants.check_component_balance(idx, info), [])
        passes.extend(dict(c, module="成分账") for c in checks)
    pb = evaluate("漆料平衡", lambda: cross_chapter.check_paint_balance(view))
    if pb:
        passes.append(dict(pb, module="漆料平衡"))

    for label, fn in (
        ("VOCs 平衡", lambda: balance.check_vocs_balance(idx, code, 0)),
        ("漆渣平衡", lambda: balance.check_paint_sludge(idx, tables, code, 0)),
        ("标准适用", lambda: pollutants.check_standard_scope(idx, code, 0)),
        ("危废判别", lambda: hazwaste.check_hazwaste(idx, tables, code, 0)),
        ("漆雾去向", lambda: cross_chapter.check_filter_mist(view, code)),
        ("喷塑线活性炭", lambda: cross_chapter.check_powder_carbon(view, code)[0]),
        ("活性炭运行方式", lambda: cross_chapter.check_carbon_regen(view, code, routing)),
        ("跨章节危废", lambda: cross_chapter.check_hazwaste_cross(view, code, routing)),
    ):
        result = evaluate(label, fn)
        if result:
            findings.extend(result if isinstance(result, list) else [result])
    kept, blocked = gate_and_sort(findings, idx, code)
    return carbon, info, kept, blocked, passes, warnings


def run_all(pdf: str, code: str, llm=None):
    """兼容原有报告表接口。"""
    idx, tables, routing = read_report(pdf, code)
    carbon, info, kept, blocked, passes, _ = check_report(idx, tables, routing, code, llm)
    return idx, tables, carbon, info, kept, blocked, passes


def run_text(path: str, code: str):
    """兼容原有长报告接口。"""
    idx, tables, routing = read_report(path, code, core_only=True)
    _, _, kept, blocked, passes, _ = check_report(idx, tables, routing, code)
    return idx, routing, kept, blocked, passes


def coverage(idx, routing, findings, passes, blocked, warnings):
    """零疑点不等于通过。只统计有明确结果的检查。"""
    readable = {a.page for a in idx.assets if any(ch.isalpha() for ch in a.text)}
    is_pdf = routing.get("source", {}).get("format") == "pdf"
    empty = sorted(set(range(1, idx.n_pages + 1)) - readable) if is_pdf else []
    if not readable:
        status = "no_text"
        message = "未识别到有效文字，请提供可检索原文或先进行 OCR。当前无法判断报告质量。"
    elif not findings and not passes:
        status = "insufficient"
        message = "未获得足以复核的证据。请检查原文、表格和参数是否齐全，不能据此认定报告通过。"
    else:
        status = "partial"
        message = "仅覆盖能识别并取得证据的项目，未列出的内容仍需人工复核。"
    warnings = list(warnings)
    if empty and readable:
        warnings.append(f"有 {len(empty)} 页未识别到有效正文，可能是空白页、图页或扫描件，请检查原件。")
    if blocked:
        warnings.append(f"有 {len(blocked)} 条候选疑点未通过证据核验，未计入正式清单。")
    return {"status": status, "message": message, "warnings": warnings, "unreadable_pages": empty,
            "n_findings": len(findings), "n_blocked": len(blocked),
            "n_passed": sum(c.get("pass") is True for c in passes),
            "n_failed": sum(c.get("pass") is False for c in passes)}


def rule_findings(idx, code) -> list[dict]:
    """已审批生效的进化规则（场景三产出）在常规核查中自动执行。"""
    from ecoaudit.checks.common import finding
    from ecoaudit.evolve import rules as R
    out = []
    for hit in R.backscan([idx]):
        if hit["status"] != "VIOLATION":
            continue
        a_ids = [e["asset_id"] for e in hit["evidence"]]
        evid = [{"asset_id": i, "page": idx.get(i).page, "quote": idx.get(i).text, "summary": "规则适用范围命中"} for i in a_ids]
        out.append(finding(code, 0, "MEDIUM", f"规则 {hit['rule_id']} 复核建议", hit["capability"],
                           f"{hit['statement']}。{hit['reason']}", evid,
                           [hit["source"]]))
    return out


def gate_and_sort(findings, idx, code):
    findings = findings + rule_findings(idx, code)
    kept, blocked = [], []
    for f in findings:
        ok, errs = verify_finding(f, idx)
        f["gate"] = {"passed": ok, "errors": errs}
        (kept if ok else blocked).append(f)
    kept.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], CAP_ORDER.get(f["capability"], 9)))
    for i, f in enumerate(kept, start=1):
        f["audit_id"] = f"AUD-{code}-{i:03d}"
    return kept, blocked


def render_summary(meta, findings, blocked, passes, info, routing=None) -> str:
    L = [f"# 环评智核 · 技术复核疑点清单（{meta['code']}）", "",
         f"- 源文件：`{meta['pdf']}`（{meta['pages']} 页；行级资产 {meta['lines']} 条，单元格资产 {meta['cells']} 个）",
         (f"- 耗时 {meta['seconds']:.1f} s；大模型 {meta['llm']['model']} 调用 {meta['llm']['calls']} 次（规则 + 大模型双路抽取，计算全部由确定性工具完成）"
          if meta.get("llm") else f"- 耗时 {meta['seconds']:.1f} s；大模型调用 0 次（规则抽取 + 确定性核算 + 本地规则库）"),
         f"- 输出疑点 {len(findings)} 条；被溯源门禁拦截 {len(blocked)} 条", "",
         "> 系统输出为供专业人员复核的疑点，不是对报告的定性结论。", ""]
    if meta.get("coverage"):
        cov = meta["coverage"]
        L += [f"> {cov['message']}", ""] + [f"- {w}" for w in cov["warnings"]] + [""]
    d = meta.get("dual_extraction")
    if d:
        L += ["## 双路抽取互校（活性炭参数）", "",
              f"- 大模型提出 {d['proposed']} 条，核对 Asset_ID 与原文后接受 {d['accepted']} 条，拦截 {len(d['rejected'])} 条（疑似编造或改写数字）",
              f"- 两路一致 {d['both']} 条；仅规则 {d['only_rule']} 条；仅大模型 {d['only_llm']} 条（已补入比对）；核心参数一致率 {d['core_agreement']}", ""]
    src = (routing or {}).get("source")
    if src:
        L[3:3] = [f"- 源文件格式：{src['format'].upper()}（{src['method']}）；{src['pages_note']}"]
    if routing:
        L += ["## 章节定位与解析范围", "",
              f"目录与正文共识别 {routing['sections_found']} 个章节，正文 {routing['pages_total']} 页，"
              f"提取到文字的页数为 {routing['pages_parsed']} 页（{routing['pages_parsed'] / max(1, routing['pages_total']):.0%}）：", ""]
        L += [f"- {c['num']} {c['title']}：第 {c['page_start']}～{c['page_end']} 页" for c in routing["core"]]
        L += [""]
    L += [
         "## 疑点汇总", "", "| 序号 | 疑点 | 核查能力 | 等级 | 证据页 | 证据数 |", "|---|---|---|---|---|---|"]
    for i, f in enumerate(findings, 1):
        pages = "、".join(str(p) for p in sorted({e["page"] for e in f["traceable_evidence"]}))
        L.append(f"| {i} | {f['category']} | {f['capability']} | {SEVERITY_CN[f['severity']]} | {pages} | {len(f['traceable_evidence'])} |")
    L += ["", "## 疑点详情", ""]
    for f in findings:
        L += [f"### {f['audit_id']}　{f['category']}（{SEVERITY_CN[f['severity']]}）", "", f["conclusion"], "",
              "**证据：**", ""]
        L += [f"- `{e['asset_id']}`（第 {e['page']} 页）{e['summary']}：“{e['quote'][:60]}”" for e in f["traceable_evidence"]]
        L += ["", "**依据：** " + "；".join(f["standard_reference"]), ""]
        if f.get("calculation_trace"):
            L += ["**计算过程：** " + calc_text(f["calculation_trace"]), ""]
        for img in f.get("evidence_images", []):
            L.append(f"![{Path(img).name}](evidence/{Path(img).name})")
        L.append("")
    L += ["## 自洽性检查结果", ""]
    for c in passes:
        L.append(f"- [{c['module']}] {c['check']}：{'通过' if c['pass'] else '不通过'} "
                 + json.dumps({k: v for k, v in c.items() if k not in ('check', 'pass', 'module', 'meaning', 'asset_ids')}, ensure_ascii=False))
    if info and info.get("materials"):
        L += ["", "## 成分账（mcp-chem-msds::compute_component_mass）", "", "| 物料 | 年用量 kg | 挥发性组分 | VOCs 投入 kg/a |", "|---|---|---|---|"]
        for m in info["materials"]:
            L.append(f"| {m['material']} | {m['usage_kg']:g} | {'、'.join(f'{s} {w:.1%}' for s, w in m['volatile'])} | {m['voc_kg']:g} |")
        L.append(f"| 合计 | | | {info['component_mass']['voc_total_kg']:g} |")
    if blocked:
        L += ["", "## 被门禁拦截的结论", ""] + [f"- {f['category']}：{f['gate']['errors']}" for f in blocked]
    return "\n".join(L) + "\n"


def audit_file(path: str, code: str, out: str | Path = "out", crop: bool = True, use_llm: bool | None = None) -> dict:
    """完整流水线（CLI 与 MCP 服务共用）。返回 meta、疑点、通过项、输出文件路径。
    use_llm=None：显式配置 ECOAUDIT_USE_LLM=1 后启用双路抽取；False：只用规则抽取。"""
    from ecoaudit.llm import get_llm
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", code):
        raise ValueError("文件编码仅允许英文字母、数字、下划线和短横线，长度不超过 32。")
    llm = get_llm(use_llm)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    idx, tables, routing = read_report(path, code)
    carbon, info, findings, blocked, passes, warnings = check_report(idx, tables, routing, code, llm)
    cov = coverage(idx, routing, findings, passes, blocked, warnings)
    secs = time.time() - t0
    if crop and routing.get("source", {}).get("format") == "pdf":
        for f in findings:
            f["evidence_images"] = crop_pdf_evidence(path, idx, [e["asset_id"] for e in f["traceable_evidence"]],
                                                     out / "evidence", prefix=f["audit_id"])
    from ecoaudit.evolve.rules import current_version
    with Path(path).open("rb") as source:
        fingerprint = hashlib.file_digest(source, "sha256").hexdigest()
    if idx.source_sha256 and idx.source_sha256 != fingerprint:
        raise ValueError("核查期间原件发生变化，请确认版本后重新核查。")
    idx.to_json(out / f"{code}_assets.json")
    meta = {"sha256": fingerprint, "knowledge_version": current_version(), "coverage": cov, "code": code, "pdf": Path(path).name, "pages": idx.n_pages, "seconds": round(secs, 2),
            "llm": {"model": llm.model, "calls": llm.calls} if llm else None,
            "dual_extraction": (carbon or {}).get("dual_extraction"),
            "lines": sum(1 for x in idx.assets if x.kind != "CELL"), "cells": sum(1 for x in idx.assets if x.kind == "CELL")}
    files = {"findings_json": str(out / f"{code}_findings.json"), "summary_md": str(out / f"{code}_疑点清单.md"),
             "assets_json": str(out / f"{code}_assets.json")}
    Path(files["findings_json"]).write_text(json.dumps({"meta": meta, "routing": routing, "findings": findings,
                                                        "blocked": blocked, "passed_checks": passes},
                                                       ensure_ascii=False, indent=2), encoding="utf-8")
    root_cause, root_md = None, ""
    try:                                   # 账图根因诊断：失败不影响主流程
        from ecoaudit.reason.builders import build_ledger
        from ecoaudit.reason.report import compact, to_markdown
        ledger = build_ledger(idx, tables, routing, code)
        rc = ledger.diagnose()
        files["rootcause_json"] = str(out / f"{code}_rootcause.json")
        files["ledger_graph_mmd"] = str(out / f"{code}_ledger.mmd")
        Path(files["rootcause_json"]).write_text(json.dumps({"diagnosis": rc, "graph": ledger.graph()},
                                                            ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        Path(files["ledger_graph_mmd"]).write_text(ledger.mermaid(ledger.suspect_vars(rc)), encoding="utf-8")
        root_cause, root_md = compact(rc), to_markdown(rc)
    except Exception as e:  # noqa: BLE001
        root_cause = {"error": f"{type(e).__name__}: {e}"}
    Path(files["summary_md"]).write_text(render_summary(meta, findings, blocked, passes, info, routing) + ("\n" + root_md if root_md else ""),
                                         encoding="utf-8")
    if carbon:
        (out / f"{code}_carbon_detail.json").write_text(json.dumps(carbon, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"meta": meta, "routing": routing, "findings": findings, "blocked": blocked, "passed_checks": passes, "files": files,
            "root_cause": root_cause, "root_cause_md": root_md}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", help="报告文件（PDF、Word 或 TXT）")
    ap.add_argument("--code", required=True, help="项目编码，用于 Asset_ID 前缀")
    ap.add_argument("--out", default="out")
    ap.add_argument("--no-crop", action="store_true")
    ap.add_argument("--no-llm", action="store_true", help="即使配置了大模型也只用规则抽取")
    a = ap.parse_args(argv)
    r = audit_file(a.pdf, a.code, a.out, not a.no_crop, False if a.no_llm else None)
    print(json.dumps({"findings": [(f["audit_id"], f["severity"], f["category"]) for f in r["findings"]],
                      "coverage": r["meta"]["coverage"], "blocked": len(r["blocked"]), "seconds": r["meta"]["seconds"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
