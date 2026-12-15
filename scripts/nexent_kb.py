"""Publish approved EcoAudit text notes or replay retrieval on Nexent 2.8.5."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess


HERE = Path(__file__).resolve().parent
CORPUS = HERE.parent / "nexent_config" / "kb_corpus"
TARGET = "nexent-config"
QUESTIONS = {
    "mee_688.txt": "环评批复后调整废气防治措施，怎样按重大变动清单第8条核对新增排放？",
    "hj_2026.txt": "工业废气吸附法治理工程中，一次性和可再生吸附剂应在何时更换？",
    "hw_2025.txt": "废活性炭都属于危险废物吗，900-039-49 有什么排除和豁免？",
    "gb_37822.txt": "VOCs 无组织排放治理设施的运维台账至少要保存几年？",
    "db33_2146.txt": "浙江省工业涂装厂界的非甲烷总烃浓度限值是多少？",
    "db32_4439.txt": "江苏省工业涂装工序的排放标准是否适用于家具制造厂？",
    "mfg_purchase.txt": "采购到货验收只签收规格和数量，能否证明设备内在质量符合技术协议？",
    "gov_budget.txt": "编制政府决算时，预算法要求把哪些预算数对应列出？",
    "gov_contract.txt": "政府采购合同履约验收与基本建设竣工财务决算分别需要哪些依据？",
}


PARK_QUESTIONS = {
    "gb_27632.txt": "橡胶制品炼胶硫化的非甲烷总烃按表5怎么比较，基准排气量如何折算？",
    "gb_16297.txt": "大气污染物综合排放标准对筛分出口其他颗粒物的浓度和排放速率如何核对？",
    "gb_31572.txt": "按合成树脂工业2024年修改单，塑料制品企业能套用单位产品非甲烷总烃指标吗？",
    "mee_quality.txt": "生态环境部通报的环评文件常态化复核有哪些污染源源强核算质量问题？",
    "wuhan_carbon.txt": "武汉环评复核通报提到单一活性炭吸附的碘值、装填量和更换周期，园区该回查什么？",
}


def corpus(folder=CORPUS, *, park=False):
    documents = {}
    questions = {**QUESTIONS, **PARK_QUESTIONS} if park else QUESTIONS
    for name, question in questions.items():
        base = folder / "park" if name in PARK_QUESTIONS else folder
        path = base / name
        if base.is_symlink() or path.is_symlink() or path.resolve().parent != base.resolve():
            raise ValueError("unexpected corpus link")
        raw = path.read_bytes()
        if not 0 < len(raw) < 8192 or "https://" not in raw.decode("utf-8"):
            raise ValueError("expected a short, sourced UTF-8 public note")
        documents[name] = dict(question=question, body=base64.b64encode(raw).decode("ascii"),
                               sha256=hashlib.sha256(raw).hexdigest())
    return documents


def execute(args):
    tag = subprocess.run(["docker", "inspect", "--format", "{{.Config.Image}}", TARGET],
                         capture_output=True, timeout=20, check=True).stdout.strip()
    if not tag.endswith(b"nexent:v2.8.5"):
        raise RuntimeError("expected nexent:v2.8.5")
    worker = (HERE / "nexent_kb_worker.py").read_text("utf-8")
    source = "payload = " + repr(args) + "\n" + worker
    result = subprocess.run(["docker", "exec", "-i", "-w", "/opt/backend", TARGET, "python", "-u", "-"],
                            input=source.encode(), capture_output=True, timeout=args["timeout"] + 300)
    lines = result.stdout.decode("utf-8", "replace").splitlines()
    reports = [json.loads(x[10:]) for x in lines if x.startswith("KB_RESULT ")]
    if result.returncode or len(reports) != 1:
        code = next((x for x in lines if re.fullmatch("KB_ERROR [a-zA-Z_]{1,64}", x)), "worker_failed")
        raise RuntimeError(code)
    return reports[0]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--publish", action="store_true", help="create or sync the private KB, restore stripped hyphens")
    cli.add_argument("--park", action="store_true", help="separate private park KB, old team KB unchanged")
    cli.add_argument("--baseline", type=int, default=3, help="read-only owner reference")
    cli.add_argument("--model", type=int, default=5, help="tenant's operational embedding model ID")
    cli.add_argument("--mode", choices=["accurate", "semantic", "hybrid", "all"], default="all")
    cli.add_argument("--timeout", type=int, default=240, help="seconds to wait for DataProcess")
    cli.add_argument("--report", type=Path, help="write a redacted machine-readable result")
    args = cli.parse_args()
    if args.timeout < 1 or min(args.model, args.baseline) < 1:
        cli.error("expected positive identifiers and timeout")
    modes = ["accurate", "semantic", "hybrid"] if args.mode == "all" else [args.mode]
    try:
        output = execute(dict(publish=args.publish, baseline=args.baseline, model=args.model, modes=modes,
                              timeout=args.timeout, park=args.park, documents=corpus(park=args.park)))
    except (RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error) if isinstance(error, RuntimeError) else "Docker command failed") from None
    report = output["report"]
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Nexent index_names =", [output["index"]])
    if args.park:
        print("Private park knowledge_id =", output["knowledge_id"])
    print("documents:", len(report["sources"]), "new:", report["submitted"], "dimension:", report["dimension"])
    for mode, row in report["searches"].items():
        print(f'{mode}: top1={row["top1"]}/{row["queries"]}, top3={row["top3"]}/{row["queries"]}')
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
