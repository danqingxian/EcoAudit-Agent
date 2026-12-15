"""Build the portable V11 competition bundle from an immutable public Git tree.

Run with CPython 3.11+ and the project dependencies. No Docker, network, model
request, live deployment directory, private binding or original report is read.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[2]
FROZEN = "9acf8e88ef6c5b9b8df7c869dcc2ead239bd09db"
TITLE = "环评智核_华为ICT大赛初赛提交包"
OUT = ROOT / "out"
DOCS = {"01_开发设计文档": "环评智核开发设计文档", "02_Nexent平台设计说明": "Nexent平台上智能体整体设计思路及详细说明"}
CONFIG, SKILLS, KB, MCP, PROOF = "03_智能体配置", "04_Skills", "05_知识库", "06_MCP服务", "07_示例与评测"
ECO, CROSS = "01_生态环境法规标准与复核通报", "02_跨领域规则泛化验证"
EXTENSIONS = {"gov_budget.txt", "gov_contract.txt", "mfg_purchase.txt"}
PUBLIC = "nexent_config/park_release/"
GUIDE = "README_快速使用指南.md"
SUMS = "SHA256SUMS"
WORKERS = """
    build_skills export_park_release import_nexent nexent_health nexent_extraction
    nexent_kb nexent_kb_worker nexent_pair_worker nexent_team_worker nexent_natural_worker
    park_archive park_learning park_notice park_reader park_replay park_standards park_studio
    park_team_probe phase2_bind phase2_first phase2_nexent phase2_nexent_ask phase2_nexent_spec
    phase2_nexent_worker phase2_replay phase2_semantic validate_real_domains
    verify_layout_release verify_nexent_pair verify_park_cases
""".split()
REPORTS = """
    phase34.md phase34-evidence.json phase34-kb.md phase34-kb.json day9-10-kb.json
    phase34-learning.md phase34-learning-proof.json phase34-notice.md
    phase2-close.md phase2-close-evidence.json phase2-generalization-results.json
