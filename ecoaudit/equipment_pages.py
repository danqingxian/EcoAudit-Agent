"""Follow numbered inventories across independently extracted table fragments."""
from collections import defaultdict
import re

from ecoaudit.parser.assets import AssetIndex


def _aligned(cell, head):
    return all(abs(cell.bbox[i] - head.bbox[i]) <= 3 for i in (0, 2))


def _serial(lines, name, number):
    # In borderless outer columns a whole page of serials may be a single
    # CELL. The individual text lines still locate each serial vertically.
    hits = [line for line in lines if 0 < name.bbox[0] - line.bbox[0] < 55
            and name.bbox[1] <= (line.bbox[1] + line.bbox[3]) / 2 <= name.bbox[3]
            and re.match(r"^\d+\s", line.text)]
    if len(hits) == 1 and hits[0].text.split()[0] == str(number):
        return hits[0]
    return None


def _anchor(header, caption, actual):
    from ecoaudit.equipment import HEADER_UNIT, NAME, PLANNED, SKIP, UNIT, _best, norm

    if len(header) != 5 or not caption or SKIP.search(norm(caption.text)):
        return None
    if not re.search(r"(?:主要|生产)设备(?:清单|表|一览表)", norm(caption.text)):
        return None
    labels = [norm(c.text) for c in header]
    name = int(actual)
    if not NAME.fullmatch(labels[name]) or not re.fullmatch(r"型号|规格型号|型号规格|规格/型号", labels[name+1]):
        return None
    if _best(dict(enumerate(labels)), actual) != 3 + name:
        return None
    if actual:
        if labels[0] != "序号" or not PLANNED.search(labels[3]) or _best(dict(enumerate(labels)), False) != 3:
            return None
        units = [HEADER_UNIT.search(s) for s in labels[3:]]
        if all(units) and units[0].groups() == units[1].groups():
            return next(u for u in units[1].groups() if u)
    elif (re.fullmatch(r"原项目|原有|现有|(?:扩建|技改|改建)前", labels[2])
          and re.fullmatch(r"(?:扩建|技改|改建|改扩建|迁建)后(?:全厂)?(?:数量)?", labels[3])
          and re.fullmatch(r"变化量|增减量|变动量", labels[4])):
        match = re.search(rf"单位:({UNIT})$", norm(caption.text))
        return match[1] if match else None
    return None


