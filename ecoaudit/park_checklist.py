"""Evidence locations for a scoped technical review. Never issue an acceptance decision."""

import re

from ecoaudit.intake_facts import clean


SOURCES = {
    "验收暂行办法第4、6至8、11至14条": "https://www.mee.gov.cn/xxgk2018/xxgk/xzgfxwj/202301/W020171127564463305172.pdf#page=2",
    "污染影响类验收技术指南": "https://www.mee.gov.cn/xxgk2018/xxgk/xxgk01/201805/t20180522_629585.html",
    "排污许可管理办法第14、36、39条": "https://www.mee.gov.cn/xxgk2018/xxgk/xxgk02/202404/t20240408_1070139.html",
}

# Match section and attachment titles. A title or TOC entry is a lead only.
ITEMS = {
    "eia": ("环评", r"环境影响报告[书表]|环评报告[书表]?", "核建设范围、审批版本和本期产线"),
    "approval": (
        "环评批复",
        r"环评批复|环境影响报告[书表].{0,12}(?:的批复|审批决定)",
        "核文号、日期和批准条件",
    ),
    "permit": (
        "排污许可证",
        r"(?<!水)(?<!申领)排污许可证(?:正本|副本)?",
        "先辨别管理类别。应持证的再核有效期、排口及限值",
    ),
    "registration": (
        "排污登记",
        r"(?:固定污染源)?排污登记(?:表|回执)",
        "登记单位核登记回执、有效期和变更情况",
    ),
    "monitor": (
        "验收监测或调查报告",
        r"验收(?:监测|调查)报告[表书]?",
        "核工况、采样点、因子和监测周期",
    ),
    "opinion": ("验收意见", r"验收意见", "核日期、验收范围、结论和后续要求"),
    "explanation": ("其他需要说明的事项", r"其他需要说明的事项", "核建设过程、配套措施和整改情况"),
    "operation": (
        "设施运行与更换记录",
        r"(?:设施运行|活性炭更换|换炭|运行)(?:记录|台账)(?:表)?",
        "按设施、日期核生产及治理同步运行和更换批次",
    ),
    "waste": (
        "危废记录",
        r"(?:危废|危险废物)(?:管理)?(?:台账|转移联单)",
        "涉及危废时分开核产生、库存与实际转移",
    ),
    "filing": (
        "验收公开和填报",
        r"验收报告公示(?:证明|截图)?|验收信息平台填报(?:回执|截图)?",
        "核公开和平台填报的时点与内容",
    ),
}

ARTICLE8 = (
    ("设施同步投用", "批复和竣工图、同步投用情况", ("eia", "approval", "operation")),
    ("排放和总量", "国家地方要求、环评批复、监测工况和控制指标", ("approval", "monitor", "permit")),
    ("重大变动手续", "行业清单、实际变化、环境影响及审批文件", ("eia", "approval", "monitor")),
    ("重大污染或生态破坏", "施工事件、治理和恢复记录", ("explanation",)),
    ("无证或不按证排污", "先核管理类别，再核排污时点和许可执行", ("permit", "registration", "monitor")),
    ("分期设施能力", "是否分期，本期实际负荷与治理能力", ("monitor", "operation")),
    ("处罚后责令改正", "本项目处罚决定和整改完成证据", ("explanation",)),
    ("报告真实性和完整性", "原始记录、报告缺漏与结论依据", ("monitor", "opinion", "explanation")),
    ("其他法定限制", "专业人员补查其他适用规定", ()),
)
TOC = re.compile(r"\.{3,}|…|第?\d+页$|(?:目录|索引)")
SENTENCE = re.compile(
    r"未取得|未提交|尚未|未提供|需提供|应(?:当)?(?:申领|申请|取得|编制|办理)|不得|不涉及|拟申请|申请表|申请书|无需|[。；;]"
)
PATTERNS = {k: re.compile(v[1]) for k, v in ITEMS.items()}
COMMISSION = re.compile(r"准备调试|拟(?:进行|开始|开展)调试|调试前自查|调试方案$")
REGISTRATION = re.compile(
    r"(?:本项目|本单位|本企业).{0,18}(?:实行|属于|纳入|按照)排?污?(?:许可)?登记管理"
)


