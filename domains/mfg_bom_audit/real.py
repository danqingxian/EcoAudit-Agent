"""Procurement disclosures and contract performance. No BOM or delivery is inferred."""
from __future__ import annotations

import re

from domains.real_documents import Source, NUM, compact, field, line, number, probe, tables, unique


def _single_table(index, required):
    def matches():
        for rows in tables(index).values():
            header = rows[1]
            keys = {compact(a.text): c for c, a in header.items()}
            if set(required) <= set(keys) and len(keys) == len(header):
                yield keys, header, [row for n, row in rows.items() if n != 1]
    keys, header, items = unique(matches(), "分项明细表")
    if not items:
        raise ValueError("缺少分项明细")
    return keys, header, items


def _contract_identity(idx, scan):
    contract = line(idx, "合同编号[:：]")
    name = line(idx, "项目名称：" if scan else "合同名称：")
    code = field(contract, r'合同编号[:：][“"]?([\w-]+)')
    if scan:
        following = idx.assets[idx.assets.index(name)+1]
        title = field(name, r"项目名称：(.+)") + compact(following.text)
        return (code, title.split("（", 1)[0]), (contract, name, following)
    return (code, field(name, "合同名称：(.+)")), (contract, name)


def acceptance_checks(html, acceptance):
    identity, head = _contract_identity(html, False)
    report_identity, scan_head = _contract_identity(acceptance, True)
    acceptance_title = line(acceptance, "政府采购合同履约验收报告")
    decision = line(acceptance, "予以通过验收")
    amount = line(acceptance, "合同金额：")
    report = Source(acceptance, "acceptance", report_identity, (*scan_head, acceptance_title, decision))
    reference = report.fact(amount, number(field(amount, rf"合同金额：({NUM})万元$")), "万元")
    keys, header, items = _single_table(html, ("数量", "单价(元)", "合计(元)"))
    notice = Source(html, "disclosure", identity, (*head, *header.values()))
    checks, amounts = [], {}
    for n, row in enumerate(items, 1):
        qty, price, total = [row[keys[key]] for key in ("数量", "单价(元)", "合计(元)")]
        product = row[keys["采购内容" if "采购内容" in keys else "设备/服务名称"]]
        row_facts = {key: notice.fact(a, number(a.text), unit, product, subject=f"line-{n}")
                     for key, a, unit in (("quantity", qty, "1"), ("price", price, "元"), ("total", total, "元"))}
        checks.append(probe("M-LINE", "公示分项数量乘单价与合计勾稽", "quantity*price", "total", row_facts))
        amounts[f"item{n}"] = notice.fact(total, number(total.text), "元", product)
    checks.append(probe("M-ACCEPT", "公示分项合计与履约验收报告所引合同金额核对",
                        "+".join(amounts), "accepted", dict(amounts, accepted=reference), cross=True))
    printed = [a for a in html.assets if a.kind == "TXT" and "合同金额：" in a.text]
    if printed:
        amount = unique(printed, "公示合同金额")
        contract = notice.fact(amount, number(field(amount, rf"合同金额：({NUM})元$")), "元")
        checks.append(probe("M-DISCLOSED", "公示合同金额与验收报告合同金额核对",
                            "disclosed", "accepted", dict(disclosed=contract, accepted=reference), cross=True))
    return checks, {"items": len(items), "acceptance_conclusion": decision.asset_id,
                    "limitations": ["验收报告载有通过验收意见和合同金额，未逐行列示实收件数。"]}


def quote_checks(quote, declaration):
    keys, header, items = _single_table(quote, ("规格型号", "制造商名称", "单价", "数量", "总价", "是否进口"))
    item = unique(items, "单一产品的分项报价")
    project, package = line(quote, "^项目编号："), line(quote, "^包号：")
    unit = line(quote, "货币及单位：人民币/元$")
    model, manufacturer = (item[keys[k]] for k in ("规格型号", "制造商名称"))
    scope = (field(project, "项目编号：(.+)"), field(package, r"包号：(\d+)"),
             compact(model.text), compact(manufacturer.text))
    source = Source(quote, "quote", scope, (line(quote, "^分项报价表$"), project, package, unit,
                                              model, manufacturer, *header.values()))
    # The project/package is printed diagonally on both pages. Never join on vendor alone.
    stamps = [line(declaration, r"交易系统[\w-]+第\d+包", page=p, kind="ROT") for p in (1, 2)]
    package_identity = unique({(field(s, r"交易系统([\w-]+)第"), field(s, r"第(\d+)包"))
                               for s in stamps}, "声明函各页项目与包号")
    product = line(declaration, r"^\d+\.(?!（产品名称).+生产厂为[^（]+，厂址为")
    declared_model = field(product, "（([^）]+)），生产厂")
    declared_maker = field(product, "生产厂为(.+?)，厂址为")
    component = line(declaration, re.escape(declared_model) + r"）的中国境内生产的组件成本占比≥")
    domestic = line(declaration, "以下产品属于本国产品")
    preamble = line(declaration, "本国产品标准的产品成本之和占提供的全部产品成本之和的比例达$")
    ratio = line(declaration, rf"^到{NUM}%。$")
    if declaration.assets.index(ratio) != declaration.assets.index(preamble)+1:
        raise ValueError("比例与其统计口径不相邻")
    declaration_source = Source(declaration, "statement", (*package_identity, declared_model, declared_maker),
                                (*stamps, product, line(declaration, "^关于符合本国产品标准的声明函$"),
                                 line(declaration, "^关于本国产品比例的声明函$"), preamble))
    qty, price, total, imported = [item[keys[key]] for key in ("数量", "单价", "总价", "是否进口")]
    inputs = dict(quantity=source.fact(qty, number(field(qty, rf"^({NUM})\(台\)$")), "台"),
                  price=source.fact(price, number(price.text), "元/台"),
                  total=source.fact(total, number(total.text), "元"),
                  imported=source.fact(imported, imported.text, "1"),
                  domestic=declaration_source.fact(domestic, field(domestic, r"属于(.+?)。"), "1", product))
    checks = [
        probe("M-QUOTE", "同包同型号同厂商，按非进口报价及本国产品声明核对分项金额",
              "quantity*price", "total", inputs, when=dict(imported="否", domestic="本国产品"), cross=True),
        probe("M-STATEMENT", "非进口单品报价所对应整包的本国产品成本占比声明不超过100%",
              "package_percent", "1",
              dict(imported=inputs["imported"],
                   package_percent=declaration_source.fact(ratio, number(field(ratio, rf"到({NUM})%")), "%")),
              op="le", when=dict(imported="否"), cross=True)
    ]
    literal = field(component, r"组件成本占比≥(.+?)（规定比例）")
    return checks, {"component_share": {"status": "unreported" if literal == "/" else "review",
                                         "asset_id": component.asset_id},
                    "limitations": ["声明的整包本国产品成本占比不能代替单机组件成本占比。",
                                    "未提供成本底账，未推定实际比例或原产地合规。"]}


