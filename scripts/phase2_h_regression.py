"""Post-exposure checks of the eleven H reports. No first-shot files are written.

Run from the repository root with the local vault, frozen OCR indexes and Git
history available. Only aggregate results and pseudonymous IDs leave the vault.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unicodedata
import zipfile

if __package__:
    from .holdout_freeze import OUT, REPO, VAULT, REV, check_sources, sha
    from .holdout_identity_regression import FIRST_SHA
    from .phase2_first import BASE
else:
    from holdout_freeze import OUT, REPO, VAULT, REV, check_sources, sha
    from holdout_identity_regression import FIRST_SHA
    from phase2_first import BASE

REG = OUT / "regression"
REPORT = REPO / "docs" / "phase2-h-regression.json"
UNITS = dict(fill_kg="kg", times_per_year="次/年", cycle_days="天", annual_kg="kg/年", waste_kg_y="kg/年")

# Reviewed names are stored as digests, not supplied to either reader. Compare
# company and title jointly, allowing only a redundant company prefix in a title.
NAMES = {
    "H1A": "6e5fcbdb50ab4c788791b151bbce12741538a5863ae0eadbff1325db6a348d58",
    "H1B": "47a5e4fb5d44d4eb9c82c90ad3876f23c1419836e8cd2a7f7da9ae360f3d3dc5",
    "H2": "3eb3968438d518d106c8ca9f91217b8b243d6ac4fbc89f421b6da9e5d1143c04",
    "H3": "799188842e771bfe99235162528896705ca7dc108d376a97c7c268fb9d1b99ae",
    "H4": "50a8845c112990224a37f601c89d698c3eb082e7636b25ae50d6ab5c42b9ce1c",
    "H5": "9c300bd8834a837768d3d6859e4d727f5e5c433722c83c6f48dc6ba224bdb636",
    "H6": "dbb2eb5e17c78224aab017aae97638f2938926894d8b3babb531d426dc60b9ee",
    "H7": "1a071c07d9ff01ab213817615676f7811a4be199c1c604726453ef2d71cb4e33",
}
YEARS = dict(H1A=2026, H1B=2024, H2B=2017, H3A=2022, H3B=2022, H4A=2026,
             H4B=2026, H5A=2025, H6A=2024, H7A=2023)
PHASES = dict(H2B="第二阶段", H5A="二期")


def fingerprint(company, title):
    def norm(s):
        return unicodedata.normalize("NFKC", s).casefold().replace(" ", "")
    value = norm(company) + "|" + norm(title).removeprefix(norm(company))
    return hashlib.sha256(value.encode()).hexdigest()


# Post-opening reference. Physical page, asset suffix and value must agree.
# Alternatives are repeated mentions of the same quantity, not extra points.
# The same frequency in three separate columns needs three different cells.
REFERENCES = {
    "H1A": [("waste_kg_y", 69600, ("187_TXT_L011", "189_TBLp189-1_R18C6", "191_TBL4.4-16_R10C4"))],
    "H1B": [("waste_kg_y", 16000, ("054_TBL4.1-8_R16C5",))],
    "H4A": [("waste_kg_y", 500, ("026_TBLp26-1_R04C4",))],
    "H5A": [("annual_kg", 4400, ("055_TXT_L021",)),
            ("times_per_year", 4, ("055_TXT_L032",)),
            ("waste_kg_y", 5290, ("055_TXT_L032", "056_TBL4-21_R05C4"))],
    "H6A": [("fill_kg", 800, ("065_TXT_L027",)),
            ("fill_kg", 1600, ("065_TBL4-9_R16", "065_TBL4-9_R16C3", "066_TXT_L012", "086_TXT_L021")),
            ("cycle_days", 90, ("066_TXT_L013", "086_TXT_L022")),
            ("times_per_year", 4, ("065_TBL4-9_R14C3", "066_TXT_L015", "086_TXT_L024")),
            ("waste_kg_y", 6900, ("066_TXT_L016", "086_TXT_L025")),
            ("fill_kg", 60, ("069_TXT_L003", "069_TXT_L011")),
            ("times_per_year", 4, ("069_TXT_L001", "069_TXT_L006", "069_TBL4-12_R15C1")),
            ("waste_kg_y", 240, ("069_TXT_L007", "086_TXT_L026")),
            ("waste_kg_y", 7140, ("086_TXT_L026", "090_TBL4-33_R02C5"))],
    "H7A": [("fill_kg", 1500, ("055_TXT_L025",)),
            ("fill_kg", 3000, ("055_TXT_L026",)),
            ("times_per_year", 4, ("055_TXT_L026",)),
            ("annual_kg", 12000, ("055_TXT_L026",)),
            ("waste_kg_y", 13460, ("055_TXT_L027", "056_TBL4-13_R06C4", "066_TBLp66-1_R12C6"))],
}
for col, (load, freq) in enumerate(((600, 21), (2080, 15), (1040, 18), (520, 8),
                                    (2150, 1), (3130, 1), (1040, 1)), 3):
    REFERENCES["H1A"].extend([("fill_kg", load, (f"308_TBL7.2-6_R05C{col}",)),
                              ("times_per_year", freq, (f"308_TBL7.2-6_R06C{col}",))])


def grounded(idx, fact, reference):
    field, value, anchors = reference
    if (fact.get("field") != field or fact.get("unit") != UNITS[field] or fact.get("value") != value
            or not fact.get("ids") or not all(idx.exists(k) for k in fact["ids"])):
        return False
    for suffix in anchors:
        aid = idx.project_code + "_P" + suffix
        if aid in fact["ids"] and idx.get(aid).page == fact["page"]:
            return True
    return False


def score(idx, facts):
    refs = REFERENCES.get(idx.project_code, [])
    missed = [num for num, ref in enumerate(refs, 1) if not any(grounded(idx, f, ref) for f in facts)]
    return dict(hits=len(refs)-len(missed), missed=missed)


def checked_inputs():
    from ecoaudit.parser.assets import AssetIndex
    first = OUT / "holdout_first_shot.json"
    if sha(first) != FIRST_SHA:
        raise ValueError("首次盲测记录有变动")
    frozen = json.loads(first.read_text("utf8"))
    files = check_sources(VAULT)
    if frozen["revision"] != REV or frozen["files"] != files:
        raise ValueError("原件或首次基线有变动")
    indexes = {}
    for code, info in files.items():
        path = REG / (code + "_assets.json")
        before = frozen["results"][code[:2]]["documents"][code]
        if sha(path) != before["index_sha256"]:
            raise ValueError("索引版本不一致 " + code)
        idx = AssetIndex.from_json(path)
        if idx.project_code != code or idx.source_sha256 != info["sha256"]:
            raise ValueError("原件与索引不匹配 " + code)
        indexes[code] = idx
    return indexes, frozen


def measure_baseline():
    """Use a separate interpreter and the exact pre-phase-2 Git source."""
    archive = subprocess.check_output(["git", "archive", "--format=zip", BASE, "ecoaudit", "domains"],
                                      cwd=REPO)
    with tempfile.TemporaryDirectory() as directory:
        with zipfile.ZipFile(io.BytesIO(archive)) as snapshot:
            snapshot.extractall(directory)
        cmd = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "--old", directory]
        return json.loads(subprocess.check_output(cmd, cwd=REPO))


def old_result():
    from ecoaudit.reason.lifecycle import infer_stage, parse_lifecycle
    indices, _ = checked_inputs()
    out = {}
    for code, idx in indices.items():
        stage = infer_stage(idx)
        facts = parse_lifecycle([(stage, idx)])["observations"]
        out[code] = dict(stage=stage, **score(idx, facts))
    return out


def written_review(indices, groups):
    """Deliberately exclude these statements from both inventory and carbon scores."""
    expected = {
        "H2": (2, 6, {"第二阶段 · 发动机测试间": (2, "间"), "第二阶段 · 发电机测试间": (1, "间")}),
        "H3": (4, 2, {
            "减少项 · 辊式连续运送输送机": (1, "台"), "减少项 · CO2电焊机": (1, "台"),
            "减少项 · 空气压缩机（型号:SMS75UD-58）": (2, "台"), "减少项 · 刻印机": (1, "台"),
            "新增项 · 空气压缩机（型号:GA90VSD）": (1, "台"), "新增项 · 除尘器": (1, "台"),
            "新增项 · 油雾净化器": (1, "台"), "新增项 · 悬吊臂": (1, "套"),
            "新增项 · 机器人": (1, "台"), "新增项 · 真空干燥机": (1, "台"),
        }),
    }
    result = {}
    for key, (lp, rp, targets) in expected.items():
        left, right = indices[key+"A"], indices[key+"B"]
        rows = next((p["written_changes"] for p in groups if set(p["codes"]) == {key+"A", key+"B"}), [])
        hits = set()
        for row in rows:
            if row["name"] not in targets:
                continue
            n, unit = targets[row["name"]]
            if row["unit"] != unit or not row["before"] == row["after"] == n:
                continue
            if all(ids and all(idx.exists(i) and idx.get(i).page == page for i in ids)
                   for idx, page, ids in ((left, lp, row["left_ids"]), (right, rp, row["right_ids"]))):
                hits.add(row["name"])
        result[key] = dict(reference=len(targets), returned=len(rows), correct=len(hits),
                           pages=[lp, rp], missed=[n for n in targets if n not in hits])
    return result


def replay():
    from ecoaudit.intake import analyse, review
    indices, first = checked_inputs()
    old = measure_baseline()
    docs = {code: analyse(index) for code, index in indices.items()}
    groups, refused = review(list(docs.values()), indices.__getitem__)
    rows = {}
    for code, doc in docs.items():
        previous = first["results"][code[:2]]["documents"][code]
        current = score(indices[code], doc["facts"])
        rows[code] = dict(stage=doc["stage"], first_stage=previous["inferred"], before_stage=old[code]["stage"],
                          expected_stage=previous["stage"],
                          identity_match=fingerprint(doc["company"], doc["project"]) == NAMES.get(code, NAMES.get(code[:2])),
                          phase=doc["phase"], year=doc["year"], reference_count=len(REFERENCES.get(code, [])),
                          before=old[code]["hits"], after=current["hits"], missed=current["missed"],
                          review_only=[a["role"] for a in doc["candidates"]])
    totals = dict(documents=len(rows), groups=len(groups), refused_pairs=len(refused),
                  joint_identity=sum(r["identity_match"] for r in rows.values()),
                  dates=sum(rows[k]["year"] == v for k, v in YEARS.items()), date_targets=len(YEARS),
                  phase=sum(rows[k]["phase"] == v for k, v in PHASES.items()), phase_targets=len(PHASES),
                  first_stage=sum(r["first_stage"] == r["expected_stage"] for r in rows.values()),
                  before_stage=sum(r["before_stage"] == r["expected_stage"] for r in rows.values()),
                  after_stage=sum(r["stage"] == r["expected_stage"] for r in rows.values()),
                  **{k: sum(r[k] for r in rows.values()) for k in ("reference_count", "before", "after")})
    return dict(experiment="已开箱旧组回归，非首次泛化成绩", first_record_sha256=FIRST_SHA,
                first_revision=REV, baseline_revision=BASE, totals=totals, documents=rows,
                grouping=[dict(codes=p["codes"], equipment_rows=len(p["equipment"])) for p in groups],
                written_comparisons=written_review(indices, groups),
                method=[
                    "逐一核对 11 份原件、首次记录和首次 OCR 索引 SHA-256。同一缓存分别交给旧版和当前程序。未重跑 OCR。",
                    "企业全称和工程题名联合比对。日期仅计明确署年或验收日期，分期仅计两个明确标注。首次阶段沿用封存记录。",
                    "按人工读页选定的正例核对字段、归一单位、数值、物理页与原件资产锚点，跨页续表按数值页。同一记录复述只计一次。",
                    "有季度周期时按全年连续运行折算次数。未标注的表项不计，不统计总体精确率、设施配对或工程能力达标率。",
                    "书面分期和设备增减另按名称、方向、型号、两侧数量、单位与页码核对，不计入设备存量行或活性炭字段。",
                ],
                review_notes={
                    "H1": "两个不同项目。环评第 308 页按 7 个工序列核对。验收第 48 页体积不换算质量，第 54 页产废周期不当作换炭周期。",
                    "H2": "补充分析第 2 页与验收第 6 页有分期测试间数量。全厂规模不可与第二阶段作差。补充分析引用的历史验收年不作编制年。",
                    "H3": "第 4 页与第 2 页的设备增减不作存量。电焊机在扫描件识别为 C02，验收意见的 CO 与下标 2 分行，原页复核可辨，自动对照仍未匹配。",
                    "H4": "两份均为验收材料。报告第 25 页列单位，第 26 页列废炭数量。不能推为两阶段变化。",
                    "H5": "第 1 页 OCR 误作一期，第 11 页项目名称栏和第 18 页正文为二期。第 55 页用炭与废炭分列。",
                    "H6": "第 65–66、69、86 页区分注塑、危废暂存和全厂合计。第 42 页为改造前工程。",
                    "H7": "第 55 页一级和二级分别保留。二级是否为整套仍需补证。第 33、66 页不得以旧工程或混列值覆盖本项目。",
                })


if __name__ == "__main__":
    if sys.argv[1:2] == ["--old"]:
        sys.path.insert(0, sys.argv[2])
        print(json.dumps(old_result(), allow_nan=False))
    else:
        result = replay()
        REPORT.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                          encoding="utf8")
        print(json.dumps(result["totals"]))
