"""The review sheet needs no real PDFs, external services or browser to render."""
import base64
import hashlib
import json
from html.parser import HTMLParser

from ecoaudit.carbon_compare import compare_carbon
from ecoaudit.carbon_view import render_html
from ecoaudit.parser.assets import Asset, AssetIndex


def _document(code, text):
    idx = AssetIndex(code, code + ".pdf", 20, source_sha256=code[0] * 64)
    idx.add(Asset(code + "_TITLE", 1, "TXT", "项目名称：清泉塑料制品技改项目", []))
    idx.add(Asset(code + "_BODY", 8 if code == "EIA" else 12, "TXT", text, []))
    return idx


def _compare(left, right):
    result = compare_carbon(_document("EIA", left), _document("ACC", right))
    # A JSON round trip removes shared object identity between selections and evidence.
    return json.loads(json.dumps(result, ensure_ascii=False))


def test_months_are_primary_and_design_estimates_are_attributed():
    result = _compare("活性炭总装填量为1.2吨。活性炭每2年整体更换一次。",
                      "根据设计活性炭总装填量为1500kg。预计活性炭每半年更换一次。")
    html = render_html(result, ["https://example.org/e.pdf#page=99", "http://example.org/a?x=1&y=2"])
    for value in ("清泉塑料制品技改项目", "项目层面", "设计估算", "实测", "环评记载", "原文及单位",
                  "1.2吨", "归一化", "1200 <small>kg", "+300 <small>kg", "24 <small>个月",
                  "6 <small>个月", "-18 <small>月", "EIA_TITLE", "ACC_TITLE", "EIA_BODY", "ACC_BODY",
                  "https://example.org/e.pdf#page=8", "http://example.org/a?x=1&amp;y=2#page=12"):
        assert value in html
    assert "182.5" not in html and "#page=99" not in html
    assert html.count("证据 ID") == len(result["evidence"])
    assert 'data-filter="different"' in html and 'data-filter="insufficient"' in html
    assert "展开全部证据" in html and "@media print" in html and "beforeprint" in html
    assert "afterprint" in html and "max-width:780px" in html


def test_one_sided_data_and_unselected_candidates_remain_inspectable():
    result = _compare("单个活性炭箱装填量为0.4吨。", "环评阶段活性炭装填量为3吨。")
    html = render_html(result)
    for label in ("0.4吨", "400 <small>kg", "单箱或单级", "环评转引", "其他候选", "未取得证据",
                  "1 条候选", "证据不足", "待补证", "EIA_BODY", "ACC_BODY"):
        assert label in html
    assert "主表取值" not in html and "href=" not in html
    assert 'data-status="different"' not in html and "差额</span>—" in html


def test_incompatible_periods_are_not_subtracted_and_zero_is_visible():
    result = _compare("活性炭每3个月更换一次。年废活性炭产生量为0吨。",
                      "活性炭每90天更换一次。年废活性炭产生量为0kg。")
    html = render_html(result)
    assert "日历月与天数口径不同" in html
    assert "3 <small>个月" in html and "90 <small>天" in html
    assert "0 <small>kg/年" in html and 'data-status="same_value"' in html
    assert 'data-status="different"' not in html


def test_same_facility_is_explicit_and_distinct_ids_are_not_compared():
    left = "DA001活性炭装填量为200kg。"
    same = render_html(_compare(left, "DA001活性炭装填量为100kg。"))
    assert "共同编号" in same and "DA001" in same and "-100 <small>kg" in same
    different = render_html(_compare(left, "DA002活性炭装填量为100kg。"))
    assert "设施编号不一致" in different and "DA002" in different
    assert "-100 <small>kg" not in different


def test_failure_reason_is_readable_without_a_success_state():
    doc = _document("EIA", "活性炭每年更换一次。")
    html = render_html(compare_carbon(doc, doc))
    assert "暂时无法比对" in html and "需要两份不同的原始文件" in html
    assert 'class="sheet"' not in html and 'id="toggle"' not in html


def test_report_and_sources_are_inert_even_with_hostile_input():
    attack = '</title></script><img src=x onerror="alert(1)">'
    result = _compare("活性炭填装量为200kg。", "活性炭填装量为1吨。")
    result.update(project=attack, note=attack, project_evidence=[[attack], []])
    row = next(r for r in result["comparisons"] if r["field"] == "fill_kg")
    row.update(reason=attack, label=attack, basis=attack, delta_unit=attack)
    row["eia"].update(excerpt=attack, page=attack, ids=[attack], facility=attack, role=attack, scope=attack)
    result["evidence"] = [row["eia"], row["acceptance"]]
    html = render_html(result, ["https://example.org/document.pdf", None])
    assert attack not in html and "&lt;img" in html and "#page=" not in html
    assert html.count("<script>") == html.count("</script>") == 1
    script = html.split("<script>")[1].split("</script>")[0]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in html
    assert "innerHTML" not in script and "fetch(" not in script
    HTMLParser().feed(html)
    for bad in ("javascript:alert(1)", "data:text/html,abc", "file:///abc.pdf", "//example.org",
                "https://[", "https://example.org:bad", "https://user:pass@example.org",
                'https://example.org/"onclick="x', "https://example.org/\nscript"):
        assert "href=" not in render_html(result, [bad, bad])
