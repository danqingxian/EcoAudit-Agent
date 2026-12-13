"""Local public sample adapter. Only pinned originals and selected business fields are exposed."""
from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path
import re

from domains.gov_budget_audit.real import fiscal_checks
from domains.mfg_bom_audit.real import acceptance_checks, contract_checks, quote_checks
from domains.real_documents import audit
from ecoaudit.core.domain_registry import digest
from ecoaudit.parser.loader import fingerprint
from ecoaudit.parser.ocr import read_cell
from scripts.validate_real_domains import DEFAULT, MANIFEST, read_sources

PROJECTS = {
    "M1": ("M1HTML", "M1ACCEPT"), "M2": ("M2HTML", "M2ACCEPT"),
    "M3_quote": ("M3QUOTE", "M3DECL"), "M3_contract": ("M3CONTRACT",),
    "G1": ("GBUDGET", "GFINAL"),
}
BY_CODE = {code: name for name, codes in PROJECTS.items() for code in codes}


@lru_cache(maxsize=6)
def _sources(project, pinned, cache):
    """Never cache a verdict. Original hashes are renewed before every lookup."""
    paths = {code: path for code, path, _ in pinned}
    docs = read_sources(paths, cache=cache)
    args = [docs[k] for k in PROJECTS[project]]
    if project == "M3_contract":
        crop = MANIFEST["M3CONTRACT"]["quantity_cell"]
        cell, _ = read_cell(paths["M3CONTRACT"], args[0], crop["page"], crop["bbox"])
        args[0].add(cell)
        checks, notes = contract_checks(args[0], cell)
    else:
        parse = {"M1": acceptance_checks, "M2": acceptance_checks,
                 "G1": fiscal_checks, "M3_quote": quote_checks}[project]
        checks, notes = parse(*args)
    return paths, docs, checks, notes


def sources(project, out):
    if project not in PROJECTS:
        raise ValueError("实档项目限 M1、M2、M3_quote、M3_contract、G1")
    directory = Path(os.getenv("ECOAUDIT_REAL_SAMPLES", DEFAULT))
    if not directory.is_dir():
        raise ValueError("本机未配置实档目录")
    wanted = {MANIFEST[code]["sha256"]: code for code in PROJECTS[project]}
    selected = {}
    for path in directory.iterdir():
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in (".html", ".pdf"):
            continue
        sha = fingerprint(path)
        if sha in wanted:
            selected[wanted[sha]] = (wanted[sha], path, sha)
        if len(selected) == len(wanted):
            break
    if len(selected) != len(wanted):
        raise ValueError("指定案例缺少已登记原件，或 SHA-256 版本发生变化")
    return _sources(project, tuple(sorted(selected.values())), out / "real_domains" / "ocr")


def public_assets(code, out):
    _, docs, checks, _ = sources(BY_CODE[code], out)
    # Unrelated signatures, addresses, phone numbers and OCR logs remain local.
    ids = {fact["asset_id"] for check in checks for fact in check.facts.values()
           if fact["project_code"] == code}
    idx = docs[code]
    return idx, [a for a in idx.assets if a.asset_id in ids]


# Exact business language only. Do not pass through adjacent OCR lines, names,
# signatures, addresses, identifiers, page watermarks or contact information.
_HEADINGS = frozenset({
    "一般公共预算支出表（按功能分类）", "一般公共预算财政拨款支出决算表",
    "支出总计", "本年支出合计", "基本支出", "项目支出",
    "合计(元)", "单价(元)", "数量", "单价", "总价", "是否进口", "货币及单位：人民币/元",
    "本合同的仪器设备，基本符合合同的规定，予以通过验收。",
    "分项报价表", "关于符合本国产品标准的声明函", "关于本国产品比例的声明函",
    "第一条采购货物清单", "单价（元）", "合计（元）", "合同总价", "（二）付款办法：",
})
_AMOUNT = r"(?:\d{1,7}|\d{1,3}(?:,\d{3}){1,2})(?:\.\d{1,6})?"


def _excerpt(text):
    if text in _HEADINGS or re.fullmatch(rf"{_AMOUNT}(?:\(台\))?|合同金额：{_AMOUNT}万元|到{_AMOUNT}%。", text):
        return text
    for pattern in (rf"^{_AMOUNT}%(?=，主要变动情况)", rf"支付合同总价{_AMOUNT}%合同款",
                    rf"小写：_?{_AMOUNT}(?=）)", rf"^{_AMOUNT}万元，比年初预算数减少{_AMOUNT}万元"):
        if hit := re.search(pattern, text):
            return hit.group()
    return None


def _attach_excerpts(row, check, indexes):
    if not row["passed"]:
        return
    heading_ids = set(row["basis"])
    row["basis_excerpts"] = []
    for idx in indexes.values():
        columns = {idx.get(fact["asset_id"]).col for fact in check.facts.values()
                   if fact["project_code"] == idx.project_code}
        for key in sorted(heading_ids):
            a = idx.get(key)
            if not a or (a.kind == "CELL" and a.col not in columns):
                continue
            snippet = a.text if a.text in _HEADINGS else "单位：万元" if a.text.endswith("单位：万元") else None
            if snippet:
                row["basis_excerpts"].append(dict(asset_id=key, page=a.page, quote=snippet))
    for key, fact in check.facts.items():
        a = indexes[fact["project_code"]].get(fact["asset_id"])
        if a and (excerpt := _excerpt(a.text)):
            row["evidence"][key].update(page=a.page, excerpt=excerpt)
    row["basis_scope"] = "仅展示已核验的表头、约定和数值短引，不作法律认定。完整业务字段可按 asset_id 调 v2_search。"


def review(project, out, offset, limit, *, excerpts=False):
    paths, indexes, probes, notes = sources(project, out)
    domain = "gov_budget_audit" if project == "G1" else "mfg_bom_audit"
    selected = probes[offset:offset + limit]
    rows = audit(domain, selected, indexes, paths) if selected else []
    for n, row in enumerate(rows, offset):
        row["offset"] = n
        row["review_id"] = digest([project, n, row["domain_version"], row["evidence"],
                                   sorted(i.source_sha256 for i in indexes.values())])
        if excerpts:
            _attach_excerpts(row, probes[n], indexes)
    return dict(project=project, domain=domain, offset=offset, total=len(probes),
                next_offset=offset+limit if offset+limit < len(probes) else None,
                documents={k: v.source_sha256 for k, v in indexes.items()}, rows=rows,
                limitations=notes["limitations"], legal_determination=None,
                **{k: v for k, v in notes.items() if k != "limitations"})
