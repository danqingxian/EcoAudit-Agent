"""导出静态演示站：python -m ecoaudit.studio.export --out site

生成 index.html、report-<编码>.html、evolve.html 和 evidence/ 截图，全部相对链接、无外网依赖。
导出内容可能包含原件摘录。分享时请选择独立的、仅包含获准数据的来源目录和空目标目录。
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from ecoaudit.studio import data as D
from ecoaudit.studio.pages import page
from ecoaudit.studio.web import evolve_data, home_data

ROOT = Path(__file__).resolve().parents[2]


def export(out_dir: Path, site: Path) -> list[Path]:
    site.mkdir(parents=True, exist_ok=True)
    links = {"home": "index.html", "report": "report-{code}.html", "evolve": "evolve.html"}
    written = []
    used = set()

    def img_url(name: str) -> str:
        used.add(name)
        return f"evidence/{name}"

    projects = D.list_projects(out_dir)
    for p in projects:
        b = D.report_bundle(out_dir, p["code"], img_url)
        if not b:
            continue
        f = site / f"report-{p['code']}.html"
        f.write_text(page(f"{b['title']} · 环评智核", "report", b, links, "", static=True), encoding="utf-8")
        written.append(f)
    f = site / "index.html"
    f.write_text(page("环评智核 · 核查工作台", "home", home_data(out_dir, "", 21), links, "home", static=True), encoding="utf-8")
    written.append(f)
    ev = evolve_data(out_dir, with_status=False)
    f = site / "evolve.html"
    f.write_text(page("规则进化 · 环评智核", "evolve", ev, links, "evolve", ev.get("kg_version", ""), static=True), encoding="utf-8")
    written.append(f)
    (site / "evidence").mkdir(exist_ok=True)
    for name in sorted(used):
        src = out_dir / "evidence" / name
        if src.is_file() and not src.is_symlink():
            shutil.copy2(src, site / "evidence" / name)
    (site / ".nojekyll").write_text("", encoding="utf-8")
    return written


def main(argv=None):
    ap = argparse.ArgumentParser(description="导出核查工作台静态演示站")
    ap.add_argument("--from", dest="src", default=str(ROOT / "out"), help="核查结果目录（默认 out/）")
    ap.add_argument("--out", default=str(ROOT / "site"), help="输出目录（默认 site/）")
    a = ap.parse_args(argv)
    files = export(Path(a.src), Path(a.out))
    print(f"已导出 {len(files)} 个页面到 {a.out}，双击 {Path(a.out) / 'index.html'} 即可打开。"
          "快照内含原文摘录和证据图，请确认授权后再分享。")


if __name__ == "__main__":
    main()
