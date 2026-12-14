"""Zero-registration intake. Identify a project independently of its file name."""
from __future__ import annotations

from collections import defaultdict
import re

from ecoaudit.equipment import _identity, cover_identity
from ecoaudit.intake_facts import clean
from ecoaudit.reason.lifecycle import infer_stage

STAGES = {"eia": "环评", "procurement": "采购", "permit": "许可", "acceptance": "验收与运行"}
ORG = r"[\u4e00-\u9fffA-Za-z0-9()·&-]{2,65}?(?:有限公司|股份公司|集团公司|公司|制品厂|加工厂|厂|合作社|研究院)"
PHASE = r"先行|分期|[第]?[一二三四五六七八九十\d]+(?:期|阶段)"


def normal(s):
    return re.sub(r"[、，,。:]", "", clean(s)).casefold()


def _year(cover):
    """Only a date line on the cover or an explicit acceptance meeting date.

    Project approvals mentioned in the introductory paragraph are not dates of
    the uploaded report. A missing year is preferable to borrowing one.
    """
    digits = str.maketrans("零〇○O二一三四五六七八九", "0000213456789")
    lines = [clean(a.text).translate(digits) for a in cover[:12]]
    for line in lines:
        date = re.fullmatch(r"(?:编制(?:时间|日期)?|报告日期|时间|日期)?:?((?:19|20)\d{2})年"
                            r"(?:[\d十]{1,2}月?(?:[\d十]{1,3}日?)?)?", line)
        if date:
            return int(date[1])
    event = re.search(r"((?:19|20)\d{2})年\d{1,2}月\d{1,2}日[^。;]{0,35}组织[^。;]{0,180}验收",
                      "".join(lines))
    return int(event[1]) if event else None


def _corroborate_title(idx, names):
    """An original project-name row may resolve competing OCR cover readings."""
    if not names or any("_OCR_" not in ref for refs in names.values() for ref in refs):
        return
    for a in idx.assets:
        if a.page > 20 or a.kind != "ROW" or "_OCR_" in a.asset_id:
            continue
        if match := re.fullmatch(r"(?:建设)?项目名称:?([^:;|]{3,100})", clean(a.text)):
            for name, refs in names.items():
                if normal(name) == normal(match[1]):
                    refs.insert(0, a.asset_id)


_OWNER = re.compile(r"^(?:建设单位(?:名称)?|企业名称|排污单位(?:名称)?|单位名称|业主单位|采购人)"
                    r"(?:\((?:盖章|公章)\))?[:_]*")


def _company(idx, lines, ids, warnings):
    for i, a in enumerate(lines):
        field = _OWNER.match(clean(a.text))
        if not field:
            continue
        name = field.string[field.end():]
        # In an acceptance opinion, “建设单位于…委托…公司” names a contractor.
        if re.match(r"(?:于\d|已有|已经|委托|负责|应当|联系人|统一社会信用|地址)", name):
            continue
        following = lines[i+1] if i+1 < len(lines) and lines[i+1].page == a.page else None
        if m := re.fullmatch(ORG, name):
            ids.append(a.asset_id)
            return m[0]
        if following and (m := re.fullmatch(ORG, name + clean(following.text))):
            ids.extend([a.asset_id, following.asset_id])
            return m[0]
        # Recover an OCR-truncated company suffix only from independently printed text.
        if "_OCR_" in a.asset_id and len(name) >= 7 and name.endswith(("有限公","有限")):
            for b in idx.assets:
                if b.kind == "TXT" and "_OCR_" not in b.asset_id and b.page <= 24:
                    m = re.match(r"^(" + re.escape(name) + r"(?:公司|司))(?=[(,。]|$)", clean(b.text))
                    if m:
                        warnings.append("封面识别的单位名不完整，已对照正文全称，请复核。")
                        ids.extend([a.asset_id, b.asset_id])
                        return m[1]
    return ""