""".split()
BAD = re.compile(
    r"(?i)(?:\b[A-Z]:[/\\]+(?!Program Files(?: \(x86\))?[/\\])|"
    r"/(?:home|Users|Volumes)/[^/ \n]+/|file:/+|"
    r"(?:sk-|gh[pousr]_|github_pat_)[a-z0-9_-]{20,}|-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----|"
    r"\bBearer\s+[a-z0-9_.-]{16,}|https?://[^/\s:]+:[^/\s]+@|"
    r"(?:api_key|access_token|password|secret_key)['\x22]?\s*[:=]\s*['\x22][^'\x22\r\n]{12,}['\x22])"
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def dump(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def read_archive(blob):
    with ZipFile(io.BytesIO(blob)) as z:
        names = z.namelist()
        require(len(names) == len(set(names)) and not z.testzip(), "归档重复或损坏")
        require(all(not PurePosixPath(k).is_absolute() and ".." not in k.split("/")
                    and "\\" not in k and ":" not in k for k in names), "归档路径不安全")
        return {k: z.read(k) for k in names if not k.endswith("/")}


def frozen_tree():
    # Git objects avoid Windows checkout newline conversion and untracked local state.
    paths = ["ecoaudit", "domains", "mcp_servers", "examples", "skills", "nexent_config",
             "LICENSE", "requirements.txt", "requirements-ocr.txt", "tests/test_approval.py",
             "tests/test_intake_graph.py", "tests/test_park*.py",
             *("scripts/" + n + ".py" for n in WORKERS), *("docs/" + n for n in REPORTS)]
    result = subprocess.run(["git", "archive", "--format=zip", FROZEN, "--", *paths], cwd=ROOT,
                            stdout=subprocess.PIPE, check=True)
    return read_archive(result.stdout)


def add_team(files, git):
    manifest = json.loads(git[PUBLIC + "release.json"])
    require(manifest["nexent"] == "2.8.5" and manifest["portable_unbound"] is True
            and manifest["source_version"] == 11 and len(manifest["roles"]) == 5
            and all(x["source_version"] == 11 for x in manifest["roles"].values()), "团队版本不符")
    files[f"{CONFIG}/release.json"] = git[PUBLIC + "release.json"]
    require(set(manifest["sha256"]) == {"agent.json", "skills.json", "team.zip", "knowledge.json", "mcp.json"},
            "公开文件清单不符")
    for name, digest in manifest["sha256"].items():
        body = git[PUBLIC + name]
        require(sha(body) == digest, f"{name} 发布摘要不符")
        files[f"{CONFIG}/{name}"] = body

    zipped = read_archive(git[PUBLIC + "team.zip"])
    require(zipped["agent.json"] == git[PUBLIC + "agent.json"], "归档配置与单文件不符")
    agent = json.loads(zipped["agent.json"])
    roles = agent["agent_info"]
    chief = roles[str(agent["agent_id"])]
    require({r["name"] for r in roles.values()} == set(manifest["roles"])
            and chief["name"] == "eco_review_chief"
            and set(chief["managed_agents"]) == {r["agent_id"] for r in roles.values() if r is not chief},
            "五个角色关联不符")
    require(agent["mcp_info"] == [{"mcp_server_name": "ecoaudit_review",
                                   "mcp_url": "http://ecoaudit-review.invalid/sse"}], "出现绑定地址")
    require(not re.search(rb'"(?:author|user_id|model_ids|tenant_id|file_id|api_key|access_token)"\s*:',
                          zipped["agent.json"]), "公开配置含环境标识")
    actual = [t for r in roles.values() for t in r["tools"]]
    tools = json.loads(git[PUBLIC + "mcp.json"])["tools"]
    require(len(tools) == 13 and set(tools) == {t["name"] for t in actual if t["source"] != "local"},
            "MCP 工具集合不符")
    local = [t for t in actual if t["source"] == "local"]
    kb = json.loads(git[PUBLIC + "knowledge.json"])
    require(len(local) == 1 and local[0]["name"] == kb["tool"] == "knowledge_base_search"
            and local[0]["params"] == {**kb["settings"], "index_names": ["ecoaudit-park-unbound"]}
            and kb["dimension"] == 2560 and kb["model"] == "qwen3-vl-embedding", "知识库绑定未脱敏或参数不符")
    skills = json.loads(git[PUBLIC + "skills.json"])
    require(len(skills) == 6 and set(zipped) == {"agent.json", *(info["member"] for info in skills.values())},
            "技能包数目不符")
    require({name: row["name"] for row in roles.values() for name in row["skill_names"]}
            == {k: v["role"] for k, v in skills.items()}, "技能角色不符")
    files[f"{SKILLS}/skills.json"] = git[PUBLIC + "skills.json"]
    for name, row in skills.items():
        payload = zipped[row["member"]]
        require(row["member"] == f"skills/{name}.zip" and sha(payload) == row["sha256"], f"{name} 原包指纹不符")
        content = read_archive(payload)
        key = f"{name}/SKILL.md"
        require(set(content) == {key}, f"{name} 内容异常")
        files[f"{SKILLS}/{name}.zip"] = payload
        files[f"{SKILLS}/{key}"] = content[key]

    index = {}
    require(len(kb["files"]) == 14 and EXTENSIONS <= kb["files"].keys(), "语料未满足 11 + 3")
    for name, row in sorted(kb["files"].items()):
        section = CROSS if name in EXTENSIONS else ECO
        body = git["nexent_config/" + row["source"]]
        require(sha(body) == row["sha256"] and row["source"].endswith("/" + name)
                and b"https://" in body, f"{name} 内容与指纹不符")
        package = f"{KB}/{section}/{name}"
        files[package] = body
        index[name] = dict(package=package, source="nexent_config/" + row["source"], sha256=sha(body))
    files[f"{KB}/语料索引.json"] = dump(index)

# Embedded so the receiving environment can work from the unzipped package alone.
PREPARE = '''"""Verify all published bytes, then restore unmodified V11 runtime paths locally."""
import argparse
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = HERE.parent


def checked(name, root=BASE):
    candidate = root / name
    if not candidate.resolve().is_relative_to(root) or candidate.is_symlink():
        raise ValueError(f"拒绝越界或符号链接 {name}")
    return candidate


def prepare(verify_only=False):
    checked_files = {}
    for line in (BASE / "SHA256SUMS").read_text("utf8").splitlines():
        digest, name = line.split("  ", 1)
        data = checked(name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest or name in checked_files:
            raise ValueError(f"校验未通过 {name}")
        checked_files[name] = data
    print("SHA-256 校验通过", len(checked_files), "项。")
    if verify_only:
        return
    items = {}
    for path, content in checked_files.items():
        if path.startswith("03_智能体配置/"):
            items["nexent_config/park_release/" + Path(path).name] = content
    for k, item in json.loads(checked_files["05_知识库/语料索引.json"]).items():
        data = checked_files[item["package"]]
        if hashlib.sha256(data).hexdigest() != item["sha256"] or Path(item["source"]).name != k:
            raise ValueError("语料摘要不符")
        items[item["source"]] = data
    for path, body in json.loads(checked_files["06_MCP服务/compatibility.json"]).items():
        items[path] = body.encode("utf8")
    items["docs/phase34-kb.json"] = checked_files["07_示例与评测/phase34-kb.json"]
    for path, body in items.items():
        target = checked(path, HERE)
        if target.exists() and target.read_bytes() != body:
            raise ValueError(f"已有不同内容，保留原文件并停止 {path}")
    for path, body in items.items():
        target = checked(path, HERE)
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(body)
    print("已在 06_MCP服务 内还原语料、公开模板与兼容性校验输入。尚未配置或连接 Nexent。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    prepare(parser.parse_args().verify_only)
'''


def add_runtime(files, git):
    base = {"nexent_config/agent.json", "nexent_config/agent_prompt.md"}
    base.update(k for k in git if re.fullmatch(r"skills/[^/]+/SKILL.md", k))
    require(len(base) == 6, "旧版公开基线校验输入不全")
    files[f"{MCP}/compatibility.json"] = dump({name: git[name].decode() for name in base})
    files[f"{MCP}/prepare.py"] = PREPARE.encode()
    for name, data in git.items():
        if (name.startswith(("domains/", "examples/", "ecoaudit/", "mcp_servers/"))
                and PurePosixPath(name).suffix in {".py", ".yaml", ".html", ".css", ".js", ".json"}
                or name.startswith(("scripts/", "tests/")) and name.endswith(".py")
                or name in {"LICENSE", "requirements.txt", "requirements-ocr.txt"}):
            files[f"{MCP}/{name}"] = data
    require(f"{MCP}/mcp_servers/review_mcp.py" in files and f"{MCP}/domains/eco_eia/emission_review.yaml" in files,
            "审核入口或领域配置缺失")


def add_proof(files, git):
    for name in REPORTS:
        data = git["docs/" + name]
        if name.endswith(".md"):
            text = data.decode().replace("../nexent_config/park_release/README.md", "../" + GUIDE)
            text = text.replace("../nexent_config/kb_corpus/park/", f"../{KB}/{ECO}/")
            text = re.sub(r"\]\(\.\./(scripts|tests|ecoaudit)/", f"](../{MCP}/" + r"\1/", text)
            if name == "phase2-close.md":
                text = "> V9 历史测试记录。当前 V11 的知识库与问答结果见[园区实测](phase34.md)。\n\n" + text
            data = text.encode()
        files[f"{PROOF}/{name}"] = data
    evidence = json.loads(files[f"{PROOF}/phase34-evidence.json"])
    require(evidence["team"] == "Nexent 2.8.5 V11" and len(evidence["runs"]) == 11, "缺少 V11 问答证据")
    checks = json.loads(files[f"{PROOF}/phase34-learning-proof.json"])["steps"]
    require([row["knowledge_groups"] for row in checks] == [0, 66, 0, 66], "迁移、回滚证据缺失")


def check_text(name, text):
    account = Path.home().name.casefold()
    private_name = len(account) >= 8 and (account in text.casefold()
                                           or account[:6] + "~1" in text.casefold())
    require(not BAD.search(text) and not private_name, f"疑似私有路径或凭据，请检查 {name}")


def captures():
    directory = Path(__file__).parent
    manifest = json.loads((directory / "screens.json").read_bytes())
    original = {"intake.png", "baiQ.jpg", "historyB.jpg", "priorityB.jpg", "repair.jpg",
                "scanB.jpg", "bulletinB.jpg", "approval5.jpg", "approval.png", "nex.png"}
    # Every native response is paired with a question from the same conversation.
    pairs = {"bai", "history", "priority", "repair", "expand", "learn", "scan"}
    native = {f"native_{key}{suffix}.jpg" for key in pairs for suffix in ("", "_q")}
    images = {}
    for row in manifest:
        for key in ("file", "name"):
            name = row[key]
            require(name == Path(name).name and "/" not in name and "\\" not in name
                    and ":" not in name and name.endswith((".jpg", ".png")), "截图名称异常")
        capture = directory / "screens" / row["file"]
        require(capture.is_file() and not capture.is_symlink(), f"缺少实拍或路径异常 {capture.name}")
        data = capture.read_bytes()
        require(sha(data) == row["sha256"], f"实拍指纹不一致 {capture.name}")
        images[PROOF + "/界面实拍/" + row["name"]] = data
    sources = {row["file"] for row in manifest}
    require(sources == (original | native), "请核对工作台原图与 Nexent 原生会话的问答图对")
    require(len({s.casefold() for s in sources}) == len({s.casefold() for s in images}) == len(manifest),
            "实拍清单有重复的源文件名或提交文件名")
    return images


def check_content(name, raw):
    if name.endswith((".zip", ".docx")):
        for child, content in read_archive(raw).items():
            if name.endswith(".docx"):
                require(not child.startswith(("word/embeddings/", "customXml/itemPropsPrivate"))
                        and not child.endswith((".pdf", ".bin")), f"文档嵌入附件 {child}")
                if not child.endswith((".xml", ".rels")):
                    continue
            check_content(name + "/" + child, content)
        return
    if name.endswith(".pdf"):
        import pypdfium2
        with pypdfium2.PdfDocument(raw) as pdf:
            require(len(pdf) > 0 and pdf.count_attachments() == 0, f"{name} 为空或含附件")
            check_text(name, str(pdf.get_metadata_dict()))
            for page in pdf:
                textpage = page.get_textpage()
                check_text(name, textpage.get_text_bounded())
                textpage.close()
                page.close()
        return
    text = raw.decode("utf-8-sig")
    check_text(name, text)
    if name.endswith(".json"):
        data = json.loads(text)
        check_text(name, str(data))
    if name.endswith(".py"):
        compile(raw, name, "exec")


def gather(preflight=False):
    git = frozen_tree()
    files = {GUIDE: Path(__file__).with_name("guide.md").read_bytes().replace(b"\r\n", b"\n")}
    add_team(files, git)
    add_runtime(files, git)
    add_proof(files, git)
    if not preflight:
        for folder, base in DOCS.items():
            for ext in ("docx", "pdf"):
                filename = base + "." + ext
                src = ROOT / "deliverables" / filename
                require(src.is_file() and not src.is_symlink(), f"缺少定稿 {filename}")
                files[f"{folder}/{filename}"] = src.read_bytes()
    for name, data in files.items():
        require(data or name.endswith("__init__.py"), f"{name} 空文件")
        require(not name.endswith((".pdf", ".docx")) or name.split("/")[0] in DOCS, f"附件越界 {name}")
        check_content(name, data)
    # Only the visually reviewed screenshot allowlist can supply binary images.
    files.update(captures())
    files[SUMS] = "".join(f"{sha(b)}  {name}\n" for name, b in sorted(files.items())).encode()
    return files


def write_files(directory, files):
    for name, data in files.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_bytes() != data:
            target.write_bytes(data)


def smoke(files):
    with tempfile.TemporaryDirectory(prefix="ecoaudit-check-") as work:
        write_files(Path(work), files)
        cwd = Path(work) / MCP
        subprocess.run([sys.executable, "-B", "-X", "utf8", "prepare.py"], cwd=cwd, check=True)
        probe = """from pathlib import Path
