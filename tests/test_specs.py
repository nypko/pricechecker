from copy import deepcopy
from pathlib import Path

import yaml

from pricechecker import specs


def _sheets():
    return specs.load()


def test_every_catalog_phone_has_a_valid_sheet():
    ids = {p["id"] for p in yaml.safe_load(Path("config/catalog.yaml").read_text())["phones"]}
    sheets = _sheets()
    assert set(sheets) == ids, (ids - set(sheets), set(sheets) - ids)
    for i, s in sheets.items():
        assert specs.validate(s) == [], (i, specs.validate(s))


def test_oneplus16_china_misses_eu_800mhz():
    r = specs.band_check(_sheets()["oneplus-16"], "china")
    assert r["lte"] == [20] and r["nr"] == [20]
    assert "800 MHz" in r["why"][20]


def test_x9_ultra_china_has_main_eu_bands():
    r = specs.band_check(_sheets()["oppo-find-x9-ultra"], "china")
    assert r["lte"] == [] and r["nr"] == []


def test_unread_version_is_none():
    s = deepcopy(_sheets()["oppo-find-x9-ultra"])
    del s["bands"]["china"]
    assert specs.band_check(s, "china") is None
    assert specs.band_check(s, "global") is not None


def test_x9_ultra_has_7_differences():
    s = _sheets()["oppo-find-x9-ultra"]
    assert specs.differences(s) == 7
    assert s["groups"]["other"]["in_the_box"] == {"china": "Charger, cable, case", "global": None}   # shown split, not counted


def test_validate_rejects_unknown_field_and_third_party_source():
    base = _sheets()["oppo-find-x9-ultra"]
    assert specs.validate(base) == []
    bad = deepcopy(base)
    bad["groups"]["display"]["sparkle"] = "yes"
    assert any("sparkle" in p for p in specs.validate(bad))
    bad = deepcopy(base)
    bad["sources"]["global"]["url"] = "https://www.gsmarena.com/oppo_find_x9_ultra.php"
    assert any("gsmarena" in p for p in specs.validate(bad))
    bad = deepcopy(base)
    bad["sources"]["global"]["url"] = "https://notoppo.com/x"
    assert any("notoppo" in p for p in specs.validate(bad))


def test_every_catalog_brand_has_hosts_and_fields_are_snake_case():
    cat = yaml.safe_load(Path("config/catalog.yaml").read_text())["phones"]
    for b in {(p.get("brand") or p["name"].split()[0]).lower() for p in cat}:
        assert specs.BRAND_HOSTS[b], b
    assert specs.FIELDS["performance"]["top_cpu_speed"] == "Top CPU speed"
    assert specs.FIELDS["connectivity"]["china_model_number"] == "China model number"
    assert tuple(specs.FIELDS) == specs.GROUPS


def test_phone_band_missing_from_the_band_table_is_rejected():
    s = deepcopy(_sheets()["oppo-find-x9-ultra"])
    s["bands"]["china"]["lte"].append(999)
    s["bands"]["china"]["nr"].append(998)
    errs = specs.validate(s)
    assert any("lte" in e and "999" in e for e in errs) and any("nr" in e and "998" in e for e in errs)


def test_iqoo_sheet_sourced_from_vivo_hosts_validates_but_unrelated_host_does_not():
    s = deepcopy(_sheets()["iqoo-16"])
    for url in ("https://www.vivo.com/cn/products/param/iqoo16", "https://www.vivo.com.cn/vivo/param/iqoo16"):
        s["sources"] = {"china": {"url": url, "checked": "2026-11-01"}}
        assert specs.validate(s) == [], url
    s["sources"] = {"china": {"url": "https://www.notvivo.com/x", "checked": "2026-11-01"}}
    assert any("notvivo" in p for p in specs.validate(s))


def test_one_band_list_may_be_null_but_not_both_or_a_string():
    base = deepcopy(_sheets()["oppo-find-x9-ultra"])
    for kind in ("nr", "lte"):
        s = deepcopy(base)
        s["bands"]["china"][kind] = None
        assert specs.validate(s) == [], kind
    s = deepcopy(base)
    s["bands"]["china"]["nr"] = s["bands"]["china"]["lte"] = None
    assert any("both be null" in e for e in specs.validate(s))
    s = deepcopy(base)
    s["bands"]["china"]["nr"] = "n78"
    assert any("bands.china.nr" in e for e in specs.validate(s))


def test_band_check_skips_a_null_list():
    s = deepcopy(_sheets()["oneplus-16"])
    s["bands"]["china"]["nr"] = None
    r = specs.band_check(s, "china")
    assert r["nr"] == [] and r["lte"] == [20]
    s["bands"]["china"]["lte"], s["bands"]["china"]["nr"] = None, [1]
    assert specs.band_check(s, "china")["lte"] == []


def test_band_check_reports_which_lists_are_unknown():
    s = deepcopy(_sheets()["oneplus-16"])
    assert specs.band_check(s, "china")["unknown"] == []
    s["bands"]["china"]["nr"] = None
    assert specs.band_check(s, "china")["unknown"] == ["nr"]
    s["bands"]["china"].update(nr=[1], lte=None)
    assert specs.band_check(s, "china")["unknown"] == ["lte"]


def test_validate_photo_block():
    base = deepcopy(_sheets()["xiaomi-17-ultra"])
    base["photo"] = {"url": "https://i02.appmifile.com/x.png", "page": "https://www.mi.com/global/product/xiaomi-17-ultra/",
                     "checked": "2026-11-11"}
    assert specs.validate(base, "xiaomi") == []
    base["photo"]["credit"] = "Xiaomi"
    assert specs.validate(base, "xiaomi") == []
    for field, value in (("page", "https://www.gsmarena.com/x.php"), ("url", "http://i02.appmifile.com/x.png"), ("checked", None)):
        bad = deepcopy(base)
        bad["photo"][field] = value
        assert len(specs.validate(bad, "xiaomi")) == 1, field
    bad = deepcopy(base)
    del bad["photo"]["checked"]
    assert len(specs.validate(bad, "xiaomi")) == 1
    bad = deepcopy(base)
    bad["photo"]["extra"] = 1
    assert len(specs.validate(bad, "xiaomi")) == 1


def test_bands_unpublished_needs_a_read_page_and_no_band_lists():
    """A version whose spec page we read and found no band list on is marked bands_unpublished: the page says the
    brand doesn't publish them, not that we haven't checked. Only for a page we read, and never next to real bands."""
    s = _sheets()["huawei-mate-x8"]
    assert specs.validate(s) == [] and specs.bands_unpublished(s, "china") and not specs.bands_unpublished(s, "global")
    assert specs.band_check(s, "china") is None and not specs.bands_unpublished(None, "china")
    t = deepcopy(s)
    del t["sources"]["china"]
    assert any("needs a sources entry" in e for e in specs.validate(t))
    t = deepcopy(s)
    t["bands"] = {"china": {"lte": [1, 3], "nr": None}}
    assert any("also has bands" in e for e in specs.validate(t))
    t = deepcopy(s)
    t["bands_unpublished"] = ["eu"]
    assert any("not china/global" in e for e in specs.validate(t))
    t["bands_unpublished"] = "china"
    assert any("list of versions" in e for e in specs.validate(t))
