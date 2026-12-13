"""Phase-aware carbon observations. A project timeline is not a statement of compliance."""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from itertools import combinations
import json
import re
from typing import Mapping

from ecoaudit.carbon_compare import extract, NAMES
from ecoaudit.equipment import _identity, _tables, paired_titles
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.reason.ledger import Ledger
from ecoaudit.reason.topology import extract_topology
from ecoaudit.reconcile import _text, document_fields, period_sources, project_numbers, statistical_basis, UNIT

STAGES = {"eia": "环评", "procurement": "采购", "permit": "排污许可", "acceptance": "验收/运行"}
NATURE = {"eia": "环评设计", "procurement": "采购要求", "permit": "许可记载",
          "acceptance": "验收记载待核", "unknown": "阶段待核"}
LABEL = {**NAMES, "removed_kg_y": "年吸附量", "ratio": "动态吸附比例",
         "boxes": "吸附箱数", "cycle_months": "日历间隔"}
SINGLE = {"单箱或单级", "单次更换量", "下限", "产废周期"}


def has_multiple_units(idx):
    found = set()
    for asset in idx.assets:
        for m in UNIT.finditer(asset.text):
            found.add(m[0].upper())
            if len(found) > 1:
                return True
    return False


def infer_stage(idx):
    title = "".join(_text(a.text) for a in idx.assets if a.page == 1 and a.kind == "TXT")[:400]
    for stage, pattern in (("acceptance", r"验收(?:监测|调查|报告)|运行台账"),
                           ("permit", r"排污许可证(?:副本)?"), ("procurement", r"采购技术|招标文件|采购合同"),
                           ("eia", r"环境影响(?:报告|登记|评价文件)")):
        if re.search(pattern, title):
            return stage
    return "unknown"


def _identity_check(items):
    first = items[0][1]
    if len(items) == 1:
        titles = _identity(first)
        name = next(iter(titles)) if len(titles) == 1 else first.project_code
        return name, {first.project_code: titles.get(name, [])}
    names, anchors = set(), {}
    if len(project_numbers([doc for _, doc in items])) > 1:
        raise ValueError("建设项目代码不同，不能合并账本")
    for (_, source), (_, doc) in combinations(items, 2):
        left, right = paired_titles(source, doc)
        if len(left) != 1 or left.keys() != right.keys():
            raise ValueError("项目名称缺失、多义或不一致，不能合并账本")
        name = next(iter(left))
        names.add(name)
        anchors[source.project_code] = left[name]
        anchors[doc.project_code] = right[name]
    if len(names) != 1:
        raise ValueError("跨阶段项目名称不唯一")
    return names.pop(), anchors


def _nature(stage, r):
    role = r["role"]
    if "环评转引" in role:
        return "环评转引"
    if "设计估算" in role or (stage == "acceptance" and "设备规格" in role):
        return "转引设计" if "设计估算" in role else "设备规格"
    if "折算" in role or "登记表" in role or "下限" in role:
        return role
    if r.get("derived"):
        return "推算"
    return NATURE[stage]


def _cell_covering(table, ref, col):
    """Only borrow a merged value when its drawn cell covers this physical row."""
    if not ref.bbox:
        return None
    cells = [r[col] for r in table.values() if col in r and r[col].page == ref.page and r[col].bbox
             and r[col].bbox[1] <= ref.bbox[1]+1 and r[col].bbox[3] >= ref.bbox[3]-1]
    return cells[0] if len(cells) == 1 else None


