"""Zero-registration intake. Identify a project independently of its file name."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import re

from ecoaudit.intake_identity import identify, normal, STAGES
from ecoaudit.intake_changes import changes
from ecoaudit.intake_decisions import (
    letter_matches, period_discrepancies, period_repeats, production_changes, volume_changes, wastewater_changes,
)
from ecoaudit.intake_procurement import add_explicit_fills, procurement_title
from ecoaudit.intake_equipment import inventory
from ecoaudit.intake_facts import attach_outlets, clean, fact, mass, observations


def _log(idx):
    for a in idx.assets:
        if a.kind not in ("TXT", "ROW"):
            continue
        s = clean(a.text)
        date = re.search(r"20\d\d[年./-]\d{1,2}[月./-]\d{1,2}日?", s)
        devices = set(re.findall(r"(?:TA|DA)\d+", s, re.I))
        values = re.findall(r"(?:实际装填量|本次装填量|实装量)[:为]?(\d+(?:\.\d+)?)(kg|吨|t)(?!/)", s)
        if date and len(devices) == len(values) == 1 and not re.search("预计|计划|设计|应填", s):
            yield fact(
                "fill_kg",
                mass(*values[0]),
                [a],
                "运行记录",
                date[0],
                next(iter(devices)).upper(),
                excerpt=a.text,
            )


def analyse(idx):
    doc = identify(idx)
    doc.update(
        code=idx.project_code,
        sha256=idx.source_sha256,
        pages=idx.n_pages,
        ocr_pages=sorted({a.page for a in idx.assets if "_OCR_" in a.asset_id}),
        candidates=[],
        facts=[],
    )
    if doc["stage"] == "unknown" and procurement_title(idx):
        doc.update(stage="procurement", kind="采购")
    if doc["kind"] in ("环评批复", "验收意见"):
        # An approval or opinion is not an independent design, measurement or operating record.
        return doc
    if doc["kind"] == "运行记录":
        doc["facts"] = list(_log(idx))
    elif doc["stage"] in ("eia", "acceptance"):
        for f in observations(idx, doc["stage"]):
            if f["role"] in ("原有工程", "多列口径待核", "零值列待核", "多设施注释待核", "规范上限"):
                doc["candidates"].append(f)
            else:
                doc["facts"].append(f)
    add_explicit_fills(doc, idx)
    attach_outlets(idx, doc["facts"])
    if not doc["facts"]:
        doc["warnings"].append("未定位到可直接核实的活性炭参数，不能按零填报。")
    return doc


def reason(a, b):
    """A project link is permission to inspect, never permission to subtract."""
    if not all(d["company"] and d["project"] for d in (a, b)):
        return "企业或项目名称缺失"
    if normal(a["company"]) != normal(b["company"]):
        return "建设单位不同，曾用名需核对主体证明"
    if normal(a["project"]) != normal(b["project"]):
        # A printed project title can include its exact construction unit.
        # Preserve both original titles and never strip a fuzzy company alias.
        short = [normal(d["project"]).removeprefix(normal(d["company"])) for d in (a, b)]
        if short[0] != short[1] or len(short[0]) < 6:
            return "工程名称或建设范围不同"
    if len(set(a["numbers"] + b["numbers"])) > 1:
        return "项目代码不一致"
    if a["phase"] and b["phase"] and a["phase"] != b["phase"]:
        return "建设分期不同"
    return ""


def _proof(d, f):
    return dict(
        code=d["code"],
        page=f["page"],
        ids=f["ids"],
        value=f["value"],
        unit=f["unit"],
        scope=f["scope"],
        role=f["role"],
        facility=f["facility"],
    )


def _num(f):
    return Decimal(str(f["value"]))


def _computed(docs, record):
    for d in docs:
        rows = d["facts"]

        def get(field, scope=None):
            return [f for f in rows if f["field"] == field and (not scope or scope in f["scope"])]

        for r in get("removal_kg_y"):

            def same(field):
                items = {
                    f["value"]: f
                    for f in get(field)
                    if f["facility"] == r["facility"] and f["page"] == r["page"]
                }
                return next(iter(items.values())) if len(items) == 1 else None

            x, y, z = same("fill_kg"), same("times_per_year"), same("waste_kg_y")
            if r["facility"] and x and y and z:
                value = _num(x) * _num(y) + _num(r)
                note = "与原文一致" if value == _num(z) else f"与原文 {z['value']:g} kg/年不同"
                record(
                    f"第{r['page']}页 {r['facility']} 按单次装填 × 年更换次数 + 吸附量核算，"
                    f"{x['value']:g} × {y['value']:g} + {r['value']:g} = {float(value):g} kg/年，{note}。",
                    (d, x),
                    (d, y),
                    (d, r),
                    (d, z),
                )
        for total in get("annual_kg"):
            fills, freq = [
                [r for r in rr if r["facility"] == total["facility"] and r["page"] == total["page"]]
                for rr in (get("fill_kg", "整套"), get("times_per_year", "年频次"))
            ]
            if len(fills) == len(freq) == 1:
                x, y = fills[0], freq[0]
                value = _num(x) * _num(y)
                check = (
                    "与表列年用量一致"
                    if value == _num(total)
                    else f"与表列 {_num(total):g} kg/年不同，请核实"
                )
                record(
                    f"第{total['page']}页 {total['facility']} 整套装填 {_num(x):g} kg × 每年 {_num(y):g} 次 = {value:g} kg/年，{check}。单级装填不重复累加。",
                    (d, x),
                    (d, y),
                    (d, total),
                )
        for t in get("waste_kg_y", "合计"):
            pieces = [f for f in get("waste_kg_y") if f["page"] == t["page"] and f["facility"]]
            if not pieces:
                labels = {f["scope"].split(" · ")[0] for f in get("fill_kg", "两级质量")}
                pieces = [f for f in get("waste_kg_y") if f["page"] == t["page"] and f["scope"] in labels]
            part = {(f["facility"] or f["scope"], f["value"]): f for f in pieces}
            if len(part) > 1 and len({k for k, _ in part}) == len(part):
                value = sum(_num(f) for f in part.values())
                check = "与原表合计一致" if value == _num(t) else "与记载合计不同，需核对是否漏列其他来源"
                record(
                    f"第{t['page']}页 {len(part)} 项废活性炭相加为 {value:g} kg/年，{check}。",
                    (d, t),
                    *((d, f) for f in part.values()),
                )
        for f in get("fill_kg", "最小"):
            rates = [
                x
                for x in get("times_per_year")
                if x["scope"] == f["scope"].split(" · ")[0] and x["page"] == f["page"]
            ]
            listed = [
                x
                for x in get("waste_kg_y", "表列")
                if x["page"] == f["page"] and x["scope"].split(" · ")[0] == f["scope"].split(" · ")[0]
            ]
            if len(rates) == len(listed) == 1:
                y, z = rates[0], listed[0]
                value = _num(f) * _num(y)
                note = "与该行表列数相同" if value == _num(z) else "与该行表列数不同"
                record(
                    f"第{f['page']}页 最小装填量 {_num(f):g} kg × 每年 {_num(y):g} 次 = {value:g} kg/年，{note}。请核实是否另含吸附的有机物。",
                    (d, f),
                    (d, y),
                    (d, z),
                )
        bare = [x for x in get("fill_kg") if not x["facility"] and x["scope"] in ("一次装填", "未注明")]
        if (
            len({f["value"] for f in bare}) > 1
            and len({f["page"] for f in bare}) > 1
            and not any(f["facility"] for f in get("fill_kg"))
        ):
            record(
                "不同位置的装填量记载不同，尚不能确认对应同一箱体或整套装置。"
                + "、".join(dict.fromkeys(f"第{x['page']}页 {x['value']:g} kg" for x in bare))
                + "。",
                *((d, x) for x in bare),
            )
        if d["stage"] == "acceptance":
            for rate in get("times_per_year", "季度"):
                xs = [
                    f
                    for f in rows
                    if f["page"] == rate["page"]
                    and (f["field"], f["role"]) in (("fill_kg", "转引设计"), ("trial_kg", "调试记录"))
                ]
                ys = [
                    f
                    for f in get("waste_kg_y")
                    if f["page"] == rate["page"] and f["role"] in ("预计达产", "转引设计")
                ]
                if len(xs) == len(ys) == 1:
                    x, y = xs[0], ys[0]
                    check = "与记载相符" if _num(x) * _num(rate) == _num(y) else "与记载不符"
                    record(
                        f"验收第{x['page']}页按每季度一次折算，{x['value']:g} kg × 4 = {x['value']*4:g} kg/年，{check}。这是估算，不能当全年实测。",
                        (d, x),
                        (d, rate),
                        (d, y),
                    )
                    periods = [
                        re.search(r"(\d{1,2})[~～至-](\d{1,2})月", f["excerpt"]) for f in (x, rate)
                    ]
                    if all(periods) and periods[0].groups() != periods[1].groups():
                        record(
                            f"验收第{x['page']}页表头写{periods[0][0]}，说明写{periods[1][0]}。原表统计期不同，需核对分批换炭台账。",
                            (d, x),
                            (d, rate),
                        )
            for f in get("fill_kg"):
                if f["role"] == "转引设计":
                    record(
                        f"第{f['page']}页装填量 {f['value']:g} kg 来自设计方案，尚不能证明实际装填量。",
                        (d, f),
                    )


def _project(group, load):
    d = group[0]
    slots = {s: [x["code"] for x in group if x["stage"] == s] for s in STAGES}
    checks, equipment, written_changes = [], [], []

    def record(text, *evidence, **detail):
        if text not in {x["text"] for x in checks}:
            checks.append(dict(text=text, evidence=[_proof(doc, f) for doc, f in evidence], **detail))

    approvals = [x for x in group if x["kind"] == "环评批复"]
    opinions = [x for x in group if x["kind"] == "验收意见"]
    plans = [x for x in group if x["stage"] == "eia" and x["kind"] != "环评批复"]
    acc = [x for x in group if x["stage"] == "acceptance" and x["kind"] not in ("运行记录", "验收意见")]
    logs = [x for x in group if x["kind"] == "运行记录"]
    _computed(group, record)
    for report in acc:
        for text, refs, metadata in period_discrepancies(report, load(report["code"])):
            record(text, *refs, **metadata)
        for text, refs, metadata in period_repeats(report, load(report["code"])):
            record(text, *refs, **metadata)
    if len(plans) == len(acc) == 1:
        a, b = plans[0], acc[0]
        if b["phase"] and not a["phase"]:
            record(
                f"同一工程，本次为{b['phase']}验收。仅核对两份文件的记载，不能用本次规模推断全厂减配。"
            )
        if b["year"] and a["year"] and b["year"] < a["year"]:
            record("验收早于本次环评，不能当作该环评的后续验收。")
        else:
            left, right = load(a["code"]), load(b["code"])
            for text, refs, metadata in volume_changes(
                a,
                b,
                left,
                right,
                (approvals if len(approvals) == 1 else []) + (opinions if len(opinions) == 1 else []),
                load,
            ):
                record(text, *refs, **metadata)
            for text, refs, metadata in production_changes(a, b, left, right):
                record(text, *refs, **metadata)
            for text, refs, metadata in wastewater_changes(a, b, left, right):
                record(text, *refs, **metadata)
            equipment = inventory(left, right)
            written_changes = changes(left, right)
            if written_changes:
                record(
                    f"两份文件有 {len(written_changes)} 项分期或设备增减的文字记载可核对，不据此推算全厂设备总量。"
                )
            for row in equipment + written_changes:
                row.update(left_code=a["code"], right_code=b["code"])
            for item in equipment:
                if "与两列数量之差不符" not in item["note"]:
                    continue
                evidence = []
                for doc, idx, side, field in ((a, left, "left", "before"), (b, right, "right", "after")):
                    ids = item[side + "_ids"]
                    page = max(idx.get(i).page for i in ids)
                    evidence.append(
                        (
                            doc,
                            dict(
                                page=page,
                                ids=ids,
                                value=item[field],
                                unit=item["unit"],
                                scope=item["name"],
                                role=doc["kind"],
                                facility="",
                            ),
                        )
                    )
                pending = re.search(r"暂未配置(\d+)", item["note"])
                if pending:
                    record(
                        f"{item['name']}在环评第{evidence[0][1]['page']}页列 {item['before']} 台，"
                        f"验收第{evidence[1][1]['page']}页列 {item['after']} 台，"
                        f"相差 {item['before']-item['after']} 台，备注写暂未配置 {pending[1]} 台。"
                        "需核对分期投产清单。",
                        *evidence,
                    )
            if equipment:
                changed = sum(r["before"] != r["after"] for r in equipment)
                record(
                    f"找到 {len(equipment)} 行可对照设备，{changed} 行数量不同。请结合本次验收范围核实。"
                )
            for q in (f for f in b["facts"] if f["role"] == "环评转引"):
                totals = [
                    f
                    for f in a["facts"]
                    if f["field"] == q["field"]
                    and f["scope"] in ("合计", "全厂")
                    and f["unit"] == q["unit"]
                ]
                if totals and len({f["value"] for f in totals}) == 1:
                    f = totals[0]
                    gap = _num(q) - _num(f)
                    message = "转引一致" if not gap else f"相差 {float(gap):g} kg/年，请核对原设计版本"
                    record(
                        f"废活性炭年产生量，环评第{f['page']}页合计 {f['value']:g} kg/年，"
                        f"验收第{q['page']}页转引 {q['value']:g} kg/年，{message}。这项核对不代表实际年产量。",
                        (a, f),
                        (b, q),
                    )
            for f in b["facts"]:
                if f["role"] in ("调试记录", "预计达产"):
                    record(
                        f"验收第{f['page']}页 {f['value']:g} {f['unit']} 属于{f['role']}，不可代替完整年度实绩。",
                        (b, f),
                    )
    elif len(plans) > 1 or len(acc) > 1:
        record("存在多个同阶段版本，分别保留。需明确适用版本才能做跨期差额计算。")
    for text, refs, metadata in letter_matches(approvals, acc + opinions, load):
        record(text, *refs, **metadata)
    links = []
    for log in logs:
        for entry in log["facts"]:
            # Only compare an explicitly identified device with a single design mass.
            if slots["procurement"] and (len(logs) != 1 or not entry.get("single_assembly")):
                continue
            if len(plans) != 1 or plans[0]["phase"] != log["phase"]:
                continue
            plan = plans[0]
            if plan["year"] and int(entry["scope"][:4]) < plan["year"]:
                continue
            refs = [
                r
                for r in plan["facts"]
                if r["field"] == "fill_kg"
                and r["facility"] == entry["facility"]
                and (not slots["procurement"] or r.get("single_assembly"))
                and r["scope"] in ("整套", "一次装填", "单次", "未注明", "整套单次")
                and r["role"] == "环评设计"
            ]
            if len({r["value"] for r in refs}) == 1:
                r = refs[0]
                gap = _num(entry) - _num(r)
                links.append(entry["facility"])
                record(
                    f"{entry['facility']} 在{entry['scope']}记录装填 {entry['value']:g} kg，"
                    f"与第{r['page']}页设计值 {r['value']:g} kg 的差为 {float(gap):g} kg。仅核对本次，不能据此推算全年。",
                    (plan, r),
                    (log, entry),
                )
    if not d["company"] or not d["project"] or d["stage"] == "unknown":
        action = "请向建设单位索取清晰封面和项目基本信息页，核对企业全称、项目名称、日期与分期。"
    elif len(plans) > 1 or len(acc) > 1:
        action = "请档案管理员确认本次适用版本、批复号及对应验收范围。"
    elif not plans and approvals:
        action = "本批已有环评批复，请补充批复所对应的环评报告及设备清单。"
    elif not plans:
        action = "请企业项目负责人提供本工程对应的环评批复及设备清单，注明分期和项目代码。"
    elif any(r.get("kind") == "equipment_volume" for r in checks):
        action = "请设备负责人核对设备铭牌、实际投料记录和配套废气收集能力。"
    elif any(r.get("kind") == "production_scope" for r in checks):
        action = "请项目负责人核对本次验收范围与分期投产清单。"
    elif any(r.get("kind")=="wastewater_route" for r in checks):
        action = "请环保负责人核对废水管线竣工图、分流记录和接收设施的负荷。"
    elif slots["procurement"]:
        action = "请采购和运维负责人核对合同版本、设施编号、整套单次装填口径及到货和当次称重记录。采购要求不能证明已投用。"
    elif any("不同位置" in x["text"] for x in checks):
        action = "请运维负责人提供逐箱装填记录，列出日期、设施编号、单箱与整套质量，核对两处口径。"
    elif links:
        action = "本次装填记录已核对。请运维负责人补齐同设施全年的更换日期和称重记录，再核年用量。"
    elif any("不符" in r["note"] for r in equipment):
        row = next(r for r in equipment if "不符" in r["note"])
        action = (
            f"请设备负责人提供{row['name']}的分期投产清单，核对设计、已装及待装台数，原表备注与差额不符。"
        )
    elif not any(x["facts"] for x in group):
        action = "请环保负责人补充本期治理设施参数表，注明设施、装填量、计量单位与更换周期。"
    else:
        devices = sorted(
            {
                f["facility"]
                for x in plans
                for f in x["facts"]
                if f["facility"] and f["field"] == "fill_kg"
            }
        )
        devices = [device for device in devices if device.startswith("TA")] or devices
        action = (
            "请运维负责人提供"
            + ("、".join(devices[:4]) or "本期各设施")
            + "的换炭台账，注明日期、设施编号、本次实际装填量及单位。"
        )
    if logs and not links:
        record("收到运行记录，但设施、日期、工程分期或质量口径不足以与设计逐项对应，原判断保留。")
    if not checks:
        record("已保留原文及口径，现有材料尚不足以核实实际运行情况。")
    return dict(
        company=d["company"],
        project=d["project"],
        stages=slots,
        codes=[x["code"] for x in group],
        findings=[x["text"] for x in checks],
        checks=checks,
        equipment=equipment,
        written_changes=written_changes,
        action=action,
    )


def review(documents, load):
    """No transitive joins through a third, incompletely identified document."""
    groups, refused = [], []
    compatible = {d["code"]: {d["code"]} for d in documents}
    for i, a in enumerate(documents):
        for b in documents[i + 1 :]:
            why = reason(a, b)
            if why:
                refused.append(dict(left=a["code"], right=b["code"], reason=why))
            else:
                compatible[a["code"]].add(b["code"])
                compatible[b["code"]].add(a["code"])
    # Only identical neighbourhoods may form a group. An unspecified phase
    # compatible with two mutually exclusive phases cannot bridge the two.
    partitions = {}
    for doc in documents:
        key = frozenset(compatible[doc["code"]])
        if any(compatible[c] != key for c in key):
            doc = dict(doc, warnings=doc["warnings"] + ["分期或项目代码存在多种匹配，请补充分期范围。"])
            groups.append([doc])
        else:
            partitions.setdefault(key, []).append(doc)
    groups.extend(partitions.values())
    return [_project(group, load) for group in groups], refused


def checklist_digest(projects, title=""):
    """Legacy export field, a deterministic index, never a conversational answer."""
    exact = [p for p in projects if p["company"] and normal(p["company"]) in normal(title)]
    out = []
    for p in exact or projects:
        gaps = (
            ["缺少对应验收资料，设备实际台数尚不能核对。"]
            if p["stages"]["eia"] and not p["stages"]["acceptance"]
            else []
        )
        out.append(" · ".join([p["company"] or "身份待确认", *gaps, *p["findings"], p["action"]]))
    return "本地核查清单（未调用智能体）\n" + "\n".join(out)
