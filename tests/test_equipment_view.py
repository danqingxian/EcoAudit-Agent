"""Offline view tests use invented rows only."""
import base64
import hashlib
from html.parser import HTMLParser

from ecoaudit.equipment_view import render_html


def _item(code, count, page, **extra):
    return dict(name="喷房", page=page, value=count, unit="间", table="2-6", row=4,
                column="环评数量" if code == "EIA" else "实际数量",
                ids=[f"{code}_P{page}_HEADER", f"{code}_P{page}_R4"], **extra)


def _result(**row):
    return dict(project="清泉涂装项目", status="review", rows=[row],
                documents=[dict(code=c, sha256=c[0] * 64) for c in ("EIA", "SPEC")],
                project_evidence=[["EIA_TITLE"], ["SPEC_TITLE"]])


def test_explicit_zero_design_disagreement_and_source_links():
    result = _result(name="喷房", status="different", reason="数量变化",
                     eia=_item("EIA", 0, 6), spec=_item("SPEC", 2, 18, design=1),
                     delta=2, design_conflict=True)
    html = render_html(result, ["https://example.org/a.pdf#page=2", "http://example.org/b?id=43&file=x"])
    assert "https://example.org/a.pdf#page=6" in html
    assert "http://example.org/b?id=43&amp;file=x#page=18" in html
    for value in ("0 <small>间", "+2", "设计列待核", "清单中的设计数量 1", "SPEC_P18_R4",
                  "EIA_P6_HEADER", "SPEC_TITLE", "表 2-6", "实际数量", "第 4 行", "数量变化"):
        assert value in html
    assert 'data-filter="conflict"' in html and 'data-conflict="1"' in html
    assert 'type="search"' in html and "@media print" in html and "beforeprint" in html


def test_ambiguous_candidates_show_evidence_without_an_inferred_difference():
    result = _result(name="喷房", status="insufficient", reason="同名多行",
                     eia=None, spec=None, candidates=[[_item("EIA", 4, i) for i in (8, 9)], []])
    html = render_html(result)
    for label in ("同名多行", "2 个候选", "EIA_P8_R4", "EIA_P9_R4", "无匹配行", "差额</span>—"):
        assert label in html
    assert "0 <small>间" not in html and "href=" not in html


def test_change_note_has_an_independent_filter_and_traceable_escaped_excerpt():
    note = dict(excerpt="风机减少至2台", reminder="核实配置", id="SPEC_R4C7")
    spec = _item("SPEC", 2, 18, change_note=note)
    result = _result(name="喷房", status="consistent", eia=_item("EIA", 2, 6), spec=spec, delta=0)
    html = render_html(result)
    for label in ('data-filter="change"', 'data-change="1"', "变更备注待核", "数量相符",
                  "风机减少至2台", "核实配置", "SPEC_R4C7"):
        assert label in html
    assert 'data-filter="conflict"' not in html
    note.update(excerpt="<b>变动</b>", reminder="<b>提醒</b>", id="<b>ID</b>")
    result = _result(name="喷房", status="insufficient", candidates=[[], [spec]])
    html = render_html(result)
    assert 'data-change="1"' in html
    for value in ("变动", "提醒", "ID"):
        assert f"&lt;b&gt;{value}&lt;/b&gt;" in html


def test_rejected_pair_does_not_show_a_passing_result():
    html = render_html(dict(status="insufficient", reason="文件指纹相同", rows=[]))
    assert "暂时无法比对" in html and "文件指纹相同" in html
    assert "已比对数量相符" not in html and '<input type="search"' not in html


def test_text_is_inert_even_in_title_and_nested_evidence():
    attack = '</title></script><img src=x onerror="alert(1)">'
    result = _result(name=attack, status="different", reason=attack,
                     eia=dict(_item("EIA", 2, 3), ids=[attack], model=attack), spec=None)
    result.update(project=attack, note=attack, project_evidence=[[attack], []])
    html = render_html(result)
    assert attack not in html and "&lt;img" in html
    assert html.count("<script>") == html.count("</script>") == 1
    script = html.split("<script>")[1].split("</script>")[0]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in html
    assert "innerHTML" not in script and "fetch(" not in script
    HTMLParser().feed(html)


def test_untrusted_links_are_not_rendered():
    result = _result(name="喷房", eia=_item("EIA", 1, 3), status="insufficient")
    for bad in ("javascript:alert(1)", "file:///etc/passwd", "//example.org", "https://[",
                'https://example.org/"onclick="x', "https://person:password@example.org",
                "https://example.org:bad/path", "https://example.org/\nscript"):
        assert "href=" not in render_html(result, [bad, bad])
