"""Compare explicit statements, never installed equipment inventories.

Caller authorizes a single project and a single EIA/acceptance pair. A count in
each returned row is the size of a change or a phase, not a before/after stock.
"""
from collections import defaultdict
from itertools import groupby
import re

from ecoaudit.reconcile import _text

_BASE = r"(?:较|相比于)(?:原有|原)?环评(?:批复)?"
_EVENT = re.compile(_BASE + r"(?P<verb>新增|增加|减少|取消)(?P<items>\d{1,4}[台套][^。;]{1,200})"
                    r"|原(?:有)?环评中(?:所)?(?:评价|列出|拟建)的(?P<removed>\d{1,4}[台套][^。;]{1,200}?)"
                    r",上述设备本次(?:均)?不再建设")
_ITEM = re.compile(r"(?P<count>[1-9]\d{0,3})(?P<unit>台|套)(?P<name>[\u4e00-\u9fffA-Za-z0-9\-]{2,26})"
                   r"(?:\((?P<detail>[^()]{1,32})\))?")
_PHASE = re.compile(r"(?P<phase>第[一二三四五六七八九十\d]+阶段)(?:整体)?(?:竣工环境保护)?"
                    r"(?:验收内容(?:主要)?为(?:第[一二三四五六七八九十\d]+阶段未验收的)?|,验收范围为)"
                    r"(?P<rooms>[^。;]{1,100})")
_ROOM = re.compile(r"(?:^|[和,、])(?:(?P<before>[1-9]\d{0,2})间)?"
                   r"(?P<name>[\u4e00-\u9fff]{2,15}?(?:测试间|试验间|测试室|试验室))"
                   r"(?:(?P<after>[1-9]\d{0,2})间)?(?=[和,、]|产生|$)")


def _statements(idx):
    for (_, kind), group in groupby(idx.assets, key=lambda a: (a.page, a.kind)):
        if kind not in ("TXT", "OCR"):
            continue
        text, spans = "", []
        lines = list(group)
        for i, a in enumerate(lines):
            part = _text(a.text)
            # A detached subscript can appear between two lines splitting
            # “型号”. Only bridge the label if the digit overlaps the prior
            # line vertically. Retain the original digit in the source IDs.
            if (0 < i < len(lines)-1 and part.isdigit() and text.endswith("(型")
                    and _text(lines[i+1].text).startswith("号:") and a.bbox and lines[i-1].bbox
                    and lines[i-1].bbox[1] <= a.bbox[1] < lines[i-1].bbox[3]):
                part = ""
            if text[-1:].isdigit() and part[:1].isdigit():
                text += " "
            spans.append((len(text), len(text) + len(part), a.asset_id))
            text += part

        def ids(m):
            return [aid for low, high, aid in spans if low < m.end() and high > m.start()]

        for m in _EVENT.finditer(text):
            action = "新增项" if m["verb"] in ("增加", "新增") else "减少项"
            for part in re.split(r"[、,]", m["items"] or m["removed"]):
                item = _ITEM.fullmatch(part)
                if not item or re.search(r"不再|未建|备用|待建|取消|计划|预计|可能", part):
                    continue
                name = item["name"]
                detail = item["detail"] or ""
                if "型号" in detail:
                    if not re.fullmatch(r"型号:[A-Za-z0-9./_-]+", detail):
                        continue
                    name += "（" + detail + "）"
                yield (action, name, item["unit"]), int(item["count"]), ids(m)
        for m in _PHASE.finditer(text):
            for room in _ROOM.finditer(m["rooms"]):
                if bool(room["before"]) == bool(room["after"]):
                    continue
                yield (m["phase"], room["name"], "间"), int(room["before"] or room["after"]), ids(m)


def _group(idx):
    entries = defaultdict(list)
    for key, value, ids in _statements(idx):
        entries[key].append((value, ids))
    return entries


def _compatible(left, right):
    if left == right:
        return True
    # A phase can give a more specific description of a room. Never equate two
    # conflicting qualifiers or treat a room number (“3号”) as its quantity.
    return (left[0] == right[0] and left[2] == right[2] == "间"
            and (left[1].endswith(right[1]) or right[1].endswith(left[1])))


def changes(eia, acceptance):
    """Require a unique record on each side, same action, unit and model."""
    if eia.project_code == acceptance.project_code or (
            eia.source_sha256 and eia.source_sha256 == acceptance.source_sha256):
        return []
    left, right = _group(eia), _group(acceptance)
    rows = []
    for k, items in left.items():
        keys = [j for j in right if _compatible(k, j)]
        if len(items) != 1 or len(keys) != 1 or len(right[keys[0]]) != 1:
            continue
        j = keys[0]
        if sum(_compatible(other, j) for other in left) != 1:
            continue
        (before, left_ids), (after, right_ids) = items[0], right[j][0]
        note = "两份文件所述增减项的数量，不代表建成总量。"
        if k[2] == "间":
            note = "同一分期范围的房间数量，不代表全厂规模。"
            if k[1] != j[1]:
                note += f"两侧分别称为{k[1]}和{j[1]}，用途及对应关系需复核。"
        rows.append(dict(name=f"{k[0]} · {k[1]}", before=before, after=after, unit=k[2],
                         left_ids=left_ids, right_ids=right_ids, note=note))
    return rows
