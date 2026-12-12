"""把账图和诊断结果画成 PNG（文档与答辩用；需要 matplotlib、networkx，主流程不依赖）。

python -m ecoaudit.reason.render --report reports/南京_转向器项目报告表.pdf --code NJ2025 --out out/
"""
from __future__ import annotations

import argparse
from pathlib import Path

from ecoaudit.reason.ledger import Ledger


def _font():
    from matplotlib import font_manager, rcParams
    for name in ("Microsoft YaHei", "SimHei", "WenQuanYi Zen Hei", "Noto Sans CJK SC", "PingFang SC"):
        if any(name == f.name for f in font_manager.fontManager.ttflist):
            rcParams["font.family"] = name
            break
    rcParams["axes.unicode_minus"] = False


def _plain(t: str) -> str:
    return t.replace("−", "-").replace("·10⁻⁶", "×1e-6").replace("·10⁻⁹", "×1e-9").replace("⁻", "-")


FAMILY = {"C": "活性炭对账", "V": "VOCs 平衡", "P": "涂料平衡与固废", "PB": "漆料平衡与废过滤棉", "F": "漆料平衡与废过滤棉",
          "PC": "喷塑线活性炭"}


def draw(L: Ledger, result: dict, path: str | Path, title: str = ""):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import networkx as nx
    _font()
    # 诊断结果（跨子账汇总）：每个数量的最高出错概率与推得值
    var_p, bad = {}, set()
    for c in result["clusters"]:
        fixes = {f["component"]: f for d in reversed(c["diagnoses"]) for f in d["fixes"]}
        for fp in c["fault_probability"]:
            f = fixes.get(fp["component"], {})
            if f.get("var") and fp["p"] >= 0.1 and fp["p"] > var_p.get(f["var"], (0,))[0]:
                var_p[f["var"]] = (fp["p"], f)
        bad |= {s_["id"] for s_ in c["symptoms"]}
    dup_vars = {b[4:] for b in bad if b.startswith("dup:")}
    # 按关系族分面板：只画有矛盾的族
    fams: dict[str, list] = {}
    for k in L.constraints.values():
        fams.setdefault(FAMILY.get(k.id.split("_")[0], "其他"), []).append(k)
    fams = {n: ks for n, ks in fams.items() if any(k.id in bad for k in ks) or any(v in dup_vars for k in ks for v in k.vars)}
    n = len(fams)
    cols = min(n, 2)
    rows = (n + cols - 1) // cols
    fig, axes = plt.subplots(rows, cols, figsize=(11 * cols, 9 * rows), squeeze=False)
    for ax in axes.flat:
        ax.axis("off")
    for ax, (name, ks) in zip(axes.flat, fams.items()):
        G = nx.Graph()
        for k in ks:
            G.add_node(("c", k.id))
            for v in k.vars:
                G.add_edge(("c", k.id), ("v", v))
        keep = set()
        for comp in nx.connected_components(G):
            if any((k == "c" and i in bad) or (k == "v" and i in dup_vars) for k, i in comp):
                keep |= comp
        G = G.subgraph(keep).copy()
        pos = nx.kamada_kawai_layout(G)
        pos = nx.spring_layout(G, pos=pos, k=2.5 / max(1, len(G)) ** 0.5, iterations=300, seed=7)
        nx.draw_networkx_edges(G, pos, ax=ax, edge_color="#9aa", width=1.0)
        nsym = 0
        for node, (x, y) in pos.items():
            kind, nid = node
            if kind == "v":
                var = L.vars[nid]
                vals = sorted({str(cl.value) for cl in L.claims.values() if cl.var == nid})
                txt = f"{var.label}\n{' / '.join(vals) if vals else '（推算）'} {var.unit}".strip()
                fc, ec, lw = "#eef4ff", "#5577aa", 0.8
                if nid in dup_vars:
                    ec, lw = "#cc0000", 1.6
                if nid in var_p:
                    p, f = var_p[nid]
                    sug = f.get("suggested_value")
                    txt += f"\n出错概率 {p:.0%}" + (f" → {sug:g}" if isinstance(sug, float) else (f" → {sug}" if sug else ""))
                    fc, ec, lw = (("#ffd6d6", "#cc0000", 1.8) if p >= 0.3 else ("#fff0e0", "#dd8800", 1.4))
                ax.text(x, y, txt, ha="center", va="center", fontsize=8.5,
                        bbox=dict(boxstyle="round,pad=0.35", fc=fc, ec=ec, lw=lw))
            else:
                k = L.constraints[nid]
                isbad = nid in bad
                nsym += isbad
                ax.text(x, y, _plain(k.formula), ha="center", va="center", fontsize=8, style="italic",
                        color="#990000" if isbad else "#225522",
                        bbox=dict(boxstyle="sawtooth,pad=0.3" if isbad else "square,pad=0.25",
                                  fc="#ffecec" if isbad else "#ecf8ec", ec="#cc0000" if isbad else "#55aa55",
                                  lw=1.4 if isbad else 0.6, ls="--" if k.prior > 0 else "-"))
        ks = [k for k in ks if ("c", k.id) in G]
        nd = sum(1 for k in ks for v in set(k.vars) if v in dup_vars)
        ax.set_title(f"{name}：{nsym} 条关系不成立" + (f"，{len({v for k in ks for v in k.vars} & dup_vars)} 个数量前后取值不一致" if nd else ""),
                     fontsize=13)
        ax.margins(0.12)
    if title:
        fig.suptitle(title, fontsize=15)
    fig.text(0.5, 0.008, "蓝框：报告中的数量（多个取值用 / 分隔，红边表示前后不一致）；绿框：成立的守恒关系；红色锯齿框：不成立的关系；虚线框：经验关系（软约束）；"
             "红 / 橙色数量：诊断出的可能出错处，箭头后为按守恒关系推得的应有值", ha="center", fontsize=9, color="#444")
    fig.tight_layout(rect=(0, 0.02, 1, 0.96))
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return str(path)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", required=True)
    ap.add_argument("--code", required=True)
    ap.add_argument("--out", default="out/")
    a = ap.parse_args(argv)
    from ecoaudit.reason.builders import load_ledger
    L = load_ledger(a.report, a.code)
    r = L.diagnose()
    Path(a.out).mkdir(parents=True, exist_ok=True)
    print(draw(L, r, Path(a.out) / f"{a.code}_账图诊断.png", f"{a.code} 污染物账图与根因诊断"))


if __name__ == "__main__":
    main()