def identify(idx):
    lines = sorted((a for a in idx.assets if a.page <= 4 and a.kind in ("TXT","ROW","OCR")),
                   key=lambda a: a.page)
    cover = [a for a in lines if a.page == 1 and a.kind in ("TXT","OCR")]
    front = "".join(clean(a.text) for a in cover)[:680]
    heading = cover_identity(idx) or {}
    names = _identity(idx)
    _corroborate_title(idx, names)
    ids, warnings = [], []
    # A printed project-name cell outranks competing OCR transcriptions.
    ranked = defaultdict(list)
    for name, refs in names.items():
        level = 2 if any(idx.get(r).kind == "ROW" for r in refs) else int(any("_OCR_" not in r for r in refs))
        ranked[level].append(name)
    primary = ranked[max(ranked)] if ranked else []
    title = ""
    if len({normal(n) for n in primary}) == 1:
        title = primary[0]
        ids.extend(names[title][:3])
        if len({normal(n) for n in names}) > 1:
            warnings.append("项目名称存在不同写法，采用项目名称栏，保留其他识别结果供复核。")
    elif primary:
        warnings.append("发现多个项目标题，请补对应项目的基本情况页。")
    else:
        for a in lines:
            if m := re.fullmatch(r"(?:建设)?项目名称:?([^:;|]{3,100})", clean(a.text)):
                title = m[1]
                ids.append(a.asset_id)
                break
    company = _company(idx, lines, ids, warnings)
    if m := re.match(r"^("+ORG+")(?!区|房|址|界|内|外)",title):
        # A masked cover can omit characters from the middle of the company.
        full = m[1]
        if not company or (company.endswith("限公司") and not company.endswith("有限公司") and
                           full.startswith(company[:-3]) and full.endswith("有限公司")):
            if company and full != company:
                warnings.append("封面单位字样不完整，按项目名称栏展示全称，请核对。")
            company = full
        elif normal(company) != normal(full):
            warnings.append("封面单位与项目标题不一致，不自动跨档合并。")
            company = ""
    aliases = []
    numbers = set()
    for a in idx.assets:
        if a.page > 12 or a.kind not in ("TXT", "ROW"):
            continue
        s = clean(a.text)
        if company and company in s:
            if m := re.search(r"(?:原名|曾用名|原称|原公司名称):?("+ORG+")",s):
                aliases.append(m[1])
                ids.append(a.asset_id)
        if m := re.match(r"^(?:建设)?项目代码:?(\d{4}-\d{6}-\d{2}-\d{2}-\d{5,8})(?!\d)",s):
            numbers.add(m[1])
            ids.append(a.asset_id)
    stage = infer_stage(idx)
    role = heading.get("document_kind") or STAGES.get(stage,"文种待确认")
    if re.search(r"(?:活性炭更换|换炭|运行|活性炭运行)(?:记录|台账)",front[:90]):
        stage, role = "acceptance", "运行记录"
    elif heading.get("stage") != "eia" and re.search(r"验收(?:监测|调查)?(?:报告[表书]?|意见)|环保设施验收",front[:180]):
        stage = "acceptance"
        role = "验收意见" if "验收意见" in front[:180] else "验收报告"
    elif stage == "unknown" and re.search(r"环境影响报告[书表]",front[:100]):
        stage,role = "eia","环评报告"
    phase = (re.search(PHASE, heading.get("phase") or "") or re.search(PHASE, title) or
             re.search(r"(?:先行|分期|第?[一二三四五六七八九十\d]+(?:期|阶段))(?=\)?[\da-zA-Z.]{0,14}(?:竣工|验收))",
                       front[:175]))
    if not company or not title:
        warnings.append("企业或工程身份未读清，暂按独立文件保留。")
    if len(numbers)>1:
        warnings.append("申报代码存在冲突，暂不合并。")
    return dict(company=company, project=title, stage=stage, kind=role, year=_year(cover),
                phase=phase[0] if phase else "", aliases=sorted(set(aliases)), numbers=sorted(numbers),
                identity_ids=list(dict.fromkeys(ids + [a.asset_id for a in cover[:12]])),
                titles=list(names), warnings=warnings)
