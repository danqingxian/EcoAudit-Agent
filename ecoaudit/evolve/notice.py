"""复核通报解析：把“质量抽查处理意见”附件清单拆成逐条问题。"""
from __future__ import annotations

import re
import json
import hashlib
from pathlib import Path

from ecoaudit.parser.word import read_any_text


def read_text(path: str | Path) -> str:
    """通报可以是 .doc / .docx / RTF / 网页 / .txt / .pdf。Word 类文件用纯 Python 直读，不需要装 Word 或 LibreOffice。"""
    path = Path(path)
    if path.read_bytes()[:5].startswith(b"%PDF"):
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            return "\n".join((pg.extract_text() or "") for pg in pdf.pages)
    return read_any_text(path)


def parse_notice(path: str | Path) -> dict:
    t = read_text(path).replace("\r\n", "\n")
    if t.lstrip().startswith("{"):
        # 其他地区表头不统一，允许人工核对后导入结构化通报，不猜测项目归属。
        d = json.loads(t)
        if not isinstance(d, dict) or not all(isinstance(d.get(k), str) and d[k].strip()
                                               for k in ("title", "date", "issuer")):
            raise ValueError("结构化通报必须包含 title、date 和 issuer。")
        if not isinstance(d.get("items"), list) or not d["items"]:
            raise ValueError("结构化通报缺少 items。")
        ids = set()
        for row in d["items"]:
            if (not isinstance(row, dict) or type(row.get("item")) is not int or row["item"] < 1
                    or row["item"] in ids or not all(isinstance(row.get(k), str) and row[k].strip()
                                                    for k in ("project", "problem"))):
                raise ValueError("通报条目需要唯一正整数 item、项目名称 project 和原文 problem。")
            ids.add(row["item"])
            for key in ("unit", "type", "district", "approval_no", "penalty"):
                row.setdefault(key, "")
            row.setdefault("basis", [])
            if not isinstance(row["basis"], list) or not all(isinstance(x, str) for x in row["basis"]):
                raise ValueError("basis 应为字符串数组。")
        return d
    title = re.search(r"关于.{4,40}?通知", t.replace("\n", ""))
    body = t[: t.find("处理建议")] if "处理建议" in t else t
    date = re.findall(r"(20\d{2}年\d{1,2}月\d{1,2}日)", body)   # 落款日期：正文（附件清单之前）最后一个日期
    issuer = t.strip().split("\n")[0].strip()
    att = t[t.find("处理建议"):] if "处理建议" in t else t
    lines = [l.strip() for l in att.split("\n")]
    items, cur = [], None
    for l in lines[1:]:
        if re.fullmatch(r"\d{1,2}", l):
            if cur:
                items.append(cur)
            cur = {"item": int(l), "lines": []}
        elif cur is not None and l:
            cur["lines"].append(l)
    if cur:
        items.append(cur)
    out = []
    for it in items:
        ls = it["lines"]
        prob = next((l for l in ls if "不符合" in l or "遗漏" in l or "未" in l and len(l) > 40), "")
        pen = next((l for l in ls if "记分" in l), "")
        basis = re.findall(r"《[^》]+》\s*[\d.]+|HJ\s?[\d.]+-\d{4}》?\s*[\d.]+", prob)
        out.append({"item": it["item"], "unit": ls[0] if ls else "", "project": ls[1] if len(ls) > 1 else "",
                    "type": ls[2] if len(ls) > 2 else "", "district": ls[3] if len(ls) > 3 else "",
                    "approval_no": re.sub(r"\s+", "", ls[4]) if len(ls) > 4 else "", "problem": prob,
                    "penalty": pen, "basis": basis})
    return {"issuer": issuer, "title": title.group(0) if title else "", "date": date[-1] if date else "", "items": out}


def make_meta(nt: dict, it: dict) -> dict:
    """保留确认项目身份所需的独立字段，并避免不同地区的附件同号冲突。"""
    date = nt["date"]
    issuer, title = nt["issuer"], nt["title"]
    seed = issuer + title + date + it["project"]
    prefix = ("CQ2025" if "重庆市生态环境局" in issuer and "2025年第二批建设项目环评文件" in title
              else hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12].upper())
    desc = "，".join(k for k in [it["type"], it["approval_no"]] if k)
    return {"id": f"R-{prefix}-{it['item']:02d}", "title": f"{issuer}《{title}》", "date": date,
            "item": it["item"], "project_name": it["project"],
            "project": (it["unit"] + " " + it["project"]).strip() + (f"（{desc}）" if desc else ""),
            "quote": it["problem"], "basis": "；".join(it["basis"] + [it["penalty"]]).strip("；"),
            "url": nt.get("url", "")}
