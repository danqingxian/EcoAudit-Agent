"""Generate synthetic, traceable evidence. No network or external reports required."""
from __future__ import annotations

import json
import os
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

from ecoaudit.cli import audit_file
from ecoaudit.parser.loader import index_any
from ecoaudit.reconcile import reconcile, review_balance

ROOT = Path(__file__).resolve().parents[1]


def generate(path: Path, specification=False, fill=300):
    path.parent.mkdir(exist_ok=True, parents=True)
    if path.exists() and b"EcoAuditSynthetic" not in path.read_bytes():
        raise FileExistsError(f"{path.name} 已存在，避免覆盖其他文件。")
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    doc = Canvas(str(path), pagesize=A4, invariant=1)
    doc.setAuthor("EcoAuditSynthetic")
    doc.setTitle("EcoAuditSynthetic")
    def txt(x, y, s, size=12):
        doc.setFont("STSong-Light", size)
        doc.drawString(x, y, s)
    def head(title):
        doc.setFillColorRGB(.02, .26, .25)
        txt(46, 776, title, 20)
        txt(46, 747, "项目名称：海棠涂装示范线", 14)
        doc.line(46, 730, 547, 730)
        txt(46, 40, "教学用合成材料    /    不对应实际企业或审批文件", 10)
        doc.setFillColorRGB(.08, .15, .19)
    if specification:
        head("设备清单    /    废气治理设施")
        txt(46, 680, "DA001  二级活性炭吸附装置，整套装填量为 1.08 t。")
        txt(46, 650, "DA001  每年更换 4 次。")
    else:
        head("建设项目环境影响报告表    /    核算依据")
        txt(46, 690, "本项目设置一套二级活性炭吸附装置，废气经 DA001 排气筒排放。")
        txt(46, 658, "DA001  本项目采用蜂窝活性炭，整套装填量为 1080 kg。")
        txt(46, 628, "DA001  每年更换 4 次，活性炭 3 个月更换一次。")
        txt(46, 598, "DA001  年吸附量为 0.5274 t/a。")
        txt(46, 568, "DA001  废活性炭产生量为 4.8474 t/a。")
        txt(46, 535, "s—动态吸附量，取 15%")
        txt(46, 485, "表 3-2  污染物排放总量表（单位 t/a）")
        for x in [46, 214, 330, 436, 546]:
            doc.line(x, 408, x, 470)
        for y in [408, 439, 470]:
            doc.line(46, y, 546, y)
        for x, label, val in zip([56, 231, 342, 450], ["污染物", "产生量", "削减量", "排放量"],
                                 ["非甲烷总烃", "0.586", "0.5274", "0.0586"]):
            txt(x, 450, label)
            txt(x, 419, val)
        for x, label in [(46, "喷漆工序"), (212, "活性炭吸附装置"), (397, "DA001 排气筒")]:
            doc.rect(x, 270, 139, 43)
            txt(x+15, 286, label)
        for x0, x1 in [(185, 212), (351, 397)]:
            doc.line(x0, 291, x1, 291)
            doc.line(x1-6, 295, x1, 291)
            doc.line(x1-6, 287, x1, 291)
        txt(181, 241, "图 3-1  废气处理工艺流程图")
        doc.showPage()
        head("建设项目环境影响报告表    /    设备参数")
        txt(46, 684, f"DA001  装填量为 {fill} kg。")
        txt(46, 628, "表 4-6  活性炭吸附装置技术参数")
        for x in (46, 302, 546):
            doc.line(x, 482, x, 610)
        for i, (k, v) in enumerate([("活性炭种类", "蜂窝活性炭"), ("一次装填量（kg）", str(fill)),
                                    ("动态吸附量（%）", "15"), ("更换频次", "3 个月")]):
            doc.line(46, 610-i*32, 546, 610-i*32)
            txt(58, 588-i*32, k)
            txt(316, 588-i*32, v)
        doc.line(46, 482, 546, 482)
    doc.save()


def run(reports, out):
    reports, out = Path(reports), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    report, spec = reports / "涂装_演示报告.pdf", reports / "涂装_设备清单.pdf"
    generate(report)
    generate(spec, specification=True)
    result = audit_file(str(report), "DEMO", out, crop=True, use_llm=False)
    a, _ = index_any(report, "DEMO")
    b, _ = index_any(spec, "SPEC")
    b.to_json(out / "SPEC_assets.json")
    cross = reconcile([a, b], "DA001")
    rows = [r for r in cross["evidence"] if r["document"] == "DEMO"]
    def pick(name, page):
        return next(r["asset_id"] for r in rows if r["field"] == name and r["page"] == page)
    checks = [review_balance(a, pick("fill_kg", page), pick("cycles", 1),
                             pick("removed_kg", 1), pick("waste_kg", 1)) for page in (1, 2)]
    (out / "DEMO_comparison.json").write_text(json.dumps(
        {"cross": cross, "scenarios": checks}, ensure_ascii=False, indent=2), encoding="utf-8")
    return result, cross, checks


if __name__ == "__main__":
    result, cross, checks = run(os.getenv("ECOAUDIT_REPORTS", ROOT / "reports"), os.getenv("ECOAUDIT_OUT", ROOT / "out"))
    print("演示报告疑点", [f["category"] for f in result["findings"]])
    print("跨文件核对", cross["comparisons"][0])
    print("两种口径的年废炭量（kg）", [x["expected_kg"] for x in checks])
    print("详见输出目录内 DEMO_疑点清单.md 和 DEMO_comparison.json")