def contract_checks(idx, quantity):
    """Read the assigned contract and payment clauses. The bid annex covers a wider lot."""
    contract = line(idx, "^合同号：")
    scope = (field(contract, r"合同号：(\w+)$"),)
    heading = line(idx, "^第一条采购货物清单")
    section = line(idx, "^第二条合同总价款")
    table = idx.assets[idx.assets.index(heading):idx.assets.index(section)]
    labels = {key: unique((a for a in table if compact(a.text) == key), key)
              for key in ("规格型号", "数量", "单价（元）", "合计（元）", "设备总价", "合同总价")}
    columns = [labels[k] for k in ("规格型号", "数量", "单价（元）", "合计（元）")]

    def cell(header, candidates):
        return unique((a for a in candidates if a.page == quantity.page and
                       a.bbox[1] < quantity.bbox[3] and quantity.bbox[1] < a.bbox[3] and
                       header.bbox[0] <= (a.bbox[0]+a.bbox[2])/2 <= header.bbox[2]), header.text)

    model, count, price, item = [cell(h, table + [quantity]) for h in columns]
    if count is not quantity:
        raise ValueError("数量单元格定位错误")
    equipment = table[table.index(labels["设备总价"])+1]
    total = table[table.index(labels["合同总价"])+1]
    source = Source(idx, "contract", scope, (contract, heading, *labels.values(), model))
    unit_price = source.fact(price, number(price.text), "元")
    item_total = source.fact(item, number(item.text), "元")
    contract_total = source.fact(total, number(total.text), "元")
    fees = [(table[n-1], a) for n, a in enumerate(table) if a.text == "总价已包含"]
    if len(fees) != 3:
        raise ValueError("不能确认费用已包含在合同总价")
    included = {f"included{i}": source.fact(a, a.text, "1", label) for i, (label, a) in enumerate(fees)}
    checks = [
        probe("M-EQUIPMENT", "采购货物清单单价乘数量与合计核对", "price*quantity", "item_total",
              dict(price=unit_price, quantity=source.fact(quantity, number(quantity.text), "1"),
                   item_total=item_total)),
        probe("M-EQUIPMENT-SUM", "清单行金额与设备总价核对", "item_total", "equipment",
              dict(item_total=item_total, equipment=source.fact(equipment, number(equipment.text), "元"))),
        probe("M-CONTRACT", "费用已含在总价时，设备总价与合同总价核对", "equipment", "total",
              dict(equipment=source.fact(equipment, number(equipment.text), "元"), total=contract_total, **included),
              when={k: "总价已包含" for k in included})
    ]
    heading = line(idx, "^第三条付款条件")
    method = line(idx, "^（二）付款办法：$")
    payment = Source(idx, "contract", scope, (contract, heading, method))
    terms = [a for a in idx.assets[idx.assets.index(method)+1:] if re.search(r"支付合同总价\d+%合同款", a.text)]
    if len(terms) != 3:
        raise ValueError("未定位三期付款条件")
    rates, amounts = {}, {}
    for i, a in enumerate(terms, 1):
        pos = idx.assets.index(a)
        event, money = idx.assets[pos-1], idx.assets[pos+1]
        if not compact(event.text).startswith(f"{i}."):
            raise ValueError("付款条件与分期顺序不符")
        rate = payment.fact(a, number(field(a, r"支付合同总价(\d+)%合同款")), "%", event)
        amount = payment.fact(money, number(field(money, rf"小写：_?({NUM})）")), "元", a, event)
        rates[f"r{i}"], amounts[f"p{i}"] = rate, amount
        checks.append(probe(f"M-PAY-{i}", f"合同总价乘第{i}期付款比例与约定付款金额核对",
                            "total*rate", "amount", dict(total=contract_total, rate=rate, amount=amount)))
    checks.extend([
        probe("M-RATES", "三期付款比例合计100%", "+".join(rates), "1", rates),
        probe("M-PAY-SUM", "三期约定金额合计与合同总价核对", "+".join(amounts), "total",
              dict(amounts, total=contract_total))
    ])
    return checks, {"equipment_model_anchor": model.asset_id,
                    "limitations": ["合同内核对，不证明已付款或已到货。招标附件整包价格与单份合同范围不同。",
                                    "独立于另一采购项目的报价及本国产品声明，未建立跨项目金额关系。"]}
