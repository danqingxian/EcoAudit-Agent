from copy import deepcopy
import json

import pytest

from ecoaudit.ontology.standard_resolver import load_seed, resolve_standard, STEPS

JS, ZJ = "DB32/4439-2022", "DB33/2146-2018"
COATING = dict(region="江苏省", industry="电子设备制造", process="工业涂装", as_of="2024-11-30",
               medium="废气", mode="有组织", monitor="排气筒", pollutant="NMHC")
ZHEJIANG = dict(COATING, region="浙江省", special_area=False, provincial_sector_standard=False)


def single(ctx, sid):
    result = resolve_standard(ctx, sid)
    assert result["legal_determination"] is None
    row, = result["candidates"]
    assert tuple(s["code"] for s in row["steps"]) == STEPS
    assert row["status"] == result["status"]
    return row


def test_seed_coverage_hash_and_unknown_reference():
    docs = load_seed()["standards"]
    assert len({d["id"] for d in docs}) == 7
    assert all(d["source"].startswith("https://") and d["exclusions"] and d["clauses"] for d in docs)
    data = resolve_standard({})
    assert json.loads(json.dumps(data)) == data
    assert len(data["seed_hash"]) == 64
    assert data["status"] == "needs_evidence"
    assert all(len(x["steps"]) == 6 for x in data["candidates"])
    assert resolve_standard(COATING, "假标准")["status"] == "unknown"


@pytest.mark.parametrize("industry", ["金属家具制造", "汽车制造", "汽车零部件制造业", "钢结构", "工程机械", "船舶制造"])
def test_jiangsu_exclusions(industry):
    assert single(dict(COATING, industry=industry), JS)["status"] == "excluded"


def test_jiangsu_source_dates_and_organized_monitoring():
    transition = dict(COATING, as_of="2023-03-28")
    assert single(transition, JS)["status"] == "needs_evidence"
    assert single(dict(transition, approval_date="2023-03-27"), JS)["status"] == "excluded"
    assert single(dict(transition, approval_date="2023-03-28"), JS)["limits"][0]["value"] == 50
    assert single(dict(COATING, as_of="2023-09-28"), JS)["status"] == "applicable"
    site = dict(transition, monitor="厂区内厂房外", mode="无组织", approval_date="2019-01-01")
    assert [x["value"] for x in single(site, JS)["limits"]] == [6, 20]
    assert not single(dict(site, monitor="企业边界"), JS)["limits"]
    assert not single(dict(COATING, region="浙江省"), JS)["limits"]


def test_zhejiang_exclusion_over_general_standard_and_limit_selection():
    ctx = dict(ZHEJIANG, approval_date="2022-01-01", national_sector_standard=False)
    assert single(ctx, ZJ)["limits"][0]["value"] == 80
    assert single(dict(ctx, special_area=True, industry="汽车制造业"), ZJ)["limits"][0]["value"] == 50
    assert single(dict(ctx, special_area=None), ZJ)["status"] == "needs_evidence"
    assert single(dict(ctx, provincial_sector_standard=True), ZJ)["status"] == "excluded"
    assert single(ctx, "GB 16297-1996")["status"] == "excluded"
    assert single(dict(ctx, region="上海市"), "GB 16297-1996")["status"] == "applicable"
    assert single(dict(ctx, region="上海市", national_sector_standard=True), "GB 16297-1996")["status"] == "excluded"
    assert single(dict(ctx, mode="无组织", monitor="企业边界"), ZJ)["limits"][0]["value"] == 4
    assert single(dict(ctx, mode="无组织", monitor="厂区内厂房外", period="单次"), ZJ)["limits"][0]["value"] == 50
    assert single(dict(ctx, mode="无组织", monitor="厂区内厂房外", period="1h"), ZJ)["limits"][0]["value"] == 10


def test_strictness_requires_matching_basis_time_monitor_unit_and_facility():
    permit = dict(asset_id="P_P001_TXT_L001", value=30, unit="mg/m³", period="1h", pollutant="NMHC",
                  mode="有组织", monitor="排气筒", basis="标干", facility="DA003")
    ctx = dict(COATING, basis="标干", facility="DA003", permit_limit=permit)
    result = resolve_standard(ctx, JS)
    assert result["relations"][0]["type"] == "STRICTER_THAN"
    for change in [dict(unit="kg/h"), dict(facility="DA004"), dict(basis="实测"),
                   dict(monitor="企业边界"), dict(period="单次"), dict(value=50), dict(value=-1)]:
        modified = deepcopy(ctx)
        modified["permit_limit"].update(change)
        assert not resolve_standard(modified, JS)["relations"]


def test_furniture_and_fugitive_cannot_take_stack_nmhc():
    gd = dict(COATING, region="广东省", pollutant="VOCs")
    sid = "DB44/814-2010"
    assert single(gd, sid)["status"] == "excluded"
    furniture = dict(gd, industry="金属家具制造")
    assert single(furniture, sid)["status"] == "applicable"
    assert not single(furniture, sid)["limits"]
    assert single(dict(furniture, pollutant="NMHC"), sid)["status"] == "needs_evidence"
    sid = "GB 37822-2019"
    assert single(COATING, sid)["status"] == "excluded"
    fugitive = dict(COATING, mode="无组织", monitor="厂区内厂房外", national_sector_standard=False)
    assert single(fugitive, sid)["status"] == "applicable"
    assert not single(fugitive, sid)["limits"]
    assert single(dict(fugitive, national_sector_standard=True), sid)["status"] == "excluded"


def test_waste_origin_and_supersession():
    sid = "国家危险废物名录（2025年版）"
    w = dict(region="浙江省", industry="电子设备制造", medium="固废", process="VOCs治理",
             waste_code="900-039-49", waste="废活性炭", as_of="2025-01-01")
    assert single(w, sid)["status"] == "applicable"
    assert resolve_standard(w, sid)["relations"][0]["type"] == "SUPERSEDES"
    for x in [dict(as_of="2024-12-31"), dict(waste_code="900-405-06"), dict(process="餐饮油烟治理")]:
        assert single(dict(w, **x), sid)["status"] == "excluded"


def test_engineering_review_cannot_declare_major_change():
    sid = "环办环评函〔2020〕688号"
    c = dict(region="浙江省", industry="金属家具制造", as_of="2024-11-30",
             medium="废气", pollution_impact=True, sector_list=False)
    assert single(c, sid)["status"] == "applicable"
    assert single(dict(c, sector_list=True), sid)["status"] == "excluded"
    assert single(dict(c, sector_list=None), sid)["status"] == "needs_evidence"
