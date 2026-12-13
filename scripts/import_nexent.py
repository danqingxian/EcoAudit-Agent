"""Create a new private Nexent 2.8.5 draft from the local EcoAudit template.

Run interactively with the project's Python. No credential flags, environment
variables, credential files, browser sessions or existing tokens are accepted.
Only the fixed loopback API is contacted. No model runs or publication.
"""
from __future__ import annotations

import getpass
from http.cookiejar import CookieJar
import io
import json
from pathlib import Path
import re
import sys
import warnings
from urllib.error import HTTPError
from urllib.request import (HTTPRedirectHandler, HTTPCookieProcessor, ProxyHandler,
                            Request, build_opener)
from zipfile import ZipFile

if __package__:
    from . import nexent_health
    from .build_skills import build
else:
    import nexent_health
    from build_skills import build


API = "http://127.0.0.1:3000/api"
MCP = "http://host.docker.internal:8900/sse"
RESULT = Path(__file__).resolve().parents[1] / "out" / "nexent-import.json"
POST = {"/user/signin", "/mcp/test-connection", "/mcp/add", "/agent/check_name",
        "/agent/check_skills", "/agent/update", "/agent/search_info", "/skills"}
GET = {"/tool/list", "/tool/scan_tool"}


class Stop(Exception):
    """Only fixed, non-sensitive status codes are safe for the report."""


def require(ok, code):
    if not ok:
        raise Stop(code)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise Stop("redirect_blocked")


class LocalSession:
    def __init__(self):
        self.jar = CookieJar()
        self.opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPCookieProcessor(self.jar))
        self.attempted = False

    def request(self, path, payload=None):
        if payload is None:
            require(path in GET or re.fullmatch(r"/skills/instance/list\?agent_id=[1-9]\d*&version_no=0", path),
                    "invalid_endpoint")
        else:
            require(path in POST, "invalid_endpoint")
        if path == "/user/signin":
            require(not self.attempted, "duplicate_signin")
            self.attempted = True
        if path == "/agent/update":
            require("agent_id" not in payload and payload.get("version_no") == 0
                    and payload.get("ingroup_permission") == "PRIVATE", "draft_only")
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
        request = Request(API + path, data=data, headers={"Content-Type": "application/json",
                                                         "Accept": "application/json"})
        try:
            with self.opener.open(request, timeout=90) as response:
                require(response.geturl() == API + path and response.status in (200, 201),
                        "unexpected_response")
                if path == "/user/signin":
                    require(any(c.name == "nexent_access_token" for c in self.jar), "no_session")
                    return
                return json.load(response)
        except HTTPError as exc:
            exc.close()
            raise Stop(f"http_{int(exc.code)}") from None

    def signin(self):
        require(sys.stdin.isatty() and sys.stderr.isatty(), "interactive_terminal_required")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            email = getpass.getpass("本机 Nexent 已有账号邮箱（隐藏输入） ").strip()
            require("@" in email, "invalid_email")
            password = getpass.getpass("密码（隐藏输入，仅登录一次） ")
            require(password, "empty_password")
            self.request("/user/signin", {"email": email, "password": password})


def template():
    # Reuse the exact same validated files as the offline delivery package.
    with ZipFile(io.BytesIO(build(MCP)["EcoAudit-Agent.zip"])) as archive:
        bundle = json.loads(archive.read("agent.json"))
        agent = bundle["agent_info"][str(bundle["agent_id"])]
        require(agent["name"] == "ecoaudit_agent" and len(agent["tools"]) == 23
                and all(t["usage"] == "ecoaudit" for t in agent["tools"]), "unexpected_template")
        skills = {}
        for name in agent["skill_names"]:
            with ZipFile(io.BytesIO(archive.read(f"skills/{name}.zip"))) as nested:
                text = nested.read(f"{name}/SKILL.md").decode("utf-8")
            # The four repository files use a single-line description and a simple tags list.
            header, content = text.split("\n---\n", 1)
            lines = header.splitlines()
            require(lines[3] == "tags:" and all(s.startswith("  - ") for s in lines[4:]) and content.strip(),
                    "unexpected_skill_metadata")
            skills[name] = dict(name=name, description=lines[2].removeprefix("description: ").strip(),
                                tags=[s[4:].strip() for s in lines[4:]], content=content.strip(),
                                source="custom", ingroup_permission="PRIVATE")
    return agent, skills


def valid_id(value):
    require(type(value) is int and value > 0, "invalid_resource_id")
    return value


def tool_ids(rows, names):
    require(isinstance(rows, list), "invalid_catalog")
    found = {}
    for item in rows:
        name = item["name"]
        if name not in names:
            continue
        require(name not in found and item.get("usage") == "ecoaudit" and item.get("source") == "mcp"
                and item.get("is_available") is True, "ambiguous_or_unavailable_tools")
        found[name] = valid_id(item["tool_id"])
    require(found.keys() == names and len(set(found.values())) == len(names), "missing_tools")
    return found