def _scan(idx, doc):
    hits = {}
    pages = set()
    for a in idx.assets:
        if a.kind not in ("TXT", "ROW", "OCR") or not a.text.strip():
            continue
        pages.add(a.page)
        if len(a.text) > 240:
            continue
        t = clean(a.text)
        if re.search("历史|原有工程|现有工程|原项目|规划环评|转引|审查文件名称", t):
            continue
        contents = bool(TOC.search(t))
        if not contents and REGISTRATION.search(t) and not re.search("不属于|不实行|不纳入|不按照", t):
            hits.setdefault("registered", (3, a))
        if SENTENCE.search(t.rstrip("。")):
            continue
        t = t.rstrip("。")
        for key, pattern in PATTERNS.items():
            found = pattern.search(t)
            if not found:
                continue
            if doc.get("stage") == "eia" and key in {"monitor", "opinion", "explanation", "filing"}:
                # A prior project's acceptance attached to a new EIA cannot close this one.
                continue
            if key in {"eia", "approval"} and re.search("主要结论|园区规划|规划环境影响", t):
                continue
            if key in {"permit", "registration", "operation", "waste", "approval"}:
                start = t[: found.start()]
                if start and not re.fullmatch(
                    r"(?:附件|附录|附表|第)?[一二三四五六七八九十:、.\d]*(?:部分|企业)?(?:废水|废气|治理|环保|生产|固定污染源)?|[^，。:]{2,60}(?:公司|厂|项目)|关于.{1,68}项目",
                    start,
                ):
                    continue
            if not contents and t[found.end() :].strip("()附件:、，-0123456789"):
                continue
            # A facility's statutory guidance or an internal citation isn't a permit.
            if not contents and re.search(
                "根据|依据|参照|详见|见附件|执行|编制要求|应提供|参见|见表", t[: found.start()]
            ):
                continue
            grade = 1 if contents else 2 if "_OCR_" in a.asset_id or a.kind == "OCR" else 3
            if grade > hits.get(key, (0,))[0]:
                hits[key] = grade, a
        if not contents and COMMISSION.search(t):
            hits.setdefault("commission", (3, a))
    return hits, max(idx.n_pages - len(pages), 0)


def _where(code, a):
    return dict(code=code, page=a.page, id=a.asset_id, excerpt=a.text[:86])


def checklist(project, docs, indexes):
    """Only inspect validated indexes for this project, not its authorized neighbours."""
    codes = set(project["codes"])
    selected = {d["code"]: d for d in docs if d["code"] in codes}
    if not codes or set(selected) != codes or not codes <= indexes.keys():
        raise ValueError("项目档案不完整，请核实授权版本")
    best = {}
    unread = 0
    for code, d in selected.items():
        idx = indexes[code]
        if idx.project_code != code or not idx.source_sha256 or idx.source_sha256 != d.get("sha256"):
            raise ValueError("原件版本不符，请重新检查")
        hits, missing = _scan(idx, d)
        unread += missing
        for key, (grade, a) in hits.items():
            if grade > best.get(key, (0,))[0]:
                best[key] = grade, _where(code, a)

    def located(key):
        return best.get(key, (0,))[0] >= 2

    # A final opinion is not proof of acceptance, publication or filing.
    relevant = (
        located("monitor")
        or located("opinion")
        or any(
            d.get("stage") == "acceptance" and d.get("kind") != "运行记录" for d in selected.values()
        )
    )
    records = any(d.get("kind") == "运行记录" for d in selected.values())
    if located("commission") and not relevant and not records:
        stage = "调试前"
    elif relevant and located("opinion"):
        stage = "验收意见与归档复核"
    elif relevant:
        stage = "验收资料复核，办结状态待确认"
    elif records:
        stage = "运行记录复核"
    else:
        stage = "材料初查，办理事项待确认"
    notices = []
    if stage == "调试前":
        notices.append(
            "调试前先确认环保设施与主体同时建成，且依法应持证的已取证。任一必要条件不满足时不得调试。"
        )
    if relevant and not located("opinion"):
        notices.append("先确认是在审监测稿，还是已经完成验收。仅有监测稿时先核工况和监测点。")
    if relevant and located("opinion"):
        notices.append("已定位验收意见线索，仍须查结论、公开和平台填报，不能据此认定已经办结。")
    if located("registered") or located("registration"):
        notices.append("有登记管理线索，先核适用类别与时点。登记管理不能按无证排污处理。")
    materials = []
    for key, (label, _, action) in ITEMS.items():
        grade, proof = best.get(key, (0, None))
        if grade:
            status = {1: "仅目录线索", 2: "扫描转写待核原图", 3: "已定位标题，内容待核"}[grade]
        elif (
            key in {"opinion", "explanation", "filing"}
            and not located("opinion")
            or key in {"monitor", "operation", "waste"}
            and stage == "调试前"
        ):
            status = "阶段未确认或尚未形成，先不索要"
        elif key == "permit" and (located("registered") or located("registration")):
            status = "先核登记类别，不直接索证"
        elif key in {"registration", "permit", "waste", "operation"}:
            status = "按适用条件核实"
        elif not relevant and key in {"monitor", "opinion", "explanation", "filing"}:
            status = "办验收时再核"
        else:
            status = "本次未定位，先查旧档和未读页"
        materials.append(
            dict(key=key, item=label, status=status, evidence=[proof] if proof else [], action=action)
        )

    checks = []
    if relevant:
        for i, (item, needs, keys) in enumerate(ARTICLE8, 1):
            refs = [k for k in keys if located(k)]
            checks.append(
                dict(
                    item=i,
                    check=item,
                    needs=needs,
                    leads=refs,
                    status="人工补查" if i == 9 else "有线索待核" if refs else "缺证待核",
                )
            )
    return dict(
        stage=stage,
        scope={"documents": len(codes), "pages_without_text": unread},
        stage_evidence=[best[k][1] for k in ("commission", "registered") if k in best],
        notices=notices,
        materials=materials,
        article8=checks,
        sources=dict(SOURCES),
        boundary="只清点本项目授权资料。目录、标题和扫描转写均需复核。未定位不能推断未办理或违法。第八条仅列核查线索，不代签验收。",
    )