def _capacity_cells(idx, rows):
    tables = _tables(idx)
    for r in rows:
        if r["field"] != "fill_kg" or not r["facility"]:
            continue
        ref = idx.get(r["ids"][-1])
        if not ref or ref.kind != "CELL" or ref.table not in tables:
            continue
        table = tables[ref.table]
        for field, header_rx, factor, unit in (
            ("ratio", r"活性炭(?:有机废气|动态)?吸附量\(kg/t\)", .001, "比例"),
            ("removed_kg_y", r"本项目VOCs吸附量\(t/(?:a|年)\)", 1000, "kg/年"),
        ):
            heads = [a for k, cols in table.items() if k < ref.row for a in cols.values()
                     if re.fullmatch(header_rx, _text(a.text), re.I)]
            if len(heads) != 1:
                continue
            h = heads[0]
            cell = _cell_covering(table, ref, h.col)
            if not cell or not re.fullmatch(r"\d{1,6}(?:\.\d+)?", _text(cell.text)):
                continue
            value = round(float(_text(cell.text)) * factor, 8)
            if field == "ratio" and not 0 < value <= 1:
                continue
            yield dict(r, field=field, value=value, unit=unit, scope="排口",
                       excerpt=f"{h.text} {cell.text}", ids=[*r["ids"], h.asset_id, cell.asset_id])


def _rows(idx, stage):
    rows = extract(idx, stage == "acceptance", preserve_sources=True)
    rows += list(_capacity_cells(idx, rows))
    alias = {"cycles": "times_per_year", "waste_kg": "waste_kg_y", "removed_kg": "removed_kg_y"}
    for z in document_fields(idx):
        field = alias.get(z["field"], z["field"])
        ids = [a["asset_id"] for a in z.get("source_parts", [])] + [z["asset_id"]]
        if any(r["field"] == field and set(ids).intersection(r["ids"]) for r in rows):
            continue
        # A secondary extractor must not upgrade a quoted design to an observation.
        role = "环评记载" if stage == "eia" else "原件列示待核"
        if stage == "acceptance" and re.search("环评|设计|估算", z["quote"]):
            role = "环评转引" if "环评" in z["quote"] else "设计估算"
        unit = {"fill_kg": "kg", "times_per_year": "次/年"}.get(field, "kg/年")
        rows.append(dict(field=field, value=z["value"], ids=ids, scope="排口", role=role,
                         excerpt=z["match"], facility=z["facility"], page=z["page"], unit=unit))
    for a in idx.assets:
        if a.kind != "TXT":
            continue
        txt = _text(a.text)
        box = re.search(r"(?:配套|配置|共设|设有)([1-9]\d?)个活性炭吸附箱", txt)
        if box and "单个箱体" in txt:
            matches = [r for r in rows if r["field"] == "fill_kg" and r["scope"] == "单箱或单级"
                       and a.asset_id in r["ids"]]
            if len(matches) == 1:
                rows.append(dict(matches[0], field="boxes", unit="箱", value=int(box[1]),
                                 excerpt=box[0], scope="合计", ids=[a.asset_id]))
        ids = set(UNIT.findall(txt.upper()))
        ratio = re.search(r"活性炭(?:动态)?吸附(?:比例|率|量)(?:取|为|:)?(\d+(?:\.\d+)?)%(?![-~至])", txt)
        if (ratio and len(ids) == 1 and 0 < float(ratio[1]) <= 100 and stage == "eia"
                and not re.search(r"原有|参考|上限|不低于|下限|设计前|例示|[~至]", txt)):
            rows.append(dict(field="ratio", value=float(ratio[1])/100, ids=[a.asset_id], unit="比例",
                             excerpt=ratio[0], facility=next(iter(ids)), scope="排口",
                             role="环评记载", page=a.page))
    return rows


def _witnesses(idx, row, topology):
    """Only explicit IDs bind an outlet. A process/flow match remains a candidate."""
    unit = row["facility"]
    direct = str(unit).upper()
    text = _text("".join(idx.get(k).text for k in row["ids"] if idx.exists(k)))
    if direct:
        matches = [e for e in topology if direct in (e["facility"], e["outlet"]) and e["status"] == "observed"]
        return direct, matches, "explicit"
    if row["field"] == "waste_kg_y" or (row["scope"] == "合计" and
            re.search("项目吸附箱|总装填质量", text)):
        return "", [], "project"
    nearby = [e for e in topology if e["process"] and e["process"] in text]
    if not nearby:
        nearby = [e for e in topology if e.get("airflow_m3_h") and
                  re.search(rf"(?<!\d){e['airflow_m3_h']:g}(?:N?m3|立方米)/h", text, re.I)]
    return "", nearby, "candidate" if nearby else "unassigned"


