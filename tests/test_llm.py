"""大模型接入测试：用本地模拟的 OpenAI 兼容接口（不需要真实密钥）。
验证：①请求格式（/chat/completions、Bearer、json_object）②抽取结果的 Asset_ID/数字核对能拦截编造 ③双路合并 ④大模型规则假设进入验证。"""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path

import pytest

from ecoaudit.llm import LLMClient
from ecoaudit.extract.carbon import extract_carbon_params, llm_extract_carbon, merge_dual
from ecoaudit.parser.assets import build_index

PDF = Path(os.getenv("NJ_PDF", Path(__file__).parent.parent / "reports" / "南京_转向器项目报告表.pdf"))
SEEN = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        user = body["messages"][-1]["content"]
        if "通报" in user:
            out = {"rules": [
                {"statement": "工序含表调 → 应评价 TP", "scope": {"process_any": ["表调", "磷化"]},
                 "require_any": ["总磷", "TP", "磷酸盐"], "needs": ["process"], "chain": "重复"},
                {"statement": "使用表调剂且有表调废水 → 废水因子应含总磷", "scope": {"process_any": ["表调废水"]},
                 "require_any": ["总磷", "TP"], "needs": ["process"], "chain": "表调剂→表调废水→TP"},
                {"statement": "格式错误的规则", "scope": {}, "require_any": [], "needs": ["x"]}]}
        else:
            items = []
            for aid, txt in re.findall(r"^\[(\S+)\] (.*)$", user, re.M):
                if "一次装填量" in txt:
                    items.append({"param": "m_fill_kg", "value": 300, "asset_id": aid, "snippet": txt})
                    items.append({"param": "m_fill_kg", "value": 500, "asset_id": aid, "snippet": "改写的数字"})
                if "活性炭的用量" in txt:
                    items.append({"param": "m_fill_kg", "value": 1080, "asset_id": aid, "snippet": txt})
                if "活性炭种类" in txt:
                    items.append({"param": "carbon_type", "value": "蜂窝活性炭", "asset_id": aid, "snippet": txt})
            items.append({"param": "m_fill_kg", "value": 999, "asset_id": "NJ2025_P999_TXT_L001", "snippet": "编造"})
            out = {"items": items}
        data = json.dumps({"choices": [{"message": {"content": json.dumps(out, ensure_ascii=False)}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture(scope="module")
def llm():
    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield LLMClient(f"http://127.0.0.1:{srv.server_port}", "sk-test", "deepseek-test")
    srv.shutdown()


def test_request_format(llm):
    llm.chat_json("s", "u")
    r = SEEN[-1]
    assert r["path"] == "/chat/completions" and r["auth"] == "Bearer sk-test"
    assert r["body"]["model"] == "deepseek-test" and r["body"]["response_format"] == {"type": "json_object"}


@pytest.mark.skipif(not PDF.exists(), reason="南京报告表不在本机")
def test_dual_extraction_blocks_fabrication(llm):
    idx = build_index(PDF, "NJ2025", list(range(30, 72)))
    rule = extract_carbon_params(idx)
    ms, st = llm_extract_carbon(idx, llm)
    rej = {(x["param"], x["value"]) for x in st["rejected"]}
    assert ("m_fill_kg", 500) in rej and ("m_fill_kg", 999) in rej          # 改写数字、编造编号都被拦下
    assert {m.value for m in ms if m.param == "m_fill_kg"} == {300.0, 1080.0}
    merged, agree = merge_dual(rule, ms)
    assert agree["both"] >= 3 and agree["only_llm"] == 0


def test_llm_hypotheses(llm):
    from ecoaudit.evolve.rules import propose_hypotheses
    item = "报告表中未结合表调剂的组分（含有三聚磷酸钠）分析表调废水水质，遗漏表调废水特征因子TP的识别与分析。"
    hyps = propose_hypotheses(item, {"id": "R-T", "title": "t", "date": "d", "item": 1}, llm)
    ids = [h.rule_id for h in hyps]
    assert ids == ["R-T-H1", "R-T-H2", "R-T-L1"]          # 重复的和格式错误的被去掉
    assert hyps[2].source["generator"] == "llm"
