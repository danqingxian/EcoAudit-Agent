"""Document-bound contract quantities. A purchase does not establish installation."""

from collections import defaultdict
from decimal import Decimal
import re

from ecoaudit.intake_facts import clean, fact, mass


PURCHASE_TITLE = re.compile(r"采购合同|采购技术协议|设备技术协议|采购协议")
DEVICE = re.compile(r"(?<![A-Za-z])(?:TA|FA|AC)\d+(?![A-Za-z0-9-])", re.I)
MASS = re.compile(r"(?<![\d.,，-])(\d{1,9}(?:\.\d{1,6})?)(kg|千克|吨|t)(?![a-zA-Z/])", re.I)
FILL = re.compile(r"(?:装填|填装|填充|充填)量(?:为|:|=)?$")
DATE = re.compile(r"20\d{2}[年./-]\d{1,2}[月./-]\d{1,2}日?")
UNSAFE = re.compile(
    r"每箱|分箱|单箱|每级|单级|每台|单台|每层|单层|第[一二三\d]+级|全厂|"
    r"分摊|部分|合计|最大|最小|上限|下限|不少于|不超过|参考|拟定|示例|暂定|"
    r"不适用|未装填|拟装填|备用|换算|年用量|年采购|原有|原项目|±|~|[<>≥≤]"
)


def procurement_title(idx):
    lines = [a for a in idx.assets if a.kind in ("TXT", "ROW") and a.page <= 2]
    for a in lines[:6]:
        text = clean(a.text)
        if PURCHASE_TITLE.search(text) and not re.search(
            "示例|草稿|范本|招标|报价|详见|附件|拟签|未签|作废|按照|根据|依据|要求提供|参见|原合同", text
        ):
            return a


def add_explicit_fills(doc, idx):
    """Tag one explicit whole-assembly amount per device, not annual purchases."""
    stage = doc["stage"]
    title = procurement_title(idx) if stage == "procurement" else None
    if stage == "procurement" and not title:
        return
    if stage not in ("procurement", "eia") and doc["kind"] != "运行记录":
        return
    hits = defaultdict(list)
    ambiguous = set()
    for a in idx.assets:
        if a.kind not in {"TXT", "ROW"} or "_OCR_" in a.asset_id:
            continue
        text = clean(a.text)
        if not re.search("装填|填装|填充|充填", text):
            continue
        devices = {k.upper() for k in DEVICE.findall(text)}
        if not devices:
            continue
        quantities = list(MASS.finditer(text))
        if len(devices) != 1 or len(quantities) != 1 or UNSAFE.search(text):
            ambiguous.update(devices)
            continue
        (device,) = devices
        (q,) = quantities
        prefix = text[: q.start()]
        if (
            not re.search("整套|全套", prefix)
            or not FILL.search(prefix)
            or re.search("每年|年装填|采购总量|累计", text)
            or re.search(r"\d+套", text)
        ):
            ambiguous.add(device)
            continue
        if doc["kind"] == "运行记录":
            dates = DATE.findall(text)
            if (
                len(dates) != 1
                or not re.search("实装|实际|本次", prefix)
                or re.search("计划|预计|设计", text)
            ):
                ambiguous.add(device)
                continue
            role, scope = "运行记录", dates[0]
        else:
            if (
                "活性炭" not in text
                or not re.search("一次|单次|每次", prefix)
                or re.search("已装|实测|验收实", text)
            ):
                ambiguous.add(device)
                continue
            role, scope = ("采购要求" if stage == "procurement" else "环评设计"), "整套单次"
        val = mass(q[1], q[2].lower())
        if val > 0:
            hits[device].append((a, val, role, scope))
    for device, records in hits.items():
        if len(records) != 1 or device in ambiguous:
            continue
        a, val, role, scope = records[0]
        old = [r for r in doc["facts"] if r["field"] == "fill_kg" and r["facility"] == device]
        if any(
            Decimal(str(r["value"])) != val or a.asset_id not in r["ids"] or r["role"] != role
            for r in old
        ):
            continue
        if len(old) > 1:
            continue
        if old:
            # Keep original scope and IDs for existing design and log rules.
            old[0]["single_assembly"] = True
        else:
            anchors = ([title] if title and title != a else []) + [a]
            doc["facts"].append(
                fact("fill_kg", val, anchors, role, scope, device, single_assembly=True)
            )