def _key(address):
    raw = json.dumps(address, sort_keys=True, ensure_ascii=False).encode()
    return "v_" + sha256(raw).hexdigest()[:24]


def _clauses(ledger, rows):
    """Bind formulas to an explicit row, source passage or single outlet in one document."""
    def relate(key, label, formula, args, kind, fn, rtol=0):
        if len(set(args)) != len(args):
            return
        cid = key + "_" + _key(args)
        ledger.relate(cid, label, formula, args, kind, lambda v: fn(*(v[a] for a in args)),
                      rtol=rtol, source="同文档同范围的工程记载，仅核对算术")
    groups = defaultdict(lambda: defaultdict(set))
    for r in rows:
        addr = r["address"]
        if not r["outlet_or_facility"] or r["scope"] in SINGLE or r["derived"] or addr["shared"]:
            continue
        if r["nature"] not in ("环评设计", "采购要求", "许可记载"):
            continue
        basis = addr["period"]
        if any(len(items) > 1 for items in basis):
            continue
        groups[(r["document"], r["outlet_or_facility"], addr["nature"], basis)][r["field"]].add(r["var"])
    for (_, unit, _, _), fields in groups.items():
        names = ("fill_kg", "times_per_year", "ratio", "removed_kg_y")
        if all(len(fields[k]) == 1 for k in names):
            keys = [next(iter(fields[k])) for k in names]
            relate("capacity", f"{unit} 活性炭年容量 ≥ 年吸附量", "装填量 × 批次 × 吸附比例 ≥ 年吸附量 (kg/年)",
                   keys, "ge", lambda m, n, s, r: (m*n*s, r))

    # A common paragraph supplies local binding. Do not borrow another outlet's count.
    for box in rows:
        if box["field"] != "boxes":
            continue
        def twins(scope):
            return {r["var"] for r in rows if r["document"] == box["document"] and
                    r["field"] == "fill_kg" and r["scope"] == scope and r["nature"] == box["nature"]
                    and r["outlet_or_facility"] == box["outlet_or_facility"]
                    and r["address"]["period"] == box["address"]["period"]
                    and set(r["ids"]).intersection(box["ids"])}
        single, total = twins("单箱或单级"), twins("合计")
        if len(single) == len(total) == 1:
            relate("boxes", "活性炭单箱与总量", "箱数 × 单箱量 = 总量 (kg)",
                   [box["var"], *single, *total], "eq", lambda count, m, total: (count*m, total), .01)


def _address(project, idx, stage, row, edges):
    direct, matches, status = _witnesses(idx, row, edges)
    facilities = {e["facility"] for e in matches if e["facility"]}
    processes = sorted({e["process"] for e in matches if e["process"]})
    candidates = sorted({e["outlet"] for e in matches})
    nature = _nature(stage, row)
    # A shared outlet is not evidence of one specific treatment unit.
    facility = direct if direct.startswith(("TA", "FA", "AC")) else ""
    if direct and len(facilities) == 1 and all(e["facility"] for e in matches):
        facility = next(iter(facilities))
    outlet = direct if direct.startswith("DA") else ""
    if row.get("months") and row["field"] == "cycle_days":
        row.update(field="cycle_months", value=row["months"], unit="月")
    # Do not collapse identical amounts with unrelated or unproven scope.
    address = dict(project=project, line=None, process=processes if direct else [],
                   facility=facility, outlet=outlet, subject=direct, stage=stage, nature=nature,
                   shared=bool(direct and (len(candidates) > 1 or len(facilities) > 1 or len(processes) > 1)),
                   metric=row["field"], scope=row["scope"], unit=row["unit"], role=row["role"], period=row["period"],
                   document=idx.project_code, sha256=idx.source_sha256, derived=bool(row.get("derived")))
    if not direct or address["shared"]:
        address["passage"] = row["ids"][-1]
    row.update(document=idx.project_code, stage=stage, nature=nature, derived=address["derived"],
               address=address, var=_key(address), outlet_or_facility=direct,
               association=status, candidate_outlets=candidates if not direct else [])
    return address


