"""Verify an existing Nexent park deployment and export a public, unbound template.

The native archive and its raw JSON are private. The public package is built
from allowlisted values only, never by editing the ZIP or redacting a log.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import inspect
import io
import json
from pathlib import Path
import sys
import zipfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from mcp_servers.review_mcp import ReviewTools
from scripts import nexent_kb, phase2_nexent as release, phase2_nexent_spec as spec
from scripts.build_skills import archive

PUBLIC = ROOT / "nexent_config" / "park_release"
PRIVATE = ROOT / "out" / "phase34" / "export"
UNBOUND = "ecoaudit-park-unbound"
MODELS = ["deepseek-flash", "deepseek-v4-pro"]
MCP = {"mcp_server_name": spec.SERVICE, "mcp_url": "http://ecoaudit-review.invalid/sse"}
SEARCH = {"search_mode": "accurate", "rerank": False, "top_k": 3}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def read(path):
    return json.loads(path.read_text("utf8"))


def unpack(blob, names):
    """Never extract an arbitrary file or retain native ZIP metadata."""
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        check(sorted(z.namelist()) == sorted(names), "Unexpected archive entries")
        check(all(i.file_size < 1_000_000 for i in z.infolist()), "Oversized archive member")
        return {n: z.read(n) for n in names}


def source(folder=None):
    if folder is None:
        active = read(release.ACTIVE)
        matches = [p.parent for p in release.WORK.glob("release-*/deployment.json") if read(p) == active]
        check(matches, "No matching native deployment for active.json")
        folder = max(matches, key=lambda p: (p / "deployment.json").stat().st_mtime_ns)
    else:
        active = read(folder / "deployment.json")
    state = active["binding"]
    version = state["roles"][spec.CHIEF]["version"]
    check(version in (10, 11), "Expected a park knowledge release")
    cfg = release.config(
        active["knowledge_id"], release.approved(active["sha256"], active["revision"]),
        routing=version, park_knowledge_id=active["park_knowledge_id"],
    )
    check(release.sha(cfg) == active["team_digest"] and release.sha(state) == active["binding_digest"]
          and active["service"] == spec.SERVICE, "Configuration drift")
    check(read(folder / "before.json") == read(folder / "after.json") == active["protected"],
          "Protected baseline drift")
    blob = (folder / "team.zip").read_bytes()
    check(digest(blob) == active["archive_sha256"], "Native archive changed")
    return version, cfg, state, blob


def mcp_schema(name):
    fn = getattr(ReviewTools, name)
    inputs = {}
    for p in list(inspect.signature(fn).parameters.values())[1:]:
        col = {"type": {"str": "string", "int": "integer"}[p.annotation]}
        if p.default is not inspect.Parameter.empty:
            col["default"] = p.default
        inputs[p.name] = col
    return inputs, inspect.getdoc(fn)


def tool_export(t, kb, inventory, role):
    name = t["name"]
    if name == spec.KB:
        params = t["params"]
        check(role == "eco_review_standard" and t["source"] == "local"
              and t["class_name"] == "KnowledgeBaseSearchTool"
              and all(params[k] == v for k, v in kb.items()), "Knowledge tool drift")
        return dict(name=name, source="local", class_name="KnowledgeBaseSearchTool",
                    description="仅检索目标园区已绑定的原生规范库，使用前须绑定目标索引。",
                    params=dict(SEARCH, index_names=[UNBOUND]))
    check(name in spec.MCP_TOOLS and t["source"] == "mcp" and t["class_name"] == name
          and t["usage"] == spec.SERVICE and t["output_type"] == "object" and not t["params"],
          "MCP tool drift")
    expected, description = mcp_schema(name)
    actual = ast.literal_eval(t["inputs"])
    check({k: {p: v for p, v in item.items() if p != "description"} for k, item in actual.items()} == expected,
          "MCP signature drift")
    inventory.setdefault(name, dict(inputs=expected, description=description, roles=[]))["roles"].append(role)
    return dict(name=name, class_name=name, source="mcp", usage=spec.SERVICE, output_type="object",
                description=description, inputs=json.dumps(expected, ensure_ascii=False), params={})


def skill_export(raw, name, record):
    member = name + "/SKILL.md"
    md = unpack(raw, [member])[member].decode("utf8").replace("\r\n", "\n")
    header, _, text = md.partition("\n---\n")
    safe = {key: record[key] for key in ("name", "description", "tags")}
    check(yaml.safe_load(header) == safe and text.strip() == record["content"], "Skill drift")
    # Rebuild from trusted source, including front matter, without arbitrary ZIP fields or comments.
    heading = yaml.safe_dump(safe, allow_unicode=True, sort_keys=False)
    doc = ("---\n" + heading + "---\n\n" + record["content"] + "\n").encode()
    return archive({member: doc})


def build(version, cfg, state, native, report):
    binding = state["roles"]
    kb = state["kb"]
    check(set(binding) == set(spec.TEAM), "Role set mismatch")
    check(len(kb["index_names"]) == 1 and digest(kb["index_names"][0].encode()) == report["index_sha256"]
          and all(kb[k] == v for k, v in SEARCH.items()), "Unexpected private KB")
    policy = cfg["verified" if version == 11 else "decisions"]
    skills = cfg["new_skills"]
    entries = unpack(native, ["agent.json", *("skills/" + n + ".zip" for n in skills)])
    raw = json.loads(entries["agent.json"])
    ids = {key: value["id"] for key, value in binding.items()}
    check(raw["agent_id"] == ids[spec.CHIEF] and len(set(ids.values())) == len(ids)
          and set(raw["agent_info"]) == set(map(str, ids.values()))
          and raw["mcp_info"] == [dict(mcp_server_name=spec.SERVICE, mcp_url=spec.URL)], "Unexpected team")
    # IDs below are temporary edges inside the import graph, never Nexent database IDs.
    aliases = {key: i for i, key in enumerate([spec.CHIEF, *sorted(set(ids) - {spec.CHIEF})], 1)}
    agents, inventory, packages, skill_list = {}, {}, {}, {}
    for name, alias in aliases.items():
        spec_row = spec.TEAM[name]
        b = binding[name]
        row = raw["agent_info"][str(ids[name])]
        steps = cfg["budget"]["steps"] if name == spec.CHIEF else 4
        children = [k for k in aliases if k != spec.CHIEF] if name == spec.CHIEF else []
        check(b["version"] == version and {0, version} <= set(b["checked_versions"])
              and sorted(b["pins"]) == sorted([[ids[c], version] for c in children])
              and sorted(row["managed_agents"]) == sorted(ids[c] for c in children), "Version pin mismatch")
        check(row["name"] == name and row["agent_id"] == ids[name] and row["prompt"] == policy[name]
              and row["is_main_agent"] is (name == spec.CHIEF) and row["max_steps"] == steps
              and row["display_name"] == spec_row["display_name"] and row["description"] == spec_row["description"]
              and row["enabled"] is True and row["provide_run_summary"] is False
              and row["allow_chat_metadata"] is False and row["enable_protocol_repair_retry"] is True,
              "Role configuration drift")
        check(row["model_names"] == MODELS and len(row["model_ids"]) == len(MODELS)
              and row["model_params_override"] == {
                  str(n): {"extra_params": {"enable_thinking": False}} for n in row["model_ids"]
              }, "Unexpected model binding")
        check(sorted(t["name"] for t in row["tools"]) == sorted(b["tools"]) == sorted(spec_row["tools"])
              and sorted(row["skill_names"]) == sorted(b["skills"]) == sorted(spec_row["skills"]), "Tool/skill drift")
        tools = [tool_export(t, kb, inventory, name) for t in sorted(row["tools"], key=lambda t: t["name"])]
        agents[str(alias)] = dict(
            agent_id=alias, name=name, description=spec_row["description"], display_name=spec_row["display_name"],
            enabled=True, max_steps=steps, provide_run_summary=False, allow_chat_metadata=False,
            enable_protocol_repair_retry=True, prompt=policy[name], model_names=MODELS,
            skill_names=spec_row["skills"], tools=tools, is_main_agent=(name == spec.CHIEF),
            managed_agents=[aliases[c] for c in children],
        )
        for key in spec_row["skills"]:
            member = "skills/" + key + ".zip"
            packages[member] = skill_export(entries[member], key, skills[key])
            skill_list[key] = dict(role=name, description=skills[key]["description"], member=member,
                                   sha256=digest(packages[member]))
    check(set(inventory) == spec.MCP_TOOLS and len(skill_list) == len(skills) == 6, "Incomplete package")
    docs = nexent_kb.corpus(park=True)
    check(report["sources"] == {k: dict(status="COMPLETED", chunks=1, sha256=d["sha256"])
                                for k, d in docs.items()} and report["dimension"] == 2560, "Corpus drift")
    knowledge = dict(
        model="qwen3-vl-embedding", dimension=2560, settings=SEARCH, permission="PRIVATE",
        role="eco_review_standard", tool=spec.KB, files={
            name: dict(sha256=doc["sha256"], source="kb_corpus/" + ("park/" if name in nexent_kb.PARK_QUESTIONS else "") + name)
            for name, doc in docs.items()
        },
    )
    template = encode(dict(agent_id=aliases[spec.CHIEF], agent_info=agents, mcp_info=[MCP]))
    public = {
        "agent.json": template, "team.zip": archive({"agent.json": template, **packages}),
        "skills.json": encode(skill_list), "mcp.json": encode(dict(service=spec.SERVICE, tools=inventory)),
        "knowledge.json": encode(knowledge),
    }
    public["release.json"] = encode(dict(
        nexent="2.8.5", source_version=version, portable_unbound=True, budget=cfg["budget"],
        roles={key: dict(alias=val, source_version=version) for key, val in aliases.items()},
        model_settings={model: dict(extra_params=dict(enable_thinking=False)) for model in MODELS},
        sha256={k: digest(v) for k, v in public.items()},
    ))
    return public, {"agent.json": entries["agent.json"], "team.zip": native}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--release", type=Path, help="verified release directory, default matches active.json")
    cli.add_argument("--kb-report", type=Path, default=ROOT / "docs/phase34-kb.json")
    cli.add_argument("--check", action="store_true", help="compare existing files without writing")
    args = cli.parse_args()
    version, cfg, state, blob = source(args.release)
    public, private = build(version, cfg, state, blob, read(args.kb_report))
    for folder, files in [(PRIVATE, private), (PUBLIC, public)]:
        check(not folder.is_symlink() and folder.resolve() == folder, "Linked export directory")
        for name, data in files.items():
            path = folder / name
            check(not path.is_symlink(), "Linked output file")
            if not args.check:
                folder.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(path.suffix + ".tmp")
                check(not tmp.is_symlink(), "Linked temporary file")
                tmp.write_bytes(data)
                tmp.replace(path)
            check(path.read_bytes() == data, "Export drift")
    print(f"Validated V{version} team, {len(spec.MCP_TOOLS)} MCP tools, {len(cfg['new_skills'])} skills, "
          f"{len(read(args.kb_report)['sources'])} KB notes")


if __name__ == "__main__":
    main()
