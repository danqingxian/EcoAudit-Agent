"""Synthetic adversarial controls. Public document replay is a separate local command."""
from dataclasses import replace
import json

import pytest

from domains.gov_budget_audit.real import fiscal_checks
from domains.mfg_bom_audit.real import acceptance_checks, quote_checks
from domains.real_documents import claim, audit, number, verify, review_page
from ecoaudit.parser.assets import AssetIndex, Asset
from ecoaudit.parser.loader import index_any, fingerprint
from ecoaudit.parser.text_layers import _slanted_runs
from scripts.validate_real_domains import MANIFEST, _read_ocr, originals

DOMAIN = "mfg_bom_audit"


def _pair(tmp_path, package="1", money="0.72"):
    paths = {name: tmp_path / f"{name}.html" for name in ("ORDER", "ACCEPT")}
    paths["ORDER"].write_text("""
        <html><body><p>合同编号：SYN-25包1</p><p>合同名称：合成设备采购</p>
        <table><tr><th>采购内容</th><th>数量</th><th>单价(元)</th><th>合计(元)</th></tr>
        <tr><td>测试仪</td><td>2</td><td>3,600</td><td>7200</td></tr></table>
        </body></html>""", encoding="utf8")
    paths["ACCEPT"].write_text(f"""
        <html><body><p>政府采购合同履约验收报告</p><p>项目名称：合成设备</p>
        <p>采购（测试仪）</p><p>合同编号：“SYN-25包{package}”</p>
        <p>合同金额：{money}万元</p><p>予以通过验收</p></body></html>""", encoding="utf8")
    indices = {key: index_any(path, key)[0] for key, path in paths.items()}
    probes, _ = acceptance_checks(indices["ORDER"], indices["ACCEPT"])
    return paths, indices, probes


def test_contract_disclosure_to_acceptance(tmp_path):
    paths, idx, probes = _pair(tmp_path)
    results = audit(DOMAIN, probes, idx, paths)
    assert [r["cross_document"] for r in results] == [False, True]
    assert all(r["passed"] and len(r["checks"]) == 5 for r in results)
    assert results[-1]["calculation"] == dict(status="consistent", unit="元", lhs=7200, rhs=7200)
    public = json.dumps(results, ensure_ascii=False)
    assert all(x not in public for x in ("SYN-25", "合成设备", "合同金额：", ".html"))
    # Public cross-document entry must still require two distinct SHA-256s.
    result = verify(DOMAIN, replace(probes[0], cross_document=True), idx, paths)
    assert not result["checks"]["version"]


def test_real_disagreement_passes_provenance_but_not_arithmetic_equality(tmp_path):
    paths, idx, probes = _pair(tmp_path, money="0.77")
    proof = verify(DOMAIN, probes[-1], idx, paths)
    assert proof["passed"] and proof["calculation"]["status"] == "conflict"


def test_original_scope_cannot_follow_a_wrong_package(tmp_path):
    paths, idx, probes = _pair(tmp_path, package="2")
    assert not verify(DOMAIN, probes[-1], idx, paths)["checks"]["scope"]


@pytest.mark.parametrize("change,failed", [
    ("original", "version"), ("quote", "quote"), ("value", "quote"), ("unit", "quote"),
    ("calculation", "calculation"), ("statement", "standard"), ("header", "standard")
])
def test_real_claim_fails_closed_on_tampering(tmp_path, change, failed):
    paths, idx, probes = _pair(tmp_path)
    check = probes[-1]
    finding = claim(check)
    if change == "original":
        paths["ORDER"].write_bytes(b"another original")
    elif change == "calculation":
        finding["calculation"]["rhs"] = 9
    elif change == "statement":
        finding["standard_reference"] = "nonexistent"
    elif change == "header":
        next(a for a in idx["ORDER"].assets if a.kind == "CELL" and a.text == "合计(元)").text = "合计(美元)"
    else:
        finding["evidence"][-1][change] = dict(quote="0.72", unit="元", value=7200.0)[change]
    proof = verify(DOMAIN, check, idx, paths, finding)
    assert not proof["passed"] and not proof["checks"][failed]


def test_modified_source_and_modified_ocr_cache_are_not_trusted(tmp_path):
    fake = tmp_path / "substitute.pdf"
    fake.write_bytes(b"wrong content")
    with pytest.raises(ValueError, match="SHA-256"):
        originals(tmp_path)
    key = "M1ACCEPT"
    idx = AssetIndex(key, fake.name, 1, [Asset("forged", 1, "TXT", "9", [0, 0, 1, 1])],
                     MANIFEST[key]["sha256"])
    assert idx.source_sha256 != fingerprint(fake)
    idx.to_json(tmp_path / f"{key}_assets.json")
    with pytest.raises(ValueError, match="缓存被改动"):
        _read_ocr(fake, key, tmp_path, False)


def test_separate_rotated_stamps_without_fusing_horizontal_text():
    def char(text, x, y, tilted=True):
        return dict(object_type="char", text=text, matrix=(1, int(tilted), 0, 1, x, y), size=10)
    chars = [char("A", 1, 1), char("1", 2, 2), char("B", 3, 12),
             char("0", 4, 13, False), char("C", 5, 14)]
    assert ["".join(c["text"] for c in run) for run in _slanted_runs(chars)] == ["A1", "B", "C"]


@pytest.mark.parametrize("bad", ("1,50", "1,23,000", "9.8元", "1.2.3"))
def test_do_not_guess_currency_or_discard_malformed_grouping(bad):
    with pytest.raises(ValueError):
        number(bad)