def _links(edges):
    """Same outlet and process across phases is a lead, not a licence to pool claims."""
    observed = [e for e in edges if e["status"] == "observed"]
    for i, left in enumerate(observed):
        for right in observed[i+1:]:
            if (left["stage"] == right["stage"] or not left["outlet"] or
                    left["outlet"] != right["outlet"] or not left["process"] or
                    left["process"] != right["process"]):
                continue
            if left["facility"] and right["facility"] and left["facility"] != right["facility"]:
                continue
            yield dict(status="candidate", outlet=left["outlet"], process=left["process"],
                       documents=[left["document"], right["document"]], ids=[*left["ids"], *right["ids"]])


def add_scoped_carbon(ledger: Ledger, documents):
    items = list(documents.items() if isinstance(documents, Mapping) else documents)
    if not items:
        raise ValueError("至少需要一份原件索引")
    codes, versions = set(), set()
    for stage, idx in items:
        if stage not in STAGES and not (len(items) == 1 and stage == "unknown"):
            raise ValueError("文档阶段无效")
        inferred = infer_stage(idx)
        if inferred not in ("unknown", stage):
            raise ValueError(f"{idx.project_code} 封面阶段与所选阶段不一致")
        if not idx.project_code or idx.project_code in codes or idx.source_sha256 in versions:
            raise ValueError("缺少文档编号、文档编号重复或同一原件被重复使用")
        if len(items) > 1 and not re.fullmatch("[0-9a-f]{64}", idx.source_sha256 or ""):
            raise ValueError("跨文档需要有原件 SHA-256 的索引")
        codes.add(idx.project_code)
        versions.add(idx.source_sha256)
    project, anchors = _identity_check(items)
    edges, records = [], []
    slots = {k: dict(stage=k, label=label, status="missing", documents=[]) for k, label in STAGES.items()}
    pending = []
    for stage, idx in items:
        doc = dict(code=idx.project_code, sha256=idx.source_sha256)
        if stage in slots:
            slots[stage]["documents"].append(doc)
            slots[stage]["status"] = "available"
        else:
            pending.append(doc)
        topology = extract_topology(idx)
        edges.extend(dict(e, document=idx.project_code, stage=stage) for e in topology)
        positions = {a.asset_id: n for n, a in enumerate(idx.assets)}
        for row in _rows(idx, stage):
            if not row["ids"] or not all(idx.exists(aid) for aid in row["ids"]):
                raise ValueError("账图原文锚点无效")
            parts = period_sources(idx, row["ids"], positions)
            row["period"] = statistical_basis(parts)
            row["period_ids"] = [a["asset_id"] for a in parts if a["asset_id"] not in row["ids"]]
            address = _address(project, idx, stage, row, topology)
            key = row["var"]
            subject = row["outlet_or_facility"] or row["scope"]
            metric = LABEL.get(row["field"], row["field"])
            ledger.var(key, f"{idx.project_code} {subject} {row['nature']} {metric}", row["unit"])
            ledger.vars[key].address = address
            for aid in row["ids"]:
                anchor = idx.get(aid)
                ledger.observe(key, row["value"], aid, anchor.page,
                               "param_table" if anchor.kind == "CELL" else "text", anchor.text[:90])
            records.append(row)
    _clauses(ledger, records)
    ledger.lifecycle = dict(project=project, project_evidence=anchors, stages=list(slots.values()),
                            pending=pending, topology=edges, observations=records, links=list(_links(edges)))
    return ledger


def build_lifecycle_ledger(documents: Mapping[str, AssetIndex] | list[tuple[str, AssetIndex]]) -> Ledger:
    """Accept stage-index pairs including distinct versions of one stage; never overwrite a version."""
    return add_scoped_carbon(Ledger("lifecycle"), documents)
