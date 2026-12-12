"""Evidence-bound comparisons for explicitly labelled, non-regenerating carbon units."""
from __future__ import annotations

import math
import re
import unicodedata

from ecoaudit.parser.assets import AssetIndex

NUMBER = r"(\d+(?:\.\d+)?)"
MASS = r"(kg|千克|公斤|t|吨)(?![A-Za-z])"
LINK = r"[\s:：=]*(?:约为|为|约|按|计|取)?"
PATTERNS = {
    "fill_kg": re.compile(r"(?:单次|一次|每次|整套)?(?:装填|填装|填充)量" + LINK + NUMBER + MASS, re.I),
    "cycles": re.compile(r"(?:每年|全年|年)(?:整套)?更换" + LINK + NUMBER + r"次"),
    "removed_kg": re.compile(r"(?:年吸附量|年削减量|年吸附有机物量)" + LINK + NUMBER + MASS, re.I),
    "waste_kg": re.compile(r"废活性炭(?:年)?产生量" + LINK + NUMBER + MASS, re.I),
}
UNIT = re.compile(r"(?<![A-Z0-9])(?:DA|TA|AC|FA)[-_]?\d{1,6}(?![A-Z0-9])", re.I)
SCOPE_WARNING = "排口可能连接多套设备。请核实同一版本、整套装填、全年报废批次及无再生回用等前提。"
BALANCE_BASIS = "本表按报告填写的年吸附量全额计入废炭，仅核对算术。若装置吸附能力不足，该结果只是假设值。疑点详情另按年吸附上限限制可计入的吸附量。"


def _text(value: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))


def _project_names(idx: AssetIndex) -> set[str]:
    names = set()
    for a in idx.assets:
        if a.kind not in ("TXT", "TBL", "ROW"):
            continue
        m = re.match(r"^(?:建设)?项目名称[:：](.{2,100})", _text(a.text))
        if m:
            names.add(re.split(r"[|；;。]|建设单位[:：]|项目代码[:：]", m[1])[0])
    return names


def fields(a, code: str) -> list[dict]:
    """Fail closed for multi-outlet rows and unlabelled or unitless quantities."""
    s = _text(a.text)
    ids = {m[0].upper() for m in UNIT.finditer(s)}
    if len(ids) != 1 or re.search(r"类比|参考项目|其他项目|举例|单箱|每箱|每级|单级|拟调整|不采用", s):
        return []
    records = []
    for field, pattern in PATTERNS.items():
        for m in pattern.finditer(s):
            value = float(m[1])
            if field != "cycles" and m[2].lower() in ("t", "吨"):
                value *= 1000
            if not math.isfinite(value) or (value <= 0 and field in ("cycles", "fill_kg")):
                continue
            records.append(dict(document=code, facility=next(iter(ids)), field=field, value=round(value, 6),
                                page=a.page, asset_id=a.asset_id, quote=a.text, match=m[0]))
    return records


def reconcile(indices: list[AssetIndex], facility_id: str) -> dict:
    if not 2 <= len(indices) <= 8 or len({i.project_code for i in indices}) != len(indices):
        raise ValueError("请提供 2 至 8 个不同的文件编码。")
    facility_id = _text(facility_id).upper()
    if not UNIT.fullmatch(facility_id):
        raise ValueError("请使用 DA001、TA01、AC-01 或 FA01 一类明确标识。")
    names = [_project_names(i) for i in indices]
    if any(len(ns) != 1 for ns in names) or any(ns != names[0] for ns in names[1:]):
        return {"status": "insufficient", "reason": "项目名缺失、存在多个项目或名称不一致，已停止跨文件合并。",
                "evidence": [], "comparisons": []}
    evidence = [f for idx in indices for a in idx.assets if a.kind in ("TXT", "TBL")
                for f in fields(a, idx.project_code) if f["facility"] == facility_id]
    comparisons = []
    codes = [idx.project_code for idx in indices]
    for name in PATTERNS:
        rows = [r for r in evidence if r["field"] == name]
        docs = {c: sorted({r["value"] for r in rows if r["document"] == c}) for c in codes}
        values = {r["value"] for r in rows}
        status = ("insufficient" if not all(docs.values()) else
                  "review" if len(values) > 1 else "consistent")
        comparisons.append(dict(field=name, values=docs, status=status,
                                evidence_ids=[r["asset_id"] for r in rows]))
    statuses = {x["status"] for x in comparisons}
    return dict(project=next(iter(names[0])), facility=facility_id,
                status="review" if "review" in statuses else "partial" if "consistent" in statuses else "insufficient",
                comparisons=comparisons, evidence=evidence, note=SCOPE_WARNING)


def review_balance(idx: AssetIndex, fill_id: str, cycles_id: str, removal_id: str, waste_id: str) -> dict:
    """Recompute only from uniquely identified observations chosen by the reviewer."""
    if len(_project_names(idx)) != 1:
        raise ValueError("项目名缺失或不唯一，不能合并。")
    chosen = []
    for field, aid in zip(PATTERNS, (fill_id, cycles_id, removal_id, waste_id)):
        asset = idx.get(aid)
        rows = [] if not asset else [r for r in fields(asset, idx.project_code) if r["field"] == field]
        if len(rows) != 1:
            raise ValueError(f"{aid} 无法唯一定位 {field}，请核对字段、单位与设备标识。")
        chosen.append(rows[0])
    if len({r["facility"] for r in chosen}) != 1:
        raise ValueError("混入不同设施的证据，已停止核算。")
    m, n, r, waste = [row["value"] for row in chosen]
    expected = round(m * n + r, 6)
    return {"status": "consistent" if math.isclose(expected, waste, abs_tol=0.1, rel_tol=0.01) else "review",
            "formula": "年废炭量（kg）= 单次整套装填量（kg）× 年报废批次 + 年吸附量（kg）",
            "expected_kg": expected, "reported_kg": waste, "delta_kg": round(waste - expected, 6),
            "tolerance": "较大者取值，绝对 0.1 kg 或相对 1%，仅供筛查", "evidence": chosen,
            "basis_note": BALANCE_BASIS, "note": SCOPE_WARNING}