def paged_inventory(idx: AssetIndex, actual: bool) -> list[dict]:
    """Return one coherent cross-page schedule, or defer to the normal reader."""
    from ecoaudit.equipment import _value, norm

    lines, grouped = defaultdict(list), defaultdict(list)
    captions, summaries = [], []
    for a in idx.assets:
        if not a.bbox or len(a.bbox) != 4:
            continue
        if a.kind == "CELL" and a.table and a.row and a.col:
            grouped[a.page, a.table, a.row].append(a)
        elif a.kind in ("TXT", "TBL"):
            lines[a.page].append(a)
            if a.asset_id.endswith("_CAP"):
                captions.append(a)
            elif re.fullmatch(r"(?:扩建|改建|技改|改扩建|迁建)后全厂(?:主要)?(?:生产)?设备(?:清单)?汇总(?:表)?", norm(a.text)):
                summaries.append(a)

    pages, anchors = defaultdict(list), []
    for (page, table, _), cells in grouped.items():
        cells.sort(key=lambda c: c.bbox[0])
        pages[page].append(cells)
        if len(cells) == 5 and "设备" in cells[int(actual)].text:
            for cap in captions:
                if cap.page == page and cap.table == table and 0 <= cells[0].bbox[1] - cap.bbox[3] < 40:
                    unit = _anchor(cells, cap, actual)
                    if unit:
                        anchors.append((cells, cap, unit))
    if len(anchors) != 1:
        return []
    head, cap, unit = anchors[0]
    start = head[0]
    if not actual:
        if len(summaries) != 1:
            return []
        start = summaries[0]
        if (start.page, start.bbox[1]) <= (head[0].page, head[0].bbox[3]):
            return []
        # A distant header is valid only through uninterrupted pages of
        # the same grid. A different intervening caption breaks the link.
        if any((cap.page, cap.bbox[1]) < (c.page, c.bbox[1]) < (start.page, start.bbox[1]) for c in captions):
            return []
        for page in range(cap.page + 1, start.page):
            if not any(all(any(_aligned(c, h) for c in cells) for h in head) for cells in pages[page]):
                return []
        if not norm(head[3].text).startswith(norm(start.text).split("后")[0] + "后"):
            return []

    result = []
    for page in range(start.page, idx.n_pages + 1):
        top = start.bbox[3] if page == start.page else 0
        end = min((c.bbox[1] for c in captions if c.page == page and c.bbox[1] >= top), default=float("inf"))
        block = [row for row in pages[page] if top - 1 <= row[0].bbox[1] < end
                 and any(_aligned(c, h) for c in row for h in head)]
        if not block:
            break
        block.sort(key=lambda row: row[0].bbox[1])
        prev = top
        offset = len(result)
        for row in block:
            aligned = [c for c in row if any(_aligned(c, h) for h in head)]
            if len(aligned) == 1 and offset and prev == 0 and _aligned(aligned[0], head[1 + int(actual)]):
                # A model list can wrap onto the next page. Only append
                # the isolated fragment when the previous list is open.
                if not result[-1]["model"].endswith(("、", ",", "，")) or aligned[0].bbox[1] > 130:
                    return []
                result[-1]["model"] += aligned[0].text
                result[-1]["ids"].append(aligned[0].asset_id)
                prev = aligned[0].bbox[3]
                continue
            if len(aligned) != len(head) or not all(_aligned(c, h) for c, h in zip(aligned, head)):
                return []
            name, model = aligned[int(actual):int(actual)+2]
            if not -2 <= name.bbox[1] - prev <= (130 if not prev else 24):
                return []
            if any(abs(c.bbox[j] - name.bbox[j]) > 2 for c in aligned for j in (1, 3)):
                return []
            prev = name.bbox[3]
            serial = len(result) + 1
            witness = aligned[0] if actual else _serial(lines[page], name, serial)
            if not witness or actual and norm(witness.text) != str(serial):
                return []
            old, count = aligned[2 + int(actual):4 + int(actual)]
            before, amount = _value(old), _value(count)
            if not before or not amount or any(m[2] and m[2] != unit for m in (before, amount)):
                return []
            ids = [cap, start, *head, witness, *aligned]
            scope = None
            if not actual:
                delta = norm(aligned[-1].text)
                if not re.fullmatch(r"[+-]?\d{1,6}", delta) or int(before[1]) + int(delta) != int(amount[1]):
                    return []
                scope = dict(existing=int(before[1]), increment=int(delta), total=int(amount[1]),
                             column=norm(head[-1].text), increment_id=aligned[-1].asset_id, total_id=count.asset_id)
            # Drop a customer-use explanation only, never a model or a line identifier.
            title = re.sub(r"[（(]根据客户要求[，,][^()（）\d]+[)）]$", "", name.text.strip())
            if not re.search(r"[\u4e00-\u9fff]", title) or len(title) > 95:
                return []
            item = dict(name=title, model="" if norm(model.text) in ("/", "-", "—", "--") else model.text,
                        value=int(amount[1]), unit=unit, design=int(before[1]) if actual else None,
                        page=page, table=cap.table, row=name.row, column=norm(head[3 + int(actual)].text),
                        scope=scope, quantity_id=count.asset_id, ids=list(dict.fromkeys(a.asset_id for a in ids)))
            if name.table != cap.table:
                item["source_table"] = name.table
            result.append(item)
        if offset == len(result):
            return []
        if prev < 550 or end != float("inf"):
            break
    return result if result and result[-1]["page"] > start.page else []
