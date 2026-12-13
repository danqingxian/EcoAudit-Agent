"""Opt-in few-shot extraction on an existing PRIVATE Nexent v2.8.5 model.

Only use on material cleared for the configured model. No provider credentials,
agent settings or unfiltered runtime logs are returned to the host.
"""
import json
import re
import subprocess

_WORKER = r'''
from database.client import get_db_session
from database.db_models import AgentInfo
from database.model_management_db import get_model_by_model_id
from nexent.core.models import OpenAIModel
from nexent.core.utils.observer import MessageObserver
from management.services.model.names import get_model_name_from_config
import json
with get_db_session() as db:
    agent = db.query(AgentInfo).filter_by(agent_id=request["baseline"],version_no=0,
                                          delete_flag="N", name="ecoaudit_coating_review",
                                          ingroup_permission="PRIVATE").one()
    tenant, selected = agent.tenant_id, agent.model_ids[0]
config = get_model_by_model_id(selected, tenant)
if not config or config["model_type"] != "llm":
    raise ValueError("No selected language model")
options = {"thinking": {"type": "disabled"}} if config.get("model_factory") == "deepseek" else None
model = OpenAIModel(observer=MessageObserver(), model_id=get_model_name_from_config(config),
                    api_base=config["base_url"], api_key=config.get("api_key",""),
                    temperature=0.1, max_output_tokens=4096, stream=False, extra_body=options,
                    model_factory=config.get("model_factory"), ssl_verify=config.get("ssl_verify",True),
                    display_name=config.get("display_name"), timeout_seconds=100)
answer = model([{"role":"system","content":request["system"]},{"role":"user","content":request["user"]}])
print("EXTRACTION_RESULT "+json.dumps(answer.content, ensure_ascii=True))
'''


class NexentExtractor:
    def __init__(self, baseline=3):
        self.baseline = int(baseline)
        self.calls = 0
        self.completed = 0
        tag = subprocess.run(["docker","inspect","--format","{{.Config.Image}}","nexent-runtime"],
                             capture_output=True, timeout=15, check=True).stdout.strip()
        if not tag.endswith(b"nexent:v2.8.5"):
            raise RuntimeError("需要本机 Nexent 2.8.5")

    def chat_json(self, system: str, user: str):
        if len(system)+len(user) > 24000:
            raise ValueError("单次候选片段过长")
        request = dict(baseline=self.baseline, system=system, user=user)
        self.calls += 1
        try:
            p = subprocess.run(["docker","exec","-i","-w","/opt/backend","nexent-runtime","python","-u","-"],
                               input=("request = "+repr(request)+"\n"+_WORKER).encode(), timeout=155,
                               capture_output=True)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Nexent 抽取超时") from exc
        replies = [json.loads(s[len("EXTRACTION_RESULT "):]) for s in p.stdout.decode("utf8","replace").splitlines()
                   if s.startswith("EXTRACTION_RESULT ")]
        if p.returncode or len(replies) != 1:
            raise RuntimeError("Nexent 模型调用未完成")
        answer = re.sub(r"<think>.*?</think>", "", replies[0], flags=re.S)
        match = re.search(r"\{.*\}", answer, re.S)
        result = json.loads(match[0] if match else answer)
        if not isinstance(result,dict) or not isinstance(result.get("candidates"),list):
            raise ValueError("模型未返回候选列表")
        self.completed += 1
        return result
