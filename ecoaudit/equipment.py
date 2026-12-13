"""Compare the EIA equipment schedule with a separate as-built inventory.

Use cell evidence or an unambiguous numbered text table. No fuzzy project joins,
implicit zeroes, or substitution of the acceptance report's design column.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import re
import unicodedata

from ecoaudit.parser.assets import AssetIndex

NAME = re.compile(r"^(?:主要|生产|主要生产|主要工艺|主要生产工艺)?(?:设备|生产设施|机械设备|设备或设施|设备设施|设施|机器|设备及设施|装备|设备/设施|仪器设备)(?:名称|名|名称及型号|名称及规格)?$|^名称$")
UNIT = r"(?:台|套|个|条|组|座|间|只|把|辆|支|线|台套|批|部|根|块|台/套)"
COUNT = re.compile(rf"^(\d{{1,6}})(?:\.0+)?({UNIT})?$")
HEADER_UNIT = re.compile(rf"[(（]({UNIT})[)）]|/({UNIT})$")
AFTER = re.compile(r"(?:(?:迁|改|扩|新|搬|技改|实施|投产|建成|改造|建设|技改完成|项目完成|调整|达产|项目实施|改扩)建?后|全厂合计|全厂总|本项目建成)")
BEFORE = re.compile(r"现有|原有|原环评|原项目|原审批|原核定|原工程|原厂|已建|[建改造施产]前|迁建前")
DELTA = re.compile(r"变化|变动|增减|差值|差异|增量|削减|淘汰|减少|替代|拆除")
OBSERVED = re.compile(r"实际|实建|验收|建成数量|实际配备|实有|现有实测|已配备|实配|实装")
PLANNED = re.compile(r"环评|设计|批复|审批|批准|计划|拟建|规划")
SKIP = re.compile(r"监测仪器|检测仪器|噪声|源强|声功率|排放|原辅材料|治理效率|监测设备|监测期间|监测工况|检测期间")
NOTICE = ("仅比较可识别的设备数量。差异需核实建设阶段、统计范围及变更依据，"
          "相同数量不能证明型号、工况或治理能力相同。缺行不作零台处理。")
# Notes can include contact details. Only expose complete clauses composed of
# known equipment terms and changes, never free text from the rest of the cell.
CHANGE_CLAUSE = re.compile(
    r"(?:配套设备|附属设备|设备|装置|生产线|喷枪|喷头|风机|喷台|烘箱|喷漆房|吸附箱|活性炭箱)?"
    rf"(?:(?:数量)?(?:由[0-9]{{1,4}}{UNIT})?(?:减少至?|增加至?|减至|增至|改为|调整为|新增|多|少)[0-9]{{1,4}}{UNIT}"
    r"|(?:已)?(?:取消|拆除)|(?:暂未|尚未|未)建(?:设|成)?|改为外协)"
)


def norm(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s)).replace("×", "*").casefold()


def _title(value):
    return re.sub(r"(?<=项目)\((?:先行|阶段性|部分|分期)(?:验收)?\)$", "", value.strip("《》“”"))


_HEADING = re.compile(
    r"(?P<title>[^。:;《》“”|!?]{5,115}项目)"
    r"(?:(?P<eia>环境影响补充分析(?:报告)?|(?:一般)?变动环境影响分析(?:报告)?)|"
    r"(?:\((?P<phase>第[一二三四五六七八九十百\d]{1,4}阶段)\))?"
    r"(?P<acceptance>(?:竣工)?(?:环境保护|环保)验收(?:意见|(?:监测|调查)?报告[书表]?)))"
)


def cover_identity(idx: AssetIndex) -> dict | None:
    """Match only a complete leading title, allowing a line break inside any word."""
    lines = [a for a in idx.assets if a.page == 1 and a.kind == "TXT"][:8]
    text, ids = "", []
    for a in lines:
        part = norm(a.text)
        if not text and re.fullmatch(r"(?:\d{1,3}(?:/\d{1,3})?|[a-z -]+:(?:non-)?confidential)", part):
            continue
        text += part
        ids.append(a.asset_id)
        if len(text) > 150 or re.match(r"根据|引用|参见|参考|参照|关于|附件|摘自|依据|原环评|详见|项目名称", text):
            break
        if match := _HEADING.fullmatch(text):
            kind = match["eia"] or match["acceptance"]
            return dict(title=match["title"], stage="eia" if match["eia"] else "acceptance",
                        document_kind=kind, phase=match["phase"], ids=ids,
                        scope_review_required=bool(match["eia"] or match["phase"] or kind.endswith("意见")))
    return None


def _identity(idx: AssetIndex) -> dict[str, list[str]]:
    """Use declared title fields or document headings, never a cited project in prose."""
    names = defaultdict(list)
    lines = [a for a in idx.assets if a.kind in {"TXT", "TBL"} and a.page <= 16]
    # In a bordered title field the left label may be vertically centred
    # between two text lines. Use its complete cell rather than the suffix.
    field_pages = set()
    for a in idx.assets:
        if a.kind == "ROW" and a.page <= 8:
            field = re.fullmatch(r"(?:建设)?项目名称:?(?P<name>[^:。;|]{5,120}项目)", _title(norm(a.text)))
            if field:
                names[field["name"]].append(a.asset_id)
                field_pages.add(a.page)
    for i, a in enumerate(lines):
        value = norm(a.text)
        m = re.match(r"^(?:建设)?项目名称[:：]?(.*)", value)
        if m and a.page <= 8 and a.page not in field_pages:
            name = re.split(r"建设单位|项目代码|[|。;]", m[1])[0]
            name = _title(name)
            # A complete, labelled production-line title need not end in 项目.
            # Do not append the next paragraph to an already complete field.
            if a.page == 1 and re.fullmatch(r"[^:。;|]{4,100}(?:生产线|示范线|示范工程)",name):
                names[name].append(a.asset_id)
                continue
            ids = [a.asset_id]
            for b in lines[i+1:i+4]:
                if name.endswith("项目") or a.page != b.page or re.match(r"建设单位|编制|项目代码|法定|联系人|地址", norm(b.text)):
                    break
                name = _title(name + norm(b.text))
                ids.append(b.asset_id)
            if 5 <= len(name) <= 120 and name.endswith("项目"):
                names[name].extend(ids)
        # Acceptance title frequently reappears at the top of each page.
        head = re.fullmatch(r"([^。:《》]{5,115}项目)(?:[（(]?(?:先行|阶段性|分期|部分|一期|二期)[）)]?)?"
                            r"(?:竣工)?(?:环境保护|环保)?验收(?:监测|调查)?报告(?:书|表)?", value)
        if head and (not a.bbox or a.bbox[1] < 130):
            names[head[1]].append(a.asset_id)
    heading = cover_identity(idx)
    if heading and (not names or heading["scope_review_required"]):
        names[heading["title"]].extend(heading["ids"])
    if not names:
        cover = [a for a in lines if a.page == 1][:8]
        for i, a in enumerate(cover):
            if re.fullmatch(r"(?:(?:竣工)?(?:环境保护|环保)?验收(?:监测|调查)?报告(?:书|表)?|(?:建设项目)?环境影响(?:报告[书表]|登记表))", norm(a.text)):
                title = "".join(norm(t.text) for t in cover[:i])
                title = re.sub(r"(?<=项目)\((?:先行|阶段性|部分|分期)\)$", "", title)
                if re.fullmatch(r"[^:。;《》]{5,120}项目", title):
                    names[title].extend(t.asset_id for t in cover[:i])
    # Accept a short cover title only when the full declaration is present
    # and its exact prefix is independently printed in the owner field.
    if len(names) == 2:
        short, full = sorted(names, key=len)
        owners = {}
        for a in lines:
            field = re.fullmatch(r"建设单位(?:\(盖章\))?:([^。:;|]{4,60}(?:公司|厂))", norm(a.text))
            if field and a.page <= 2:
                owners[field[1]] = a.asset_id
        if len(owners) == 1 and next(iter(owners)) + short == full:
            names[full].extend([*owners.values(), *names.pop(short)])
    return {k: list(dict.fromkeys(v))[:4] for k, v in names.items()}


def paired_titles(eia, spec):
    """A prefix can only be restored from a declared owner, never by fuzzy suffix matching."""
    titles = [_identity(eia), _identity(spec)]
    if not all(len(t) == 1 for t in titles):
        return titles
    owners = []
    for doc in (eia, spec):
        found = {}
        for a in doc.assets:
            if a.kind not in {"TXT", "ROW"} or a.page > 6:
                continue
            m = re.fullmatch(r"建设单位(?:名称|/编制单位)?(?:\(盖章\))?:?([\u4e00-\u9fffA-Za-z0-9()·]{4,65}(?:公司|厂))", norm(a.text))
            if m:
                found.setdefault(m[1], a.asset_id)
        owners.append(found)
    if any(len(o) > 1 for o in owners) or (owners[0] and owners[1] and owners[0].keys() != owners[1].keys()):
        return [{}, {}]
    if titles[0].keys() != titles[1].keys():
        for i, declared in enumerate(owners):
            if len(declared) != 1:
                continue
            short = next(iter(titles[i]))
            name = next(iter(declared)) + short
            if name in titles[1-i]:
                titles[i] = {name: [*titles[i][short], *declared.values()]}
    return titles


def _column_score(label: str, actual: bool) -> int:
    if DELTA.search(label) or BEFORE.search(label) or re.search(r"备注|规格|型号|能力|功率|规模|参数|工序|名称|序号|编号|位置|产能|新增|日期|时间|负荷|运行|小时|单价|金额|用量|面积|产量|效率|周期", label):
        return 0
    stem = HEADER_UNIT.sub("", label)
    if not (re.search(r"数量|台数|总数|合计|总量|台套数", stem) or
            re.fullmatch(r"(?:实际建设|实建|实际配备|实际建成|实际安装|验收时|建成后|本次验收|环评审批|环评设计|环评批复|审批|设计|实有|实配)(?:情况)?", stem) or
            re.fullmatch(r"(?:技改|迁建|扩建|改建|改扩建|实施|项目实施|建成|调整|改造)后|实际|实建|环评|验收|设计|本项目|环评阶段|验收阶段", stem)):
        return 0
    if actual:
        return 5 if OBSERVED.search(label) and not PLANNED.search(label) else 0
    if OBSERVED.search(label):
        return 0
    if AFTER.search(label):
        return 5
    if PLANNED.search(label):
        return 4
    if "本项目" in label and "新增" not in label:
        return 3
    if re.fullmatch(rf"(?:设备|生产设备)?(?:数量|台数|台套数|合计|总数|总量)(?:\({UNIT}\)|/{UNIT})?", label):
        return 2
    return 0


def _best(headers, actual):
    scored = {col: _column_score(label, actual) for col, label in headers.items()}
    best = max(scored.values(), default=0)
    cols = [c for c, score in scored.items() if score == best and best]
    return cols[0] if len(cols) == 1 else None


def _label(cells, pattern):
    cols = [i for i, s in cells.items() if pattern.fullmatch(s)]
    return cols[0] if len(cols) == 1 else None


def _value(cell):
    if cell:
        value = unicodedata.normalize("NFKC", cell.text).strip()
        return COUNT.fullmatch(re.sub(r"(?<=\d)\s+(?=\D)", "", value))
    return None


def _change_note(cell):
    if cell:
        for clause in re.split(r"[,。;、\n]", unicodedata.normalize("NFKC", cell.text)):
            excerpt = norm(clause)
            if CHANGE_CLAUSE.fullmatch(excerpt):
                return dict(excerpt=excerpt, id=cell.asset_id,
                            reminder="请对照变更备注核实实际配置，主设备数量不能说明配套设备是否变化。")
    return None


def _tables(idx):
    tables = defaultdict(lambda: defaultdict(dict))
    invalid = set()
    for a in idx.assets:
        if a.kind == "CELL" and a.table and a.row and a.col:
            if a.col in tables[a.table][a.row]:
                invalid.add(a.table)
            tables[a.table][a.row][a.col] = a
    return {k: v for k, v in tables.items() if k not in invalid}


def _continued_rows(tables, header, last, name_col, qty_col, unit_col, header_unit):
    """Recover a headless continuation inside a page border, without relabelling its source cells."""
    if not (1 in header and norm(header[1].text) == "序号" and 1 in last and (unit_col or header_unit)):
        return []
    serial = last[1]
    header_only = last is header
    if not serial.bbox or serial.bbox[3] < 580 or not (header_only or norm(serial.text).isdecimal()):
        return []
    previous = 0 if header_only else int(norm(serial.text))
    candidates = []
    for key, group in tables.items():
        if not re.fullmatch(rf"p{serial.page + 1}-\d+", key):
            continue
        rows = [group[k] for k in sorted(group)]
        first = rows[0].get(1)
        if not first or not first.bbox or first.bbox[1] > 130 or first.page != serial.page + 1:
            continue
        if header_only and (len(rows) < 2 or any(row.keys() != header.keys() for row in rows)):
            continue
        for offset, row in enumerate(rows, 1):
            if (not {1, name_col, qty_col} <= row.keys() or
                    norm(row[1].text) != str(previous + offset) or
                    (unit_col and (unit_col not in row or not re.fullmatch(UNIT, norm(row[unit_col].text)))) or
                    not _value(row[qty_col])):
                break
            if any(c not in header or not header[c].bbox or not a.bbox or
                   any(abs(a.bbox[j] - header[c].bbox[j]) > 3 for j in (0, 2)) for c, a in row.items()):
                break
        else:
            candidates.append(rows)
    return candidates[0] if len(candidates) == 1 else []


def _trial_witness(idx, caption, rows, labels):
    """Only a trial-period schedule, never infer an as-built count from a bare quantity column."""
    if not re.fullmatch(r"本项目(?:主要)?(?:生产)?设备统计表", caption):
        return None
    if not any(re.fullmatch(r"(?:改建|技改|扩建)后增减量", name) for name in labels.values()):
        return None
    if not any(a.kind == "TXT" and a.page <= 4 and
               re.search(r"竣工(?:环境保护|环保)验收(?:监测|调查)?报告", norm(a.text)) for a in idx.assets):
        return None
    last = next(iter(rows[-1].values()))
    if not last.bbox:
        return None
    nearby = [a for a in idx.assets if a.kind == "TXT" and a.page == last.page and a.bbox
              and 0 <= a.bbox[1] - last.bbox[3] <= 45]
    if nearby:
        first = min(nearby, key=lambda a: a.bbox[1])
        if re.match(r"^(?:根据统计,)?本项(?:目)?设备实际(?:试用|试运行)期情况与环评(?:基本)?(?:保持)?一致[。,:]", norm(first.text)):
            return first.asset_id
    return None


def _plain_inventory(idx, actual):
    """Borderless PDFs. Never split merged columns or guess a missing unit from the other file."""
    lines = [a for a in idx.assets if a.kind in ("TXT", "TBL")]
    groups = []
    for i, line in enumerate(lines):
        cells = norm(line.text).split("|") if "|" in line.text else norm_parts(line.text)
        if len(cells) < 3 or cells[0] not in ("序号", "编号") or not NAME.fullmatch(cells[1]):
            continue
        if "设备" not in cells[1] or SKIP.search(norm(line.text)):
            continue
        headers = dict(enumerate(cells))
        col = _best(headers, actual)
        if not col:
            continue
        planned = _best(headers, False) if actual else None
        unit = _label(headers, re.compile("单位|计量单位"))
        header_unit = HEADER_UNIT.search(headers[col])
        block = []
        for src in lines[i+1:]:
            if src.page != line.page:
                break
            parts = norm(src.text).split("|") if "|" in src.text else norm_parts(src.text)
            if not parts or not parts[0].isdigit():
                break
            if len(parts) != len(cells) or parts[0] != str(len(block)+1) or not re.search(r"[\u4e00-\u9fff]", parts[1]):
                block = []
                break
            amount = COUNT.fullmatch(parts[col])
            units = {u for u in (parts[unit] if unit else "", amount and amount[2],
                     next(filter(None, header_unit.groups())) if header_unit else "") if u}
            if not amount or len(units) != 1 or not re.fullmatch(UNIT, next(iter(units))):
                block = []
                break
            design = COUNT.fullmatch(parts[planned]) if planned else None
            block.append(dict(name=parts[1], model="", value=int(amount[1]), unit=units.pop(),
                              design=int(design[1]) if design else None, page=src.page,
                              table=line.table or "无框线表", row=len(block)+2, column=headers[col],
                              quantity_id=src.asset_id, ids=[line.asset_id, src.asset_id], scope=None))
        if block:
            groups.append(block)
    return groups[0] if len(groups) == 1 else []


def norm_parts(text):
    return [norm(part) for part in text.split()]


def _merged_models(item, name, following, model_col, actual_col, plan_col, note_col):
    """Only sum distinct variants that tile a single vertically merged name cell."""
    if not (name.bbox and following and actual_col in following[0] and following[0][actual_col].bbox):
        return
    if name.bbox[3] <= following[0][actual_col].bbox[3] + 1:
        return
    # A partial first row is not a valid device total if any check fails.
    item.update(value=None, design=None, quantity_id=None)
    cursor = name.bbox[1]
    models, sources, ids, quantities = [], [], [], []
    for row in following:
        cells = [row.get(k) for k in (model_col, plan_col, actual_col)]
        if not all(c and c.bbox and c.page == name.page and c.table == name.table for c in cells):
            return
        model, plan, installed = cells
        if any(abs(c.bbox[1] - cursor) > 1 or abs(c.bbox[3] - installed.bbox[3]) > 1 for c in cells):
            return
        if not norm(model.text) or norm(model.text) in models or re.search(r"小计|合计|总计|^[-/—]$", norm(model.text)):
            return
        if not all(re.fullmatch(r"\d{1,6}", norm(c.text)) for c in (plan, installed)):
            return
        models.append(norm(model.text))
        quantities.append((int(norm(plan.text)), int(norm(installed.text))))
        sources.extend(c.asset_id for c in cells)
        ids.append(installed.asset_id)
        if note_col in row:
            sources.append(row[note_col].asset_id)
        cursor = installed.bbox[3]
        if abs(cursor - name.bbox[3]) <= 1:
            item.update(model="、".join(models), design=sum(n for n, _ in quantities),
                        value=sum(n for _, n in quantities), quantity_ids=ids,
                        ids=list(dict.fromkeys(item["ids"] + sources)),
                        aggregation="同一名称跨行，按不同规格合计，含表中列出的备用设备")
            return
        if cursor > name.bbox[3]:
            return


def _inventory(idx, actual, summary=False):
    from ecoaudit.equipment_pages import paged_inventory
    if not summary:
        spanning = paged_inventory(idx, actual)
        if spanning:
            return spanning
    tables = _tables(idx)
    captions = {(a.page, a.table): norm(a.table_title or "") for a in idx.assets if a.asset_id.endswith("_CAP")}
    schedules = []
    for table, grouped in tables.items():
        rows = [grouped[n] for n in sorted(grouped)]
        for i, header in enumerate(rows):
            head = {c: norm(a.text) for c, a in header.items()}
            name_col = _label(head, NAME)
            if not name_col:
                continue
            page = header[name_col].page
            caption = captions.get((page, table), "")
            if SKIP.search(caption + "".join(head.values())) or BEFORE.search(caption) and not (AFTER.search(caption) or "前后" in caption):
                continue
            if "设备" not in caption + "".join(head.values()) and "设施" not in head[name_col]:
                continue
            # Secondary headings below a merged 数量 cell identify engineering phases.
            start = i + 1
            headers = {c: [a] for c, a in header.items()}
            # When 实际情况 spans another equipment name and quantity, only
            # the second name belongs to the observed count. Check the span.
            paired_name = None
            parent = _label(head, re.compile("实际情况|实际建设情况|实际安装情况|验收情况"))
            if actual and parent and start < len(rows):
                sub = rows[start]
                child = {c: norm(a.text) for c, a in sub.items()}
                n = _label(child, NAME)
                q = _label(child, re.compile(rf"数量(?:\({UNIT}\)|/{UNIT})?"))
                if (n and q and n == parent and q == n+1 and header[parent].bbox and
                        sub[n].bbox and sub[q].bbox and abs(header[parent].bbox[0]-sub[n].bbox[0]) <= 3
                        and abs(header[parent].bbox[2]-sub[q].bbox[2]) <= 3):
                    paired_name, name_col = name_col, n
                    headers[n] = [sub[n]]
                    headers[q] = [header[parent], sub[q]]
                    start += 1
            for more in rows[start:start+2]:
                if name_col in more or any(_value(c) for c in more.values()):
                    break
                words = "".join(norm(a.text) for a in more.values())
                if not re.search(r"数量|环评|设计|实际|验收|建前|建后|技改|现有|增减|变化|新增|全厂|迁建|本项目|原有", words):
                    break
                for c, a in more.items():
                    headers.setdefault(c, []).append(a)
                start += 1
            labels = {c: "".join(norm(a.text) for a in cells) for c, cells in headers.items()}
            if summary and not ("设备汇总" in caption and "增减量" in caption):
                continue
            col = _best(labels, actual)
            trial = None
            if actual and not col and not any(PLANNED.search(v) or OBSERVED.search(v) for v in labels.values()):
                trial = _trial_witness(idx, caption, rows, labels)
                if trial:
                    col = _label(labels, re.compile(rf"数量\({UNIT}\)"))
            if not col:
                continue
            unit_col = _label(labels, re.compile("单位|计量单位"))
            design_col = _best(labels, False) if actual and not trial else None
            delta_col = _label(labels, re.compile(r"(?:本次|本项目)?(?:技改|扩建|改建|新增)?(?:增减|新增)(?:量|数量)?"))
            old_col = _label(labels, re.compile(r"(?:现有工程|现有|原有|技改前|改建前|扩建前)(?:数量)?"))
            spec_col = _label(labels, re.compile("规格|型号|型号规格|规格型号|设备型号|规格/型号|(?:设备)?型号/规格|设备型号或设施参数"))
            note_col = _label(labels, re.compile("备注|变更说明|变化说明|变动说明"))
            score = _column_score(labels[col], actual)
            units = HEADER_UNIT.search(labels[col])
            hu = next((v for v in units.groups() if v), "") if units else ""
            items = []
            name_head = headers[name_col][-1]
            continuation = _continued_rows(tables, header, rows[-1], name_col, col, unit_col, hu)
            body = rows[start:] + continuation
            for pos, row in enumerate(body):
                if (1 in row and norm(row[1].text) in {"序号", "编号"} and any(
                        re.search(r"原料名称|原辅料|材料名称|用量|耗量|消耗量|监测项目|污染物名称", norm(c.text))
                        for c in row.values())):
                    break
                name = row.get(name_col)
                # A wide name heading can span a room and several devices.
                # Use the rightmost child only when its box is inside that heading.
                if name_head.bbox:
                    inside = [cell for c, cell in row.items() if c > name_col and c not in head and cell.bbox
                              and cell.bbox[0] >= name_head.bbox[0] - 1 and cell.bbox[2] <= name_head.bbox[2] + 1]
                    if len(inside) == 1:
                        name = inside[0]
                if not name:
                    continue
                text = norm(name.text)
                if NAME.fullmatch(text) or text in {"合计", "总计", "小计"} or text.startswith(("注:", "备注:")):
                    break
                if len(text) < 2 or len(text) > 95 or text.isdigit() or "设备名称" in text:
                    continue
                amount = _value(row.get(col))
                unit_cell = row.get(unit_col)
                unit = norm(unit_cell.text) if unit_cell else ""
                units = {v for v in (unit, hu, amount and amount[2]) if v}
                identifier = [name_head.asset_id, name.asset_id]
                used = [*headers[col], row.get(col), unit_cell, row.get(spec_col)]
                design = _value(row.get(design_col))
                if paired_name and (paired_name not in row or norm(row[paired_name].text) != text):
                    design = None
                if design:
                    used.extend([*headers[design_col], row[design_col]])
                scope = None
                if not actual and delta_col and old_col and amount:
                    old = _value(row.get(old_col))
                    change = row.get(delta_col)
                    delta = re.fullmatch(r"[+-]?\d{1,6}", norm(change.text)) if change else None
                    if old and delta and int(old[1]) + int(delta[0]) == int(amount[1]):
                        scope = dict(existing=int(old[1]), increment=int(delta[0]), total=int(amount[1]),
                                     column=labels[delta_col], increment_id=change.asset_id,
                                     total_id=row[col].asset_id)
                        used.extend([*headers[delta_col], *headers[old_col], row[old_col], change])
                model = row[spec_col].text if spec_col in row else ""
                items.append(dict(name=name.text.strip(), model="" if norm(model) in ("/", "-", "—", "--") else model,
                                  value=int(amount[1]) if amount else None,
                                  unit=next(iter(units)) if len(units) == 1 else "冲突" if units else "",
                                  design=int(design[1]) if design else None,
                                  page=name.page, table=table, row=name.row, column=labels[col], scope=scope,
                                  quantity_id=row[col].asset_id if amount else None,
                                  ids=identifier + [a.asset_id for a in used if a]))
                if name.table != table:
                    items[-1]["source_table"] = name.table
                if trial:
                    items[-1]["trial_evidence"] = trial
                    items[-1]["ids"].append(trial)
                if change_note := _change_note(row.get(note_col)):
                    items[-1]["change_note"] = change_note
                if actual and not unit_col and hu and spec_col and design_col and not paired_name:
                    _merged_models(items[-1], name, body[pos:pos+32], spec_col, col, design_col, note_col)
            if items:
                schedules.append((score, items))
    if not schedules:
        return [] if summary else _plain_inventory(idx, actual)
    top = max(s for s, _ in schedules)
    return [row for s, block in schedules if s == top for row in block]


def _phase_evidence(a, b, spec):
    """Prove an increment's scope and unit in nearby acceptance prose.

    The acceptance design column is only a cross-check. It cannot by
    itself identify the applicable EIA column or justify a unit conversion.
    """
    scope = a.get("scope")
    if not scope or scope["increment"] <= 0 or not a["unit"] or b["design"] != scope["increment"]:
        return []
    if b["value"] != scope["increment"] or b["unit"] not in ("台", a["unit"]):
        return []
    hits = []
    for pn in (b["page"] - 1, b["page"]):
        lines = [x for x in spec.page_assets(pn) if x.kind == "TXT"]
        for i, line in enumerate(lines):
            if not re.search(r"新建|新增|增加", norm(line.text)):
                continue
            block = lines[i:i+3]
            text = "".join(norm(t.text) for t in block)
            if re.search(r"计划|原环评|拟建|拟增|不再|未建|取消|未实施|未新增|未增加|不增加|不新增|未新建|预计|建议|假设|若新增|拟新建|不新建", text):
                continue
            # A short technical qualifier such as a power rating can
            # intervene between the count and the equipment designation.
            match = re.search(r"(?:新建|新增|增加)[^。;]{0,80}?(?<![\d.])" + str(scope["increment"]) +
                              re.escape(a["unit"]) + r"(?:\d+(?:\.\d+)?[a-z]+电?)?" +
                              re.escape(norm(a["name"])) + r"(?=$|[，,。、;及等])", text)
            if match and match.start() < len(norm(line.text)):
                ids, length = [], 0
                for item in block:
                    length += len(norm(item.text))
                    ids.append(item.asset_id)
                    if length >= match.end():
                        break
                hits.append(ids)
    return hits[0] if len(hits) == 1 else []


def _check(a, b):
    if not a or not b:
        return "insufficient", "另一侧未唯一匹配，缺行不能视为零"
    if a["value"] is None or b["value"] is None:
        return "insufficient", "原表数量空缺或格式不明确"
    if norm(a.get("process") or "") != norm(b.get("process") or ""):
        return "insufficient", "工序不一致，需核实归属"
    if a["model"] and b["model"] and norm(a["model"]) != norm(b["model"]):
        if (a["value"] == b["design"] and a["value"] != b["value"] and
                a["unit"] == b["unit"] and re.fullmatch(UNIT, a["unit"] or "")):
            delta = b["value"] - b["design"]
            note = (b.get("change_note") or {}).get("excerpt")
            if note == ("多" if delta > 0 else "少") + str(abs(delta)) + b["unit"]:
                return "insufficient", f"型号不同，需补证。验收表内设计与实际数量相差 {delta:+d} {b['unit']}，与该表备注吻合。"
        return "insufficient", "设备规格或型号不同"
    if any(r["unit"] and not re.fullmatch(UNIT, r["unit"]) for r in (a, b)):
        return "insufficient", "单位冲突或无法识别"
    if a.get("scope") and a["scope"]["existing"] and a["scope"]["increment"] == b["design"] and not b.get("scope_ids"):
        return "insufficient", "验收设计列疑似为增量，缺同范围建设依据"
    if ({a["unit"], b["unit"]} == {"台/套", "台套"} and a["value"] == b["design"]):
        return ("different" if a["value"] != b["value"] else "consistent",
                "台/套与台套合列，环评与验收设计列数量一致，保留各自原单位。" + b.get("aggregation", ""))
    if a["unit"] == "台/套" and b["unit"] in ("台", "套") and a["value"] == b["design"]:
        return ("different" if a["value"] != b["value"] else "consistent",
                "环评以台/套合列，验收设计列与环评数量相同。按验收列单位对照数量，请另核实成套范围")
    if a["unit"] != b["unit"] and not b.get("scope_ids") and not (not a["unit"] and a["value"] == 0 and b["unit"]):
        return "insufficient", "计量单位不一致或缺失"
    if not a["unit"] and not b["unit"]:
        return "insufficient", "缺少明确的计量单位"
    if a["value"] != b["value"]:
        return "different", "实建与环评数量不同，需核对工程阶段"
    if b.get("scope_ids"):
        return "consistent", "验收正文佐证本次新增数量与单位，仅在该范围相符，保留全厂总量及两侧原单位"
    if not a["unit"]:
        return "consistent", "环评明确填零，单位沿用同名验收行。请核对原表。"
    return "consistent", "两侧数量相符"


def compare_equipment(eia: AssetIndex, spec: AssetIndex) -> dict:
    """Return traceable count comparisons for one EIA and a separate acceptance inventory."""
    result = dict(status="insufficient", note=NOTICE, rows=[], counts={},
                  documents=[dict(code=d.project_code, sha256=d.source_sha256) for d in (eia, spec)])
    if not eia.source_sha256 or not spec.source_sha256 or eia.source_sha256 == spec.source_sha256 or eia.project_code == spec.project_code:
        return dict(result, reason="需要两份独立建档且指纹不同的原件")
    left, right = paired_titles(eia, spec)
    if len(left) != 1 or left.keys() != right.keys():
        return dict(result, reason="项目名缺失、存在多义或两个项目名不一致")
    title = next(iter(left))
    result.update(project=title, project_evidence=[left[title], right[title]])
    right_items = _inventory(spec, True)
    summary = any(item.get("trial_evidence") for item in right_items)
    if summary:
        result.update(basis="trial_inventory", note="两表对照的是汇总清单记载数量。验收表后有试用期说明，"
                      "未设独立实建列。请核实本次验收范围，不能推断现场实测或所有设备已验收。")
    left_items = _inventory(eia, False, summary)
    prose = False
    if not summary and not (left_items and right_items):
        from ecoaudit.equipment_prose import prose_inventory
        plans, records = prose_inventory(eia, False), prose_inventory(spec, True)
        if {norm(item["name"]) for item in plans} & {norm(item["name"]) for item in records}:
            left_items, right_items, prose = plans, records, True
            result.update(basis="record_inventory", note="仅核对工程内容和处理措施的记载数量。实际栏明确引述审批内容时，"
                          "保留审批数字与一致性说明的双重证据，不能替代现场清点。")
    sides = []
    for inventory in (left_items, right_items):
        items = defaultdict(list)
        for row in inventory:
            items[norm(row["name"])].append(row)
        sides.append(items)
    stage = next((a for a in spec.assets if a.page <= 2 and a.kind == "TXT" and
                  re.search(r"项目\((?:先行|阶段性|部分|分期)(?:验收)?\)", norm(a.text))), None)
    heading = cover_identity(spec)
    if stage or (heading and heading["phase"]):
        result["stage_evidence"] = [stage.asset_id] if stage else heading["ids"]
        result["note"] = "验收仅覆盖部分建设阶段，应逐项核对本次范围，不能推断最终建成数量。" + result["note"]
    if not all(sides):
        return dict(result, reason="未同时识别环评数量列和验收实际数量列，需复核表头或扫描件")
    rows = result["rows"]
    for key in dict.fromkeys([*sides[0], *sides[1]]):
        ll, rr = (s.get(key, []) for s in sides)
        if len(ll) > 1 or len(rr) > 1:
            rows.append(dict(name=(ll or rr)[0]["name"], status="insufficient", reason="同名设备有多行，需核实型号与生产线",
                             eia=None, spec=None, candidates=[ll, rr]))
            continue
        a, b = (s[0] if s else None for s in (ll, rr))
        if a and b:
            ids = _phase_evidence(a, b, spec)
            if ids:
                b.update(scope_ids=ids, ids=b["ids"] + ids)
                a.update(value=a["scope"]["increment"], column=a["scope"]["column"],
                         quantity_id=a["scope"]["increment_id"])
        status, reason = _check(a, b)
        if (summary or prose) and status != "insufficient":
            reason = ("两份清单数量相符" if status == "consistent" else "两份清单数量不同") + "，仅核对记载值"
        diff = b["value"] - a["value"] if status != "insufficient" else None
        rows.append(dict(name=(a or b)["name"], status=status, reason=reason, eia=a, spec=b, delta=diff,
                         design_conflict=bool(a and b and b["design"] is not None and a["value"] is not None and b["design"] != a["value"])))
    counts = dict(Counter(r["status"] for r in rows))
    result["counts"] = counts
    review = counts.get("different") or any(r.get("design_conflict") for r in rows)
    result["status"] = "review" if review else "partial" if counts.get("insufficient") else "consistent"
    return result