import asyncio, json
from mcp_servers.review_mcp import build_server
from scripts.nexent_kb import corpus
from scripts.phase2_nexent import config

service = build_server(Path("out/not-bound.json"))
actual = {t.name for t in asyncio.run(service.list_tools())}
tools = json.loads(Path("nexent_config/park_release/mcp.json").read_bytes())["tools"]
settings = config(1, dict(revision=1, sha256=["1" * 64]), routing=11, park_knowledge_id=2)
if not (actual == set(tools) == set(settings["mcp_tools"]) and len(corpus(park=True)) == 14):
    raise ValueError("离线 MCP 工具或知识库复建不完整")
print("已在隔离副本加载 13 个审核工具与 14 份语料。")
"""
        subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", probe], cwd=cwd, check=True)
        subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "pytest", "-q", "tests",
                        "-p", "no:cacheprovider", "--tb=short"], cwd=cwd, check=True)


def bundle(files):
    mem = io.BytesIO()
    with ZipFile(mem, "w") as z:
        for name, body in sorted(files.items()):
            entry = ZipInfo(TITLE + "/" + name, (2026, 12, 15, 0, 0, 0))
            entry.compress_type = ZIP_DEFLATED
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, body)
    return mem.getvalue()


def check_members(root, files):
    names = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    missing, extra = set(files) - names, names - set(files)
    require(not missing and not extra,
            f"现有目录与本次清单不同（缺 {len(missing)} 项，多 {len(extra)} 项）。"
            "未覆盖旧包。请先将原目录和同名 ZIP 一起备份到独立位置，再重新生成。")


def verify(root, archive, files):
    require(not root.is_symlink() and not archive.is_symlink(), "输出不可使用链接")
    check_members(root, files)
    for name, data in files.items():
        require((root / name).read_bytes() == data, f"{name} 与输入不符")
    packed = read_archive(archive.read_bytes())
    require(packed == {TITLE + "/" + name: data for name, data in files.items()}, "ZIP 内容与清单不符")


def build(files, check):
    root = OUT / TITLE
    target = OUT / (TITLE + ".zip")
    if not check:
        require(not OUT.is_symlink() and not root.is_symlink() and not target.is_symlink(), "输出路径异常")
        OUT.mkdir(exist_ok=True)
        if root.exists() or target.exists():
            require(root.is_dir() and target.is_file() and (root / SUMS).is_file(), "已有未识别的同名目录或归档")
            require(all(not path.is_symlink() and path.resolve().is_relative_to(root.resolve())
                        for path in root.rglob("*")), "提交目录包含链接")
            # Refuse to overwrite a working copy, user additions or a locally rebound template.
            check_members(root, files)
            previous = {name: (root / name).read_bytes() for name in files}
            verify(root, target, previous)
            require(previous[SUMS] == "".join(f"{sha(b)}  {name}\n" for name, b in sorted(previous.items())
                                             if name != SUMS).encode(), "旧提交包不完整")
        blob = bundle(files)
        write_files(root, files)
        target.write_bytes(blob)
    verify(root, target, files)
    print("已核验", len(files), "个文件，ZIP SHA-256", sha(target.read_bytes()))
    print(target.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preflight", action="store_true", help="跳过两份 Word 与 PDF，在临时目录还原并运行随包测试")
    mode.add_argument("--check", action="store_true", help="只读核对成品、归档和定稿文件")
    args = parser.parse_args()
    files = gather(preflight=args.preflight)
    if args.preflight:
        smoke(files)
        print("预检通过，未生成缺少正式文档的提交包。")
    else:
        build(files, args.check)


if __name__ == "__main__":
    main()