def _document(tmp_path, code, text, table):
    """Synthesized text lines and physical table geometry for parser-independent checks."""
    file = tmp_path / f"{code}.txt"
    file.write_text(json.dumps([text, table], ensure_ascii=False), encoding="utf8")
    idx = AssetIndex(code, file.name, 2, source_sha256=fingerprint(file))
    for n, (p, value) in enumerate(text, 1):
        kind = "ROT" if p < 0 else "TXT"
        idx.add(Asset(f"{code}_L{n}", abs(p), kind, value, [0, n, 100, n+1]))
    for n, row in enumerate(table, 1):
        for c, value in enumerate(row, 1):
            if value:
                idx.add(Asset(f"{code}_R{n}C{c}", 2, "CELL", value, [c, n, c+1, n+1],
                              table="p2", row=n, col=c))
    return file, idx


def _documents(tmp_path, left, right):
    paths, idx = {}, {}
    for doc in (left, right):
        paths[doc[0]], idx[doc[0]] = _document(tmp_path, *doc)
    return paths, idx


def _fiscal_pair(tmp_path, year, category):
    return _documents(tmp_path, (
        "B", [(1, "2025年测试局部门预算"), (2, "一般公共预算支出表（按功能分类）"), (2, "单位名称：测试局 单位：万元")],
        [["预算单位", "科目编码", "科目名称", "支出总计", "基本支出", "项目支出"],
         ["测试局", "", "", "100", "50", "50"], ["", "201", "项目甲", "50", "25", "25"],
         ["", "202", "项目乙", "50", "25", "25"]]), (
        "F", [(1, f"{year}年度测试局部门决算"), (2, "一般公共预算财政拨款支出决算表"), (2, "部门：测试局 单位：万元"),
              (2, "其中：一般公共预算财政拨款支出"), (2, "70万元，比年初预算数减少30万元，下降"), (2, "30%，主要变动情况")],
        [["项目", "", "本年支出合计", "基本支出", "项目支出"], ["功能分类科目编码", "科目名称"],
         ["", "栏次", "1", "2", "3"], ["", "合计", "70", "35", "35"], ["201", category, "70", "35", "35"]]))


def test_fiscal_scope_reference_rate_and_unmatched_codes(tmp_path):
    paths, idx = _fiscal_pair(tmp_path, "2025", "项目甲")
    checks, meta = fiscal_checks(idx["B"], idx["F"])
    assert meta["initial_only"] == ["202"] and meta["final_only"] == []
    rows = audit("gov_budget_audit", checks, idx, paths)
    assert all(r["passed"] for r in rows)
    assert [(r["subject"], r["calculation"]["lhs"]) for r in rows
            if r["calculation"]["status"] == "conflict"] == [("201", 1.4)]
    assert rows[-1]["calculation"]["lhs"] == rows[-1]["calculation"]["rhs"] == 0.7


def test_fiscal_period_and_category_mismatch(tmp_path):
    paths, idx = _fiscal_pair(tmp_path, "2024", "项目甲")
    checks, _ = fiscal_checks(idx["B"], idx["F"])
    assert not verify("gov_budget_audit", checks[-1], idx, paths)["checks"]["scope"]
    _, idx = _fiscal_pair(tmp_path, "2025", "另一个科目")
    with pytest.raises(ValueError, match="同码异名"):
        fiscal_checks(idx["B"], idx["F"])


@pytest.mark.parametrize("lot,same", [("1", True), ("2", False)])
def test_statement_package_scope_and_component_omission(tmp_path, lot, same):
    paths, idx = _documents(tmp_path, (
        "Q", [(1, "项目编号：ABC-123"), (1, "包号：1"), (1, "货币及单位：人民币/元"), (1, "分项报价表")],
        [["规格型号", "制造商名称", "单价", "数量", "总价", "是否进口"], ["X1", "试验厂", "300", "1(台)", "300", "否"]]),
        ("D", [(-p, f"交易系统 ABC-123 第 {lot} 包") for p in (1, 2)] + [
            (1, "关于符合本国产品标准的声明函"), (1, "以下产品属于本国产品。"),
            (1, "1.仪器（X1），生产厂为试验厂，厂址为合成地址"), (1, "仪器（X1）的中国境内生产的组件成本占比≥/（规定比例）"),
            (2, "关于本国产品比例的声明函"), (2, "本国产品标准的产品成本之和占提供的全部产品成本之和的比例达"),
            (2, "到75%。")], []))
    checks, notes = quote_checks(idx["Q"], idx["D"])
    rows = audit(DOMAIN, checks, idx, paths)
    assert all(r["checks"]["scope"] == same for r in rows)
    assert rows[1]["calculation"]["lhs"] == 0.75
    assert notes["component_share"]["status"] == "unreported"



def test_atomic_report_review_has_no_path_reader(tmp_path):
    paths, idx, probes = _pair(tmp_path)
    rows = audit(DOMAIN, probes, idx, paths)
    report = {"projects": {"M1": {"domain": DOMAIN, "checks": rows}}}
    page = review_page(report, "M1")
    assert page["next_offset"] == 1 and page["total"] == 2
    assert not page["rows"][0]["cross_document"]
    last = review_page(report, "M1", offset=1)
    assert last["next_offset"] is None and last["rows"][0]["cross_document"]
    for args in (dict(limit=11), dict(limit=True), dict(offset=-1)):
        with pytest.raises(ValueError):
            review_page(report, "M1", **args)
    with pytest.raises(ValueError):
        review_page(str(paths["ORDER"]), "M1")
    with pytest.raises(ValueError):
        review_page(report, "../../tmp")
