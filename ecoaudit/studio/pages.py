"""页面外壳：顶栏 + 内嵌数据 + 内联 CSS/JS（不依赖任何外网 CDN，评委离线也能打开）。"""
from __future__ import annotations

import html
import json
from pathlib import Path

STATIC = Path(__file__).resolve().parent / "static"


def css() -> str:
    return (STATIC / "studio.css").read_text(encoding="utf-8")


def js() -> str:
    return (STATIC / "studio.js").read_text(encoding="utf-8")


def topbar(links: dict, active: str, kg_version: str = "", static: bool = False) -> str:
    items = [("home", "报告", links.get("home")), ("lifecycle", "四阶段账本", links.get("lifecycle")),
             ("sandbox", "修复沙盘", links.get("sandbox")),
             ("effort", "建图计时", links.get("effort")),
             ("evolve", "规则验证", links.get("evolve")), ("approve", "审批记录", links.get("approve"))]
    nav = "".join(f'<a href="{html.escape(u)}" class="{"on" if k == active else ""}">{t}</a>' for k, t, u in items if u)
    right = []
    if kg_version:
        right.append(f'<span class="chip"><i class="dot"></i>知识库 {html.escape(kg_version)}</span>')
    if links.get("upload"):
        right.append(f'<a class="btn pri" href="{html.escape(links["upload"])}" aria-label="上传报告">＋<span> 上传报告</span></a>')
    banner = ('<div class="banner"><div class="wrap">离线快照 · 仅展示导出时的结果。请在本地服务中上传报告、查看最新审批记录。</div></div>') if static else ""
    return (f'<header class="top"><div class="wrap"><a class="brand" href="{html.escape(links.get("home", "/"))}">'
            f'<span class="seal">核</span>环评智核<small>核查工作台</small></a><nav class="nav">{nav}</nav>'
            f'<div class="topr">{"".join(right)}</div></div></header>{banner}')


def page(title: str, page_id: str, data, links: dict, active: str = "", kg_version: str = "", static: bool = False,
         search: str = "") -> str:
    payload = json.dumps({"page": page_id, "data": data, "links": links, "static": static}, ensure_ascii=False, default=str)
    payload = payload.replace("<", "\\u003c")
    extra = ""
    if page_id == "report" and not static and links.get("manualApi"):
        extra = ("<style>" + (STATIC / "manual.css").read_text(encoding="utf-8") + "</style>"
                 "<script>" + (STATIC / "manual.js").read_text(encoding="utf-8") + "</script>")
    desc = search or "工业涂装环评送审前复核。对照报告原文和计算过程，核实疑点，导出复核记录。"
    return ("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)}</title><meta name='description' content='{html.escape(desc)}'>"
            "<link rel='icon' href=\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect x='3' y='3' width='26' height='26' rx='5' fill='white' stroke='%23c1121f' stroke-width='3'/%3E%3Ctext x='16' y='22' font-size='16' text-anchor='middle' fill='%23c1121f' font-weight='700'%3E核%3C/text%3E%3C/svg%3E\">"
            f"<style>{css()}</style></head><body>{topbar(links, active, kg_version, static)}"
            f"<main id='app'><div class='wrap empty'>正在加载…</div></main>"
            "<footer class='foot'><div class='wrap'><span>环评智核 EcoAudit-Agent · 基于华为 ModelEngine Nexent</span>"
            "<span>核查结果仅供辅助复核，送审前请由专业人员确认。</span></div></footer>"
            f"<script>window.EA={payload};</script>{extra}<script>{js()}</script></body></html>")
