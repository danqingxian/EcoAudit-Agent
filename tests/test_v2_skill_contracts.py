"""Resolve the calls shown to Nexent against real role permissions and MCP signatures."""
import ast
import base64
import hashlib
import inspect
import re
from urllib.parse import urlsplit

from mcp_servers.v2_tools import V2Tools
from scripts.nexent_kb import CORPUS, corpus
from scripts.nexent_team_spec import TEAM, skill_manifest


def test_role_skill_calls_bind_to_exposed_mcp_parameters():
    manifest = skill_manifest()
    for role in TEAM.values():
        for key in role["skills"]:
            skill = manifest[key]
            # Arguments in the instructions are symbolic, never evaluated.
            examples = re.findall(r"`([a-z][a-z0-9_]*\([^`]*\))`", skill["content"])
            assert examples, key
            for expr in examples:
                call = ast.parse(expr, mode="eval").body
                name = call.func.id
                assert name in role["tools"], (key, name)
                if name.startswith("v2_"):
                    inspect.signature(getattr(V2Tools, name)).bind(
                        None, *call.args, **{kw.arg: kw.value for kw in call.keywords})


def test_deployed_skill_handoffs_have_unique_names():
    manifest = skill_manifest()
    assert len(manifest) == 6
    assert sum(len(role["skills"]) for role in TEAM.values()) == len(manifest)
    for skill in manifest.values():
        references = re.findall(r"`([a-z][a-z0-9]+(?:-[a-z0-9]+)+)`", skill["content"])
        assert set(references) <= manifest.keys()


def test_kb_upload_bytes_retain_authoritative_references():
    documents = corpus()
    assert {p.name for p in CORPUS.glob("*.txt")} == documents.keys()
    for filename, item in documents.items():
        payload = base64.b64decode(item["body"], validate=True)
        assert payload == (CORPUS / filename).read_bytes()
        assert hashlib.sha256(payload).hexdigest() == item["sha256"]
        sources = [urlsplit(link) for link in re.findall(r"https://\S+", payload.decode("utf8"))]
        assert sources and all(s.hostname and s.hostname.endswith(".gov.cn") for s in sources)
