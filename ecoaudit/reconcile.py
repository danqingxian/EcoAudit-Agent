"""Evidence-bound comparisons for explicitly labelled, non-regenerating carbon units."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import math
import re
import unicodedata

from ecoaudit.parser.assets import AssetIndex

NUMBER = r"(\d+(?:\.\d+)?)"
MASS = r"(kg|千克|公斤|t|吨)(?![A-Za-z])"
LINK = r"[:=]*(?:约为|为|约|按|计|取)?"
LABELS = {
    "fill_kg": r"(?<![年季月周日])(?:单次|一次|每次|整套)?(?:装填|填装|填充)量",
    "cycles": r"(?<![\d两二三四五六七八九十半上去每])(?:每年|全年|一年|年)(?:整套)?更换",
    "removed_kg": r"(?:年吸附量|年削减量|年吸附有机物量)",
    "waste_kg": r"(?:年废活性炭产生量|废活性炭(?:年)?产生量)",
}
PATTERNS = {key: re.compile(rx + LINK + NUMBER + (r"次" if key == "cycles" else MASS), re.I)
            for key, rx in LABELS.items()}
UNIT = re.compile(r"(?<![A-Z0-9])(?:DA|TA|AC|FA)[-_]?\d{1,6}(?![A-Z0-9])", re.I)
# All calculations here concern complete, non-regenerating equipment. Even
# explicit DA numbers cannot establish that two boxes belong to one batch.
UNSAFE = re.compile(
    r"现有(?:工程|项目|厂区)|原(?:有)?(?:项目|工程|厂区|厂址|环评)|原审批|已建工程|现状工程|"
    r"(?:迁建|搬迁|改建|扩建|改扩建|实施)前|"
    r"类比|参考项目|其他项目|举例|拟调整|不采用|未采用|技改前|改造前|再生|脱附|回用|部分更换|分批更换|"
    r"过滤棉|催化剂|(?:单|每|各)(?:个)?(?:活性炭)?(?:箱|级|层|室|吸附室|套|台|床)|"
    r"第[一二三四五六七八九十\d]+(?:级|箱|层|室|台)|(?:多|两|[二三四五六七八九十]|[2-9]|\d{2,})套|"
    r"每[半两二三四五六七八九十\d]+年|[年月季日]度?(?:活性炭)?(?:装填|填充|填装)量")
_YEAR = re.compile(r"/(?:年|a)", re.I)
SCOPE_WARNING = "排口可能连接多套设备。请核实同一版本、整套装填、全年报废批次及无再生回用等前提。"
BALANCE_BASIS = "本表按报告填写的年吸附量全额计入废炭，仅核对算术。若装置吸附能力不足，该结果只是假设值。疑点详情另按年吸附上限限制可计入的吸附量。"


def _text(value: str) -> str:
    # Preserve separators between digits. A PDF column break must not turn
    # '1 200 kg' into an unverified number or append digits to an outlet ID.
    text = unicodedata.normalize("NFKC", value).strip()
    return re.sub(r"(?<!\d)\s+|\s+(?!\d)", "", re.sub(r"(?<=\d)\s+(?=\d)", " ", text))


def _project_names(idx: AssetIndex) -> set[str]:
    names = set()
    for a in idx.assets:
        if a.kind not in ("TXT", "TBL", "ROW"):
            continue
        m = re.match(r"^(?:建设)?项目名称:(.+)", _text(a.text))
        if m:
            name = re.split(r"[|;。]|建设单位:|项目代码:", m[1])[0]
            if 2 <= len(name) <= 100:
                names.add(name)
    return names


def _quantity(field, match, tail):
    """Only accept a complete amount with the correct time and equipment basis."""
    year = _YEAR.match(tail)
    if year:
        if field == "fill_kg":
            return None
        tail = tail[year.end():]
    if field == "waste_kg" and not year and "年" not in match[0]:
        return None
    if tail and (tail[0] not in "。,;!?)、" or
                 re.match(r"[、,)](?:[0-9]|至|到|或|[~±/~—-])", tail)):
        return None
    if len(match[1]) > 18:
        return None
    value = float(match[1])
    if field == "cycles" and not value.is_integer():
        return None
    if field != "cycles" and match[2].lower() in ("t", "吨"):
        value *= 1000
    if (value <= 0 and field in ("cycles", "fill_kg")) or (value and not round(value, 6)):
        return None
    return round(value, 6)


def _record(code, facility, field, value, primary, matched, parts=()):
    row = dict(document=code, facility=facility, field=field, value=value, page=primary.page,
               asset_id=primary.asset_id, quote=primary.text, match=matched)
    if parts:
        row["source_parts"] = [{"asset_id": a.asset_id, "page": a.page, "quote": a.text} for a in parts]
    return row


def fields(a, code: str) -> list[dict]:
    """Fail closed for multi-outlet rows and unlabelled or unitless quantities."""
    s = _text(a.text)
    ids = {m[0].upper() for m in UNIT.finditer(s)}
    if len(ids) != 1 or UNSAFE.search(s):
        return []
    records = []
    for sentence in re.split(r"[。!?;]", s):
        if not UNIT.search(sentence):
            continue
        sentence = UNIT.sub(" ", sentence)
        for field, pattern in PATTERNS.items():
            for m in pattern.finditer(sentence):
                tail = sentence[m.end():]
                value = _quantity(field, m, tail)
                if value is not None:
                    unit = _YEAR.match(tail)
                    records.append(_record(code, next(iter(ids)), field, value, a, m[0] + (unit[0] if unit else "")))
    return records


_ID_HEADER = re.compile(r"(?:废气)?(?:排口|排放口|排气筒|设备|(?:治理)?设施)(?:编号|编码|标识)")
_HEADER = re.compile(r"(.+?)\((kg|t|千克|公斤|吨|次)(/(?:a|年))?\)", re.I)
_CONTINUATION = re.compile(r"(?:" + "|".join(LABELS.values()) + r")(?:约为|为|:|=|按|取)$")


def _table_records(idx: AssetIndex):
    """A single header and complete aligned cells on one page. No inferred carry-over IDs."""
    groups = defaultdict(lambda: defaultdict(dict))
    invalid = set()
    for a in idx.assets:
        if a.kind == "CELL" and a.table and a.row and a.col:
            key = (a.page, a.table)
            if a.col in groups[key][a.row]:
                invalid.add(key)
            groups[key][a.row][a.col] = a
    for key, rows in groups.items():
        if key in invalid or len(rows) < 2:
            continue
        header = rows[min(rows)]
        labels = {col: _text(cell.text) for col, cell in header.items()}
        ids = [col for col, text in labels.items() if _ID_HEADER.fullmatch(text)]
        title = " ".join(labels.values())
        if len(ids) != 1 or "活性炭" not in title or UNSAFE.search(title):
            continue
        id_col = ids[0]
        specs = {}
        for col, text in labels.items():
            m = _HEADER.fullmatch(text)
            if not m:
                continue
            label, unit, period = m.groups()
            if unit == "次":
                if label in ("年更换次数", "每年更换次数") or (label in ("更换次数", "更换频次") and period):
                    specs[col] = ("cycles", "每年更换", unit)
                continue
            for name, rx in LABELS.items():
                if name != "cycles" and re.fullmatch(r"(?:活性炭)?" + rx, label):
                    specs[col] = (name, label, unit + (period or ""))
        if not specs or len({spec[0] for spec in specs.values()}) != len(specs):
            continue
        for number in sorted(rows)[1:]:
            cells = rows[number]
            if cells.keys() != header.keys():
                continue
            facility = _text(cells[id_col].text).upper()
            line = " ".join(_text(c.text) for c in cells.values())
            if not UNIT.fullmatch(facility) or len(UNIT.findall(line)) != 1 or UNSAFE.search(line):
                continue
            for col, (name, label, unit) in specs.items():
                amount = _text(cells[col].text)
                if not re.fullmatch(NUMBER, amount):
                    continue
                obs = label + amount + unit
                match = PATTERNS[name].search(obs)
                value = _quantity(name, match, obs[match.end():]) if match else None
                if value is not None:
                    yield _record(idx.project_code, facility, name, value, cells[col], amount + unit,
                                  (header[id_col], cells[id_col], header[col], cells[col]))


def document_fields(idx: AssetIndex) -> list[dict]:
    """Keep all original evidence for a wrapped amount or header-derived unit."""
    records = []
    for pos, a in enumerate(idx.assets):
        if a.kind not in ("TXT", "TBL"):
            continue
        records.extend(fields(a, idx.project_code))
        if a.kind != "TXT" or pos + 1 >= len(idx.assets):
            continue
        following = idx.assets[pos + 1]
        if following.page != a.page or following.kind != "TXT":
            continue
        first = _text(a.text)
        if not UNIT.search(re.split(r"[。!?;]", first)[-1]) or not _CONTINUATION.search(first):
            continue
        second = _text(following.text)
        if not re.match(NUMBER, second) or UNIT.search(second) or UNSAFE.search(first + second):
            continue
        # Only the quantity may wrap. A bare device ID cannot label the next paragraph.
        joined = UNIT.sub(" ", first) + second
        boundary = len(joined) - len(second)
        for name, rx in PATTERNS.items():
            for m in rx.finditer(joined):
                if m.start(1) != boundary:
                    continue
                value = _quantity(name, m, joined[m.end():])
                ids = {v.upper() for v in UNIT.findall(first)}
                if value is not None and len(ids) == 1:
                    records.append(_record(idx.project_code, ids.pop(), name, value, a, m[0], (a, following)))
    records.extend(_table_records(idx))
    positions = {a.asset_id: i for i, a in enumerate(idx.assets)}
    for record in records:
        parts = record.get("source_parts", [record])
        context = period_sources(idx, [p["asset_id"] for p in parts], positions)
        if len(context) > len(parts):
            record["source_parts"] = context
    return records


def _fingerprint(idx: AssetIndex) -> bytes:
    """Ignore filenames and project-specific ID prefixes when comparing identical copies."""
    h = hashlib.sha256()
    for a in idx.assets:
        h.update(_text(a.text).encode("utf-8") + b"\0")
    return h.digest()


def _insufficient(reason):
    return {"status": "insufficient", "reason": reason, "evidence": [], "comparisons": []}


_YEAR_LABEL = r"(?<!\d)((?:19|20)\d{2})年(?!版|修订)"
_PHASE_LABEL = r"(?:第)?([一二三四五六七八九十\d]+)期(?:工程|项目)"
_OLD = r"(?:现有|原有|原)(?:工程|项目)|(?:技改|扩建|改扩建|迁建|改建)前"
_NEW = r"(?:改扩建|扩建|技改|新建|拟建|迁建|改建)(?:工程|项目)|(?:技改|扩建|改扩建|迁建|改建)后"
_PERIOD_TITLE = re.compile(
    rf"(?:(?:\d{{1,2}}[.、]){{1,3}}|\([一二三四五六七八九十\d]+\))?"
    rf"(?:{_YEAR_LABEL}度?|{_PHASE_LABEL}|{_OLD}|{_NEW}){{1,3}}"
    r"(?:概况|污染源|污染源分析|工程分析|核算|固体废物|废气治理|活性炭核算)?[:。]?")


def period_sources(idx, ids, positions):
    """Use original lines and only directly preceding, explicit same-page scope headings."""
    sources = []
    seen = set()
    for aid in ids:
        pos = positions[aid]
        row = idx.assets[pos]
        before = idx.assets[pos - 1] if pos else None
        heading = (before and before.page == row.page and before.kind == "TXT" and
                   row.kind in ("TXT", "TBL") and _PERIOD_TITLE.fullmatch(_text(before.text)))
        for asset in ([before, row] if heading else [row]):
            if asset.asset_id not in seen:
                sources.append({"asset_id": asset.asset_id, "page": asset.page, "quote": asset.text})
                seen.add(asset.asset_id)
    return sources


def statistical_basis(records):
    texts = [_text(p["quote"]) for row in records for p in row.get("source_parts", [row])]
    years = {y for t in texts for y in re.findall(_YEAR_LABEL, t)}
    equivalents = {name: str(n) for n, name in enumerate("一二三四五六七八九十", 1)}
    phases = {equivalents.get(p, p) for t in texts for p in re.findall(_PHASE_LABEL, t)}
    phases_of_work = [key for key, rx in (("existing", _OLD), ("proposed", _NEW))
                      if any(re.search(rx, t) for t in texts)]
    return tuple(sorted(years)), tuple(sorted(phases)), tuple(phases_of_work)


def conflicting_periods(records):
    return any(len(items) > 1 for items in statistical_basis(records))


def project_numbers(documents):
    """Use explicitly labelled government project numbers, not local file aliases."""
    pattern = re.compile(r"项目代码:?(\d{4}-\d{6}-\d{2}-\d{2}-\d{6})(?!\d)")
    return {m[1] for doc in documents for a in doc.assets if a.kind in ("ROW", "TXT")
            and "项目代码" in a.text.replace(" ", "") for m in pattern.finditer(_text(a.text))}


def reconcile(indices: list[AssetIndex], facility_id: str) -> dict:
    if not 2 <= len(indices) <= 8 or len({i.project_code for i in indices}) != len(indices):
        raise ValueError("请提供 2 至 8 个不同的文件编码。")
    facility_id = _text(facility_id).upper()
    if not UNIT.fullmatch(facility_id):
        raise ValueError("请使用 DA001、TA01、AC-01 或 FA01 一类明确标识。")
    paths = [str(i.source_pdf).replace("\\", "/").casefold() for i in indices if i.source_pdf]
    if len(set(paths)) != len(paths) or len({_fingerprint(i) for i in indices}) != len(indices):
        return _insufficient("文件来源或索引原文重复，不能相互佐证。请使用独立的报告与设备清单。")
    names = [_project_names(i) for i in indices]
    if any(len(ns) != 1 for ns in names) or any(ns != names[0] for ns in names[1:]):
        return _insufficient("项目名缺失、存在多个项目或名称不一致，已停止跨文件合并。")
    evidence = [f for idx in indices for f in document_fields(idx) if f["facility"] == facility_id]
    if conflicting_periods(evidence):
        return _insufficient("证据涉及不同年份或建设分期，请按同一统计期重新选择资料。")
    comparisons = []
    codes = [idx.project_code for idx in indices]
    missing = [code for code in codes if not any(r["document"] == code for r in evidence)]
    if missing:
        return _insufficient(f"{'、'.join(missing)} 未定位到 {facility_id} 的可比参数。"
                             "请核对编号、单位、整套范围及年度，必要时由复核人选证。")
    for name in PATTERNS:
        rows = [r for r in evidence if r["field"] == name]
        docs = {c: sorted({r["value"] for r in rows if r["document"] == c}) for c in codes}
        values = {r["value"] for r in rows}
        available = sum(bool(v) for v in docs.values())
        status = ("review" if available >= 2 and len(values) > 1 else
                  "consistent" if available == len(codes) else "insufficient")
        comparisons.append(dict(field=name, values=docs, status=status,
                                missing_documents=[c for c, v in docs.items() if not v],
                                evidence_ids=[p["asset_id"] for r in rows for p in r.get("source_parts", [r])]))
    statuses = {x["status"] for x in comparisons}
    return dict(project=next(iter(names[0])), facility=facility_id,
                status="review" if "review" in statuses else "consistent" if statuses == {"consistent"}
                else "partial" if "consistent" in statuses else "insufficient",
                comparisons=comparisons, evidence=evidence, note=SCOPE_WARNING)


def review_balance(idx: AssetIndex, fill_id: str, cycles_id: str, removal_id: str, waste_id: str) -> dict:
    """Recompute only from uniquely identified observations chosen by the reviewer."""
    if len(_project_names(idx)) != 1:
        raise ValueError("项目名缺失或不唯一，不能合并。")
    # Report period conflicts before row-level filters exclude historical lines.
    positions = {a.asset_id: i for i, a in enumerate(idx.assets)}
    requested = [fill_id, cycles_id, removal_id, waste_id]
    if all(aid in positions for aid in requested) and conflicting_periods(period_sources(idx, requested, positions)):
        raise ValueError("证据涉及不同年份或建设分期，已停止核算。")
    chosen = []
    records = document_fields(idx)
    for field, aid in zip(PATTERNS, requested):
        rows = [r for r in records if r["asset_id"] == aid and r["field"] == field]
        if len(rows) != 1:
            raise ValueError(f"{aid} 无法唯一定位 {field}，请核对字段、单位与设备标识。")
        chosen.append(rows[0])
    if len({r["facility"] for r in chosen}) != 1:
        raise ValueError("混入不同设施的证据，已停止核算。")
    if conflicting_periods(chosen):
        raise ValueError("证据涉及不同年份或建设分期，已停止核算。")
    m, n, r, waste = [row["value"] for row in chosen]
    expected = round(m * n + r, 6)
    return {"status": "consistent" if math.isclose(expected, waste, abs_tol=0.1, rel_tol=0.01) else "review",
            "formula": "年废炭量（kg）= 单次整套装填量（kg）× 年报废批次 + 年吸附量（kg）",
            "expected_kg": expected, "reported_kg": waste, "delta_kg": round(waste - expected, 6),
            "tolerance": "较大者取值，绝对 0.1 kg 或相对 1%，仅供筛查", "evidence": chosen,
            "basis_note": BALANCE_BASIS, "note": SCOPE_WARNING}
