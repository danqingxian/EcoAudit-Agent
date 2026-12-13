"""Crosswalk general public budget spending by department, fiscal year and function."""
import re

from domains.real_documents import Source, NUM, compact, field, line, number, probe, tables


def _functional_table(idx, final):
    cover = [a for a in idx.page_assets(1) if a.kind == "TXT"]
    title = compact("".join(a.text for a in cover))
    year, department = re.fullmatch(r"(\d{4})年度?(.+?)部门" + ("决算" if final else "预算"), title).groups()
    caption = "一般公共预算财政拨款支出决算表" if final else "一般公共预算支出表（按功能分类）"
    columns = ["本年支出合计" if final else "支出总计", "基本支出", "项目支出"]
    data = {}
    for rows in tables(idx).values():
        header = rows[1]
        page = next(iter(header.values())).page
        if not any(compact(a.text) == caption for a in idx.page_assets(page) if a.kind == "TXT"):
            continue
        heading = line(idx, "^" + re.escape(caption) + "$", page=page)
        org = line(idx, r"^(?:部门|单位名称)[:：](.+?)单位[:：]万元$", page=page)
        if field(org, r"[:：](.+?)单位[:：]万元$") != department:
            raise ValueError("表头与封面部门不一致")
        headings = {compact(a.text): col for col, a in header.items()}
        total, basic, project = [headings[s] for s in columns]
        code_headers = rows[2] if final else header
        code_key = {compact(a.text): c for c, a in code_headers.items()}
        code, category = code_key["功能分类科目编码" if final else "科目编码"], code_key["科目名称"]
        source = Source(idx, "final" if final else "initial", (department, year, "一般公共预算功能分类"),
                        (*cover, heading, org, *header.values(), code_headers[code], code_headers[category]))
        for n, row in rows.items():
            if n <= (3 if final else 1):
                continue
            if final and compact(row.get(code, row.get(category)).text) in ("项目", "功能分类科目编码", "栏次"):
                continue
            if code not in row:
                name = row[category] if final else row[headings["预算单位"]]
                if compact(name.text) != ("合计" if final else department):
                    raise ValueError("未识别总计口径")
                key, context = "total", [name]
            else:
                key = compact(row[code].text)
                if not re.fullmatch(r"\d{3}(?:\d{2}){0,2}", key):
                    raise ValueError("未知功能分类编码")
                context = [row[code], row[category]]
            if key in data:
                raise ValueError("重复功能分类编码，不能直接合并")
            data[key] = (compact(context[-1].text), {
                label: source.fact(row[c], number(row[c].text), "万元", *context, subject=key)
                for label, c in zip(("amount", "basic", "project"), (total, basic, project))
            })
    if "total" not in data:
        raise ValueError("缺少一般公共预算总计")
    return data, source


def _change_explanation(final, source, initial_total, final_total):
    intro = line(final, "其中：一般公共预算财政拨款支出$")
    text = [a for a in final.page_assets(intro.page) if a.kind == "TXT"]
    start = text.index(intro)
    delta, rate = text[start+1:start+3]
    amount = number(field(delta, rf"^({NUM})万元，比年初预算数减少"))
    decrease = number(field(delta, rf"比年初预算数减少({NUM})万元，下降$"))
    percent = number(field(rate, rf"^({NUM})%，主要变动情况"))
    fact = source.fact
    return [
        probe("G-TEXT", "决算说明与决算表同口径金额一致", "reported", "actual",
              dict(reported=fact(delta, amount, "万元", intro), actual=final_total)),
        probe("G-DECREASE", "年初预算减决算与披露的减少额一致", "initial-actual", "decrease",
              dict(initial=initial_total, actual=final_total, decrease=fact(delta, decrease, "万元", intro)),
              cross=True),
        # Disclosure is rounded to one decimal point in percentage units.
        probe("G-RATE", "执行率与披露的年初预算降幅互补", "actual/initial", "1-decrease_rate",
              dict(initial=initial_total, actual=final_total, decrease_rate=fact(rate, percent, "%", intro, delta)),
              atol=0.0005, cross=True)
    ]


def fiscal_checks(initial, final):
    before, _ = _functional_table(initial, False)
    after, source = _functional_table(final, True)
    checks = []
    for role, data in (("INITIAL", before), ("FINAL", after)):
        for _, facts in data.values():
            # Published values in 万元 are rounded to 0.01, i.e. 100 元 in the DSL.
            checks.append(probe("G-SUM-" + role, "基本支出加项目支出与合计勾稽",
                                "basic+project", "amount", facts, atol=100))
    for key in sorted(before.keys() & after.keys()):
        if key != "total" and before[key][0] != after[key][0]:
            raise ValueError(f"{key} 同码异名，须复核")
        checks.append(probe("G-EXECUTION", "决算数除以年初预算数，超过100%仅提示复核",
                            "actual/initial", "1",
                            dict(initial=before[key][1]["amount"], actual=after[key][1]["amount"]),
                            op="le", cross=True))
    checks += _change_explanation(final, source, before["total"][1]["amount"], after["total"][1]["amount"])
    return checks, {
        "initial_only": sorted(before.keys() - after.keys()),
        "final_only": sorted(after.keys() - before.keys()),
        "limitations": ["仅比较一般公共预算功能分类，类、款、项逐级独立，不能跨层加总。",
                        "执行率以年初预算为分母，超过100%需查调整预算或资金调剂。未配对科目没有按零处理。"]
    }
