"""大模型客户端：OpenAI 兼容的 Chat Completions 接口（DeepSeek、硅基流动、华为云 MaaS 等均可）。

配置（任选其一，环境变量优先）：
  环境变量  ECOAUDIT_LLM_BASE_URL  例：https://api.deepseek.com
            ECOAUDIT_LLM_API_KEY   你的密钥
            ECOAUDIT_LLM_MODEL     与 Nexent 中填写的模型名称一致
  配置文件  项目根目录 llm_config.json（参照 llm_config.example.json；已列入 .gitignore，不要提交）

大模型在本系统里只做两件事：①从原文中抽取参数（必须给出 Asset_ID，系统逐字核对）；②根据通报提出候选规则。
所有计算、判定仍由确定性工具完成；未配置大模型时系统照常运行（规则抽取 + 模板假设）。
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class LLMClient:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: int = 120, json_mode: bool = True):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.json_mode = json_mode
        self.calls = 0

    @classmethod
    def from_env(cls) -> "LLMClient | None":
        cfg = {}
        p = Path(os.environ.get("ECOAUDIT_LLM_CONFIG", ROOT / "llm_config.json"))
        if p.exists():
            cfg = json.loads(p.read_text(encoding="utf-8"))
        base = os.environ.get("ECOAUDIT_LLM_BASE_URL", cfg.get("base_url"))
        key = os.environ.get("ECOAUDIT_LLM_API_KEY", cfg.get("api_key"))
        model = os.environ.get("ECOAUDIT_LLM_MODEL", cfg.get("model"))
        if not (base and key and model):
            return None
        return cls(base, key, model, int(cfg.get("timeout", 120)), bool(cfg.get("json_mode", True)))

    def _url(self) -> str:
        # 兼容 “https://api.deepseek.com”、“…/v1” 两种写法
        return self.base_url + "/chat/completions"

    def chat(self, system: str, user: str, temperature: float = 0.0) -> str:
        body = {"model": self.model, "temperature": temperature,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        req = urllib.request.Request(self._url(), data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Bearer {self.api_key}"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        self.calls += 1
        return data["choices"][0]["message"]["content"]

    def chat_json(self, system: str, user: str) -> object:
        txt = self.chat(system, user)
        m = re.search(r"```(?:json)?\s*(.*?)```", txt, re.S)   # 个别模型会包代码块
        return json.loads(m.group(1) if m else txt)


def get_llm(enabled: bool | None = None) -> LLMClient | None:
    """enabled=None 时按 ECOAUDIT_USE_LLM 环境变量决定（默认关闭）。"""
    if enabled is False:
        return None
    if enabled is None and os.environ.get("ECOAUDIT_USE_LLM", "0") != "1":
        return None
    return LLMClient.from_env()
