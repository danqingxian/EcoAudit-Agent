"""Build a self-contained synthetic case. Run python scripts/build_preview.py."""
from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ecoaudit.evolve import rules
from ecoaudit.studio import data, pages
from examples.demo import run

OUTPUT = ROOT / "dist" / "EcoAudit-Demo.html"

STYLE = """
.demohead{background:var(--panel);border-bottom:1px solid var(--line)}
.demohead .wrap,.sources{display:flex;flex-wrap:wrap;align-items:center;gap:10px}
.demohead .wrap{justify-content:space-between;padding-top:17px;padding-bottom:17px}
.demohead strong{font-size:18px}
.demohead small{display:block;color:var(--ink2);font-size:13px;margin-top:3px}
.demohead .pill{color:var(--blue);background:var(--bluebg);vertical-align:middle;margin-left:10px}
.demohead .btn{background:var(--bg);font-weight:600}
.demohead .btn:hover{color:var(--blue);border-color:var(--blue)}
.detail{scroll-margin-top:15px}
.list{top:10px}
@media print{.sources{display:none}}
"""


def uri(file: Path, mime: str) -> str:
    raw = file.read_bytes()
    expected = {"image/png": b"\x89PNG\r\n\x1a\n", "application/pdf": b"%PDF-"}[mime]
    if not raw.startswith(expected):
        raise ValueError(f"文件格式错误 {file.name}")
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def report_script() -> str:
    """Retain the report renderer, notes and graph, removing the live server pages."""
    script = pages.js()
    cut = script.index("function renderHome(")
    script = script[:cut] + "\nrenderReport(EA.data);\n}\n"
    script = re.sub(r"^const reportUrl = .*?$", "", script, flags=re.MULTILINE)
    # The preview's one report has no report list to return to.
    script = re.sub(r'<a href="\$\{esc\(L\.home\)\}">总览</a> / ', "合成样例 · ", script)
    # Sandboxed HTML viewers can reject history writes even for page fragments.
    script = script.replace("history.replaceState(", "rememberTab(")
    script = """function rememberTab(_, title, fragment) {
      try { history.replaceState(null, title, fragment); } catch { /* no history in restricted viewers */ }
    }
    """ + script
    return script


def build() -> str:
    # Never read the production reports, cached findings or approved user rules.
    with TemporaryDirectory(prefix="ecoaudit-preview-") as tmp:
        folder = Path(tmp)
        reports, out = folder / "reports", folder / "out"
        with patch.object(rules, "RULE_DIR", folder / "empty-rules"):
            run(reports, out)

        def embed_image(name: str) -> str:
            if not re.fullmatch(r"AUD-DEMO-\d+_P\d+\.png", name):
                raise ValueError("意外的证据文件名")
            return uri(out / "evidence" / name, "image/png")

        sample = data.report_bundle(out, "DEMO", embed_image)
        if not sample or not sample["findings"] or not sample.get("comparison"):
            raise RuntimeError("缺少合成样例的疑点或跨文件结果")
        cross = sample["comparison"]
        if (cross["cross"]["status"] != "review" or
                {s["status"] for s in cross["scenarios"]} != {"review", "consistent"}):
            raise RuntimeError("合成样例没有复现预设的对照结果")
        sample["title"] = "海棠涂装示范线 · 送审前复核"
        docs = {"DEMO": "涂装_演示报告.pdf", "SPEC": "涂装_设备清单.pdf"}
        cross["documents"] = docs
        sources = "".join(
            f'<a class="btn" download="{name}" href="{uri(reports / name, "application/pdf")}">'
            f'下载{label} PDF ↓</a>'
            for name, label in zip(docs.values(), ("报告", "设备清单"))
        )
        header = f"""<header class="demohead"><div class="wrap">
          <div><strong>环评智核</strong><span class="pill">离线交互样例</span>
          <small>演示材料均为合成数据。对照 DA001 的装填量，查看跨文件复算后记录复核意见。</small></div>
          <div class="sources">{sources}</div>
        </div></header>"""
        html = pages.page("环评智核 · 海棠涂装示范线", "report", sample, {}, static=True)
        html = html.replace(pages.topbar({}, "", static=True), header)
        html = html.replace(pages.js(), report_script()).replace("</style>", STYLE + "</style>")
        html = html.replace("正在加载…", "正在加载合成样例…<noscript>请使用支持 JavaScript 的浏览器打开此文件。</noscript>")
        html = html.replace("<head>", """<head><meta http-equiv="Content-Security-Policy"
          content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'">""")
        if (header not in html or "fetch(" in html or "data:image/png;base64," not in html
                or re.search(r'''(?:src|href)=["'](?:https?:|file:|/[^/])''', html)):
            raise RuntimeError("离线资源检查失败")
        for path in (ROOT, folder, Path.home()):
            for token in (str(path), path.as_posix(), json.dumps(str(path), ensure_ascii=False)[1:-1]):
                if len(token) > 3 and token in html:
                    raise ValueError("页面出现本地路径，禁止导出")
        return html


if __name__ == "__main__":
    document = build()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(document, encoding="utf-8")
    print(f"已生成 {OUTPUT.name} · {OUTPUT.stat().st_size:,} 字节。可双击离线打开。")
