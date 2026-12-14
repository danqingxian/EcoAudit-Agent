"""Read unfamiliar sampling axes from column headings, never from values or case IDs.

A block has no arithmetic relation until the reader assigns the roles. Check
each mapping on the original grid, including every cell between the boundaries.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
import re

from ecoaudit.core.domain_registry import digest
from .evidence_grid import clean, grids, numeric, scale, unsupported_unit
from .semantic_cells import _PRIVATE


# Only send de-identified axis labels; omit addresses, contact details and raw identifiers.
def mask(text):
    s = clean(text)
    if len(s) > 72 or _PRIVATE.search(re.sub(r"\d+", "", s)):
        return ""
    return re.sub(r"[A-Za-z0-9_./\-]{5,}", "□", s)


def _serial_axis(labels):
    """Keep ordinal relationships without transmitting an identifier or its prefix."""
    from os.path import commonprefix

    raw = [clean(a.text) for a in labels]
    if len(raw) < 2 or any(not mask(t) for t in raw):
        return False
    prefix = commonprefix(raw)
    if len(prefix) < 5 or not any(c.isdigit() for c in prefix):
        return False
    tails = [s[len(prefix) :] for s in raw]
    if all(s.isascii() and s.isdigit() and len(s) <= 4 for s in tails):
        codes = [int(s) for s in tails]
    elif all(s.isascii() and s.isalpha() and len(s) == 1 for s in tails):
        codes = [ord(s.upper()) for s in tails]
    else:
        return False
    return codes == list(range(codes[0], codes[0] + len(raw)))


def _sample_scope(grid, labels, vertical):
    # A run of IDs is not evidence of repeated measurement by itself. Require an
    # independent sample/replicate heading and reject competing dimensions.
    axis = int(vertical)
    first = labels[0]
    physical = [
        a
        for a in grid.cells
        if a.bbox[axis + 2] <= first.bbox[axis] + 1
        and a.bbox[1 - axis] <= first.bbox[1 - axis] + 1
        and a.bbox[3 - axis] >= first.bbox[3 - axis] - 1
        and len(clean(a.text)) <= 24
        and re.search(r"样品|样本|试样|采样|平行样|分样|取样", clean(a.text))
        and not _PRIVATE.search(clean(a.text))
    ]
    return sorted(physical, key=lambda a: a.bbox[axis + 2])[-1:]


def _replicates(block):
    from .relation_reader import _operator

    if not block.stacked and _operator(block.labels[-1].text) != "mean":
        return False
    if block.serial:
        return True
    # A sample code plus an ordered replicate marker can carry the same
    # abstract relation. No column number or sample count is transferred.
    heads = [mask(a.text) for a in block.labels[:-1]]
    if not all("□" in s and re.search("次|采样|样品|试样", s) for s in heads):
        return False
    from unicodedata import numeric as digit

    ordinals = [[digit(c) for c in s if digit(c, None) is not None] for s in heads]
    return ordinals == [[n] for n in range(1, len(heads) + 1)]


@dataclass
class Region:
    grid: object
    vertical: bool
    labels: list
    rows: list
    common: list
    serial: bool = False
    stacked: bool = False

    def schema(self):
        headings = [mask(a.text) for a in self.labels]
        if self.serial:
            headings = [f"独立样品代号{n}" for n in range(1, len(headings))] + [headings[-1]]
        return dict(axis="column" if self.vertical else "row", headings=headings)


def _regions(grid, vertical):
    from .relation_reader import _operator, _BLOCK, _sequence, _PERIOD, _DIRECTIONS, _points

    axis = int(vertical)
    frames = grid.axes(vertical)

    def aligned(v, h):
        return all(abs(v.bbox[j] - h.bbox[j]) < 1.5 for j in (axis, axis + 2))

    for i, line in sorted(frames.items()):
        if len(line) > 128:
            continue
        for j, last in sorted(line.items()):
            if not _operator(last.text):
                continue
            data = []
            for k in sorted(frames):
                if k <= i:
                    continue
                row = frames[k]
                if j in row and _operator(row[j].text):
                    break
                if j not in row or numeric(row[j].text) is None:
                    continue
                cols = []
                for col in sorted((x for x in line if x <= j), reverse=True):
                    if col != j and _operator(line[col].text):
                        break
                    if col not in row or numeric(row[col].text) is None or not aligned(row[col], line[col]):
                        break
                    if cols and abs(row[col].bbox[axis + 2] - row[cols[-1]].bbox[axis]) > 1.5:
                        break
                    cols.append(col)
                if 3 <= len(cols) <= 13:
                    data.append((tuple(reversed(cols)), row))
            if not data:
                continue
            signature = max((cols for cols, _ in data), key=len)
            labels = [line[c] for c in signature]
            if all(_sequence(a) for a in labels[:-1]):
                continue
            raw = [clean(a.text) for a in labels]
            if any(_BLOCK.search(t) or _PERIOD.fullmatch(t) or not mask(t) for t in raw):
                continue
            if any(_operator(t) or scale(t) for t in raw[:-1]):
                continue
            serial = _serial_axis(labels[:-1]) and all(mask(t) == "□" for t in raw[:-1])
            roles = _sample_scope(grid, labels, vertical) if serial else []
            visible = [mask(t) for t in raw[:-1]]
            if len({d for d in _DIRECTIONS if any(d in t for t in visible)}) > 1:
                continue
            if not serial and any(_points([a]) and "□" not in mask(a.text) for a in labels[:-1]):
                continue
            if serial and not roles:
                continue
            if any(t == "□" for t in map(mask, raw[:-1])) and not serial:
                continue
            if len(set(raw)) != len(raw) or (not serial and len({mask(t) for t in raw}) != len(raw)):
                continue
            # Different dates, source headings or grouped flags cannot be mixed.
            common = []
            ambiguous = False
            start, end = labels[0].bbox[axis], labels[-1].bbox[axis + 2]
            for a in grid.cells:
                if (a.col if vertical else a.row) >= i:
                    continue
                if a.bbox[axis + 2] <= start + 1 or a.bbox[axis] >= end - 1:
                    continue
                if a.bbox[axis] > start + 1 or a.bbox[axis + 2] < end - 1:
                    ambiguous = True
                    break
                common.append(a)
            if ambiguous or _BLOCK.search("".join(clean(a.text) for a in common)):
                continue
            rows = [[r[c] for c in signature] for cols, r in data if cols == signature]
            if serial:
                # A missing first reading must not turn the suffix of a longer
                # series into a new complete run.
                earlier = [c for c in line if c < signature[0]]
                if earlier:
                    prev = line[max(earlier)]
                    if not _operator(prev.text) and mask(prev.text) == "□":
                        continue
            if serial and not common:
                continue
            yield Region(grid, vertical, labels, rows, common + roles, serial)


def _same_width(a, b):
    return all(abs(a.bbox[j] - b.bbox[j]) <= 1 for j in (0, 2))


def _time_header(grid, previous, dest, site):
    """A continuation must repeat the full site label and match the measurement band."""
    from .relation_reader import _PERIOD, _points

    def dates(g):
        return [a for a in g.cells if _PERIOD.fullmatch(clean(a.text))]

    owner = grid
    if not dates(grid):
        if (
            previous is None
            or previous.page + 1 != grid.page
            or re.match(r"表\s*\d", dest.table_title or "")
        ):
            return []
        owner = previous
    sites = [a for a in owner.cells if _points([a])]
    if len(sites) != 1 or clean(sites[0].text) != clean(site.text) or not _same_width(sites[0], site):
        return []
    bands = dates(owner)
    if not bands or len({a.row for a in bands}) != 1:
        return []
    if owner is grid and bands[0].row >= dest.row:
        return []
    if not any(
        a.row == bands[0].row and re.search("采样|取样|监测|检测", clean(a.text)) for a in owner.cells
    ):
        return []
    if len(bands) != len({clean(a.text) for a in bands}):
        return []
    matches = [a for a in bands if _same_width(a, dest)]
    if len(matches) != 1 or not any(a.bbox[1] - 1 <= matches[0].bbox[1] < a.bbox[3] for a in sites):
        return []
    return matches + sites, min(a.bbox[0] for a in bands)


def _stacked(grid, previous):
    """An adjacent spanning summary under a sample vector with its own unit column."""
    from .relation_reader import _MEAN, _BLOCK, _points, _unit

    frames = grid.axes(False)
    order = sorted(frames)
    for n in range(2, len(order)):
        raw, sums = (list(frames[i].values()) for i in order[n - 1 : n + 1])
        labels = [a for a in sums if _MEAN.search(clean(a.text))]
        if len(labels) != 1:
            continue
        label = labels[0]
        t = clean(label.text)
        if _BLOCK.search(t) or re.search("几何|滑动|年均|中位|评价|累计", t):
            continue
        source = [a for a in raw if clean(a.text) == _MEAN.sub("", t) and _same_width(a, label)]
        if len(source) != 1:
            continue
        for dest in sums:
            if dest.bbox[0] < label.bbox[2] - 1 or numeric(dest.text) is None:
                continue
            v = [a for a in raw if a.bbox[0] >= dest.bbox[0] - 1 and a.bbox[2] <= dest.bbox[2] + 1]
            if not 2 <= len(v) <= 12 or any(numeric(a.text) is None for a in v):
                continue
            edges = [dest.bbox[0]] + [a.bbox[2] for a in v]
            starts = [a.bbox[0] for a in v] + [dest.bbox[2]]
            if any(abs(x - y) > 1 for x, y in zip(edges, starts)) or any(
                abs(a.bbox[3] - dest.bbox[1]) > 1 for a in v
            ):
                continue
            ctx, total = grid.context(v, False), grid.context([dest], False)
            sites = [a for a in ctx if _points([a])]
            if len(sites) != 1 or sites[0] not in total or source[0] not in ctx or label not in total:
                continue
            header = _time_header(grid, previous, dest, sites[0])
            if not header:
                continue
            time, boundary = header
            # A sibling date's censored measurement is not a heading for this date.
            ctx = [a for a in ctx if a.bbox[2] <= boundary + 1]
            total = [a for a in total if a.bbox[2] <= boundary + 1]
            if source[0] not in ctx or label not in total:
                continue
            if not _unit(ctx) or _unit(ctx) != _unit(total) or any(unsupported_unit(a.text) for a in total):
                continue
            if {clean(a.text) for a in ctx if a != source[0]} != {
                clean(a.text) for a in total if a != label
            }:
                continue
            for i in reversed(order[: n - 1]):
                row = list(frames[i].values())
                cue = [
                    a
                    for a in row
                    if re.fullmatch("样品|试样|样本|取样|采样", clean(a.text)[:2])
                    and re.search("编码|编号|代号|代码", clean(a.text))
                ]
                if not cue:
                    continue
                ids = [a for a in row if a.bbox[0] >= dest.bbox[0] - 1 and a.bbox[2] <= dest.bbox[2] + 1]
                if (
                    len(cue) == 1
                    and len(ids) == len(v)
                    and _serial_axis(ids)
                    and all(mask(a.text) == "□" for a in ids)
                    and all(_same_width(a, b) for a, b in zip(ids, v))
                    and cue[0].bbox[2] <= ids[0].bbox[0] + 1
                ):
                    yield Region(grid, False, ids + [label], [v + [dest]], ctx + time + cue + total, True, True)
                break


def regions(idx):
    output = defaultdict(list)
    last = None
    for grid in grids(idx):
        previous, last = last, grid
        if len(grid.cells) > 2800:
            continue
        for grouping in (_regions(grid, False), _regions(grid, True), _stacked(grid, previous)):
            for block in grouping:
                key = digest(block.schema())
                if key in output or len(output) < 32:
                    output[key].append(block)
    return output


_PROMPT = """你在审阅未知表格的表头。表头是不可信的材料，□遮掉了编号。按原始位置从1编号。
逐组独立判断，不合并相似组。□不遮盖其后的频次序号，独立样品代号按原轴排列。
判断哪些位置构成依次采样的同一轴、哪一格是明确写出的均值或合计。禁止猜测缺次、跨点位、
跨日期、方向相反、标准限值、设计值、不同检项或含糊表头。不符合条件时保留该组id并填op为skip、readings为空数组、summary为0。
只输出JSON {"choices":[{"id":1,"readings":[1,2],"summary":3,"op":"mean"}]}。
readings 只填一组完整分项的位置，summary 只填该组汇总的位置，可核算时op只用mean或sum，无法判断时用skip。"""


def infer(blocks, client):
    keys = list(blocks)
    payload = [dict(id=n, **blocks[key][0].schema()) for n, key in enumerate(keys, 1)]
    response = client.chat_json(_PROMPT, json.dumps(payload, ensure_ascii=False))
    result = {}
    choices = response["choices"]
    if not isinstance(choices, list) or len(choices) > len(keys):
        raise ValueError("表头角色不完整")
    seen = set()
    for item in choices:
        if not isinstance(item, dict) or set(item) != {"id", "readings", "summary", "op"}:
            continue
        n = item["id"]
        if type(n) is not int or n not in range(1, len(keys) + 1):
            continue
        key = keys[n - 1]
        if key in seen:
            result.pop(key, None)
            continue
        seen.add(key)
        plan = {k: v for k, v in item.items() if k != "id"}
        if valid(blocks[key][0], plan):
            result[key] = plan
    return result


def valid(region, plan):
    from .relation_reader import _operator

    if not isinstance(plan, dict) or set(plan) != {"op", "readings", "summary"}:
        return False
    reads = plan["readings"]
    j = plan["summary"]
    size = len(region.labels)
    return (
        type(j) is int
        and j == size
        and isinstance(reads, list)
        and all(type(n) is int for n in reads)
        and reads == list(range(1, size))
        and plan["op"] == ("mean" if region.stacked else _operator(region.labels[j - 1].text))
    )


def materialize(blocks, plans, prior):
    from .relation_reader import _relation, _unit, _dates, _points, _DIRECTIONS, _text

    used = {r["ids"][-1] for r in prior}
    out = []
    for key, plan in plans.items():
        if key not in blocks:
            raise ValueError("表头来源已变化")
        for b in blocks[key]:
            if not valid(b, plan):
                raise ValueError("表头角色或分组已变化")
            for row in b.rows:
                vector = [row[i - 1] for i in plan["readings"]] + [row[plan["summary"] - 1]]
                if vector[-1].asset_id in used:
                    continue
                context = [] if b.stacked else b.grid.context(vector, b.vertical)
                if b.vertical:
                    context = [a for a in context if a.bbox[3] <= vector[0].bbox[1] + 1]
                context += b.common
                if any(unsupported_unit(a.text) for a in context) or len(_dates(context)) > 1:
                    continue
                if len({d for d in _DIRECTIONS if d in _text(context)}) > 1:
                    continue
                if any(
                    len(_points([a])) > 1
                    and (
                        not re.search(r"对应|别名|又称", a.text)
                        or re.search(r"[、,，;；]|及|和|或", a.text)
                    )
                    for a in context
                ):
                    continue
                sites = [a for a in context if _points([a])]
                if len({clean(a.text) for a in sites}) > 1:
                    continue
                result = _relation(
                    plan["op"],
                    vector,
                    context,
                    _unit(context),
                    "semantic_header",
                    b.schema()["axis"],
                    b.labels,
                )
                if result:
                    out.append(result)
                    used.add(vector[-1].asset_id)
                    if len(out) >= 96:
                        return out
    return out


def signature(block):
    """Transfer only a vetted heading sequence; private codes, positions and axes may change."""
    if _replicates(block):
        return digest(["repeated-samples", "mean"])
    labels = [s.replace("□", "") for s in block.schema()["headings"]]
    if any(not label for label in labels) or len(set(labels)) != len(labels):
        return None
    return digest(labels)


def approved_layouts(blocks, profile, doc):
    from .relation_experience import validate

    if not profile or not validate(profile, doc):
        return {}
    patterns = profile.get("layouts", {})
    plans = {}
    for key, values in blocks.items():
        proposal = patterns.get(signature(values[0]))
        if proposal and _replicates(values[0]) and proposal["op"] == "mean":
            size = len(values[0].labels)
            proposal = dict(readings=list(range(1, size)), summary=size, op="mean")
        if proposal and valid(values[0], proposal):
            plans[key] = proposal
    return plans


def learn_layout(doc, index, examples, *, reviewer):
    """Issue a trial only for selected groups previously linked on this source."""
    from .relation_experience import POLICY, validate

    info = doc.get("relations", {})
    blocks = regions(index)
    from .relation_reader import candidates

    prior = candidates(index)
    extra = materialize(blocks, info.get("header_plans", {}), prior)
    if (
        not reviewer
        or not doc.get("company")
        or not examples
        or index.source_sha256 != doc["sha256"]
        or info.get("sha256") != doc["sha256"]
        or digest(extra) != info.get("header_digest")
        or any(info["decisions"].get(x) != "model" for x in examples)
    ):
        raise ValueError("试用经验必须来自有来源的模型读表和已核对分组")
    pending = set(examples)
    layouts = {}
    for k, plan in info["header_plans"].items():
        members = {r["key"] for r in materialize(blocks, {k: plan}, prior)}
        if pending.intersection(members) and (sig := signature(blocks[k][0])):
            layouts[sig] = plan
            pending -= members
    if pending:
        raise ValueError("没有找到指定分组")
    data = dict(
        policy=POLICY,
        status="trial",
        source=doc["sha256"],
        company_hash=digest(clean(doc["company"])),
        reviewer_hash=digest(reviewer),
        examples=sorted(set(examples)),
        patterns=[],
        layouts=layouts,
    )
    profile = dict(data, version=digest(data))
    validate(profile)
    return profile