def create_draft(api, report, agent, skills):
    names = {t["name"] for t in agent["tools"]}
    report["step"] = "conflict_check"
    check = api("/agent/check_name", {"items": [{"name": agent["name"], "display_name": agent["display_name"]}]})
    require(len(check) == 1 and check[0]["name_conflict"] is False and
            check[0]["display_name_conflict"] is False, "agent_exists")
    require(api("/agent/check_skills", {"skill_names": list(skills)})["skill_conflicts"] == [], "skill_exists")
    catalog = api("/tool/list")
    require(isinstance(catalog, list) and not any(row.get("usage") == "ecoaudit" or row["name"] in names
                                                 for row in catalog), "tool_or_service_exists")
    report["step"] = "mcp_test"
    require(api("/mcp/test-connection", {"server_url": MCP}).get("success") is True, "mcp_unreachable")
    # /mcp/list may include secrets. Use create-only /mcp/add (409 on an existing name).
    report["step"] = "mcp_add"
    require(api("/mcp/add", dict(name="ecoaudit", server_url=MCP, enabled=True, source="local",
                                 group_ids="", ingroup_permission="PRIVATE")).get("status") == "success",
            "mcp_add_failed")
    report["mcp_created"] = True
    report["step"] = "tool_discovery"
    require(api("/tool/scan_tool").get("status") == "success", "scan_failed")
    tools = tool_ids(api("/tool/list"), names)
    report["step"] = "skill_creation"
    created = {}
    for name, skill in skills.items():
        result = api("/skills", skill)
        require(result["name"] == name and result.get("ingroup_permission") == "PRIVATE"
                and result.get("content") == skill["content"], "skill_mismatch")
        created[name] = valid_id(result["skill_id"])
        report["skills_created"] = len(created)
    require(len(set(created.values())) == 4, "skill_id_mismatch")

    # In 2.8.5 /agent/import attempts to publish V1 before skill binding. The
    # editor's /agent/update creates a draft when agent_id is completely absent.
    report["step"] = "draft_creation"
    fields = ("name", "display_name", "description", "max_steps", "is_main_agent", "prompt",
              "enabled", "provide_run_summary", "allow_chat_metadata", "enable_protocol_repair_retry",
              "greeting_message", "example_questions")
    draft = {key: agent[key] for key in fields}
    draft.update(ingroup_permission="PRIVATE", version_no=0, enabled_tool_ids=sorted(tools.values()),
                 enabled_skill_ids=sorted(created.values()))
    agent_id = valid_id(api("/agent/update", draft)["agent_id"])
    report["draft_created"] = True
    report["step"] = "readback"
    saved = api("/agent/search_info", {"agent_id": agent_id, "version_no": 0})
    require(saved["agent_id"] == agent_id and saved["name"] == agent["name"]
            and saved["version_no"] == 0 and saved["prompt"] == agent["prompt"]
            and saved.get("ingroup_permission") == "PRIVATE" and saved.get("current_version_no") is None,
            "draft_mismatch")
    bound = saved["tools"]
    require(len(bound) == len(names) and tool_ids(bound, names) == tools, "tool_binding_mismatch")
    instances = api(f"/skills/instance/list?agent_id={agent_id}&version_no=0")["instances"]
    require(len(instances) == 4 and {s["skill_name"]: s["skill_id"] for s in instances
                                     if s["enabled"] is True} == created, "skill_binding_mismatch")
    report.update(status="verified", step="done", verified_tools=len(tools), verified_skills=len(created))


def main():
    report = dict(status="stopped", step="startup", mcp_created=False, skills_created=0, draft_created=False)
    client = LocalSession()
    try:
        require(len(sys.argv) == 1, "no_arguments_allowed")
        RESULT.parent.mkdir(exist_ok=True)
        agent, skills = template()
        report["step"] = "mount_check"
        report["file_mounts"] = nexent_health.check_file_mounts(nexent_health.get_status())
        require("missing_or_empty" not in report["file_mounts"].values(), "mount_missing_or_empty")
        print("仅连接本机 Nexent，新增 ecoaudit 服务、四个技能与私有草稿。已有同名配置时停止。")
        report["step"] = "login"
        client.signin()
        create_draft(client.request, report, agent, skills)
    except Stop as exc:
        report["reason"] = str(exc)
        notices = {
            "mount_missing_or_empty": "Nexent 挂载文件缺失或为空。请核对 Docker Desktop 的 WSL 挂载和原数据库目录后再登录导入。",
            "agent_exists": "同名智能体已存在。打开现有草稿，核查 23 个工具和四个技能的绑定。",
            "skill_exists": "已有同名技能。请对照仓库的技能文件，确认版本后从平台手工绑定。",
            "tool_or_service_exists": "发现同名服务或工具。请在平台确认服务地址，刷新工具清单后手工绑定。",
            "mcp_unreachable": "本机平台未能连接 MCP。请检查容器访问路径以及服务是否仍在运行。",
            "missing_tools": "尚未发现全部工具。请确认服务已启用，并刷新平台工具列表。",
            "http_401": "本机登录验证未通过，请在 Nexent 页面确认账号状态。",
            "http_409": "平台已有同名资源，已保留原有配置。请按 docs/Nexent.md 检查绑定。",
        }
        if str(exc) in notices:
            report["message"] = notices[str(exc)]
            print(report["message"])
    except (KeyboardInterrupt, EOFError):
        report["reason"] = "cancelled"
    except getpass.GetPassWarning:
        report["reason"] = "hidden_input_required"
    except Exception:
        report["reason"] = "network_or_schema_error"
    finally:
        client.jar.clear()
    print(json.dumps(report, ensure_ascii=False))
    RESULT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if report["status"] == "verified":
        print("私有草稿核验完成。请在 Nexent 选择模型后使用调试对话。")
        return 0
    print("已停止。若已创建部分内容，请在界面查看进度。未自动覆盖、删除或发布。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
