"""The hourly run: stores with separate rate limits are read at the same time, and a slow store or a long daily check
never keeps the site from being built (from 2026-11-26 to 12-10, 14 of 33 runs hit the job's 55-minute limit because
every store's waiting was added up, and a run stopped there publishes nothing)."""
import json
import re
import threading
import time
from pathlib import Path

import pytest

from pricechecker import history, http, jsoncache, promos, run, site, terms
from pricechecker.models import Offer


def offer(store, price=500.0):
    return Offer(store=store, model_id="phone-x", edition="china", storage="12/256", title="Phone X", price=price,
                 currency="USD", available=True, url=f"https://{store}.example/x", prices={"USD": price})


@pytest.fixture
def job(monkeypatch, tmp_path):
    """run.main() with made-up stores: nothing is fetched, built or written to data/. `seen` records what it did."""
    seen = {"order": []}
    (tmp_path / "data").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(run.os, "chdir", lambda p: None)
    monkeypatch.setattr(history, "load_latest", lambda: {"stores": seen.get("had", {})})
    monkeypatch.setattr(history, "save", lambda results, failures: seen.update(results=results, failures=failures))
    monkeypatch.setattr(run.fx, "rates", lambda: {"rates": {"EUR": 1.0, "USD": 1.16}})
    monkeypatch.setattr(promos, "scan", lambda stores: seen["order"].append("promos"))
    monkeypatch.setattr(terms, "check_pages", lambda stores: seen["order"].append("terms") or {"terms": "read"})
    monkeypatch.setattr(terms, "saved_status", lambda: {"terms": "saved"})
    monkeypatch.setattr(site, "build", lambda catalog, stores, rates, status: seen.update(built=status))

    def start(adapters, stores, catalog=None):
        monkeypatch.setattr(run, "ADAPTERS", adapters)
        catalog = catalog or [{"id": "phone-x", "name": "Phone X", "edition": "china"}]
        monkeypatch.setattr(run, "load_config", lambda: (stores, catalog))
        seen["exit"] = run.main([])
        return seen
    return start


def test_stores_with_their_own_rate_limit_are_read_at_the_same_time(job):
    both = threading.Barrier(2, timeout=5)   # passes only while two reads are under way at once

    def read(name, cfg, catalog):
        both.wait()
        return [offer(name)]
    seen = job({"sitemap": read, "magento": read}, {"a": {"type": "sitemap"}, "b": {"type": "magento"}})
    assert seen["failures"] == {} and list(seen["results"]) == ["a", "b"]


def test_shopify_shops_share_one_limit_and_are_read_one_after_another(job):
    busy, most = [], []

    def read(name, cfg, catalog):
        busy.append(name)
        most.append(len(busy))
        time.sleep(0.05)
        busy.remove(name)
        return [offer(name)]
    seen = job({"shopify": read}, {n: {"type": "shopify"} for n in ("a", "b", "c")})
    assert most == [1, 1, 1] and list(seen["results"]) == ["a", "b", "c"]


def test_results_keep_the_config_order_and_one_failure_stays_its_own(job):
    def slow(name, cfg, catalog):
        time.sleep(0.1)
        return [offer(name)]

    def broken(name, cfg, catalog):
        raise http.Blocked("403 from https://broken.example/secret?token=1")
    seen = job({"sitemap": slow, "magento": broken, "webpage": lambda n, c, k: [offer(n)]},
               {"slow": {"type": "sitemap"}, "broken": {"type": "magento"}, "broken_eu": {"part_of": "broken"}, "quick": {"type": "webpage"}})
    assert list(seen["results"]) == ["slow", "quick"] and list(seen["failures"]) == ["broken", "broken_eu"]
    assert "token" not in seen["failures"]["broken"] and seen["exit"] == 0


def test_a_store_with_only_impossible_offers_keeps_its_last_prices(job):
    free = lambda n, c, k: [offer(n, 0.0)]
    stores = {"a": {"type": "sitemap"}, "b": {"type": "magento"}}
    seen = job({"sitemap": free, "magento": lambda n, c, k: [offer(n), offer(n, float("nan"))]}, stores)
    assert seen["failures"] == {} and [len(v) for v in seen["results"].values()] == [0, 1]   # "a" had nothing to lose
    seen["had"] = {"a": {"offers": [{}] * 3}}
    seen = job({"sitemap": free, "magento": lambda n, c, k: [offer(n)]}, stores)
    assert list(seen["failures"]) == ["a"] and list(seen["results"]) == ["b"]


def test_a_phone_the_brand_sells_only_outside_china_is_never_shown_as_a_china_version(job):
    # Giztop's "OPPO Find X9s" has no "Global" in its title, so it read as China, but Oppo sells no China Find X9s
    catalog = [{"id": "phone-x", "name": "Phone X", "edition": "global", "no_china": True}]
    seen = job({"magento": lambda n, c, k: [offer(n)]}, {"a": {"type": "magento"}}, catalog)
    assert [o.edition for o in seen["results"]["a"]] == ["global"]
    seen = job({"magento": lambda n, c, k: [offer(n)]}, {"a": {"type": "magento"}})   # without the flag: as the title says
    assert [o.edition for o in seen["results"]["a"]] == ["china"]


def test_no_request_starts_after_the_time_for_stores_is_up(monkeypatch):
    monkeypatch.setattr(http, "_robots", {"https://shop.example": []})
    monkeypatch.setattr(http, "_last_hit", {})
    monkeypatch.setattr(http, "HOST_GROUP", {})   # another test's shop.example may be grouped with the Shopify shops
    monkeypatch.setattr(http, "capped_get", lambda url, **kw: pytest.fail("asked the store after the deadline"))
    monkeypatch.setattr(http, "DEADLINE", time.monotonic() - 1)
    with pytest.raises(http.OutOfTime):
        http.get("https://shop.example/x")
    # nor one whose polite wait would end after it: it fails now, not after the wait
    monkeypatch.setattr(http, "HOST_DELAY", {"shop.example": 75})
    monkeypatch.setattr(http, "_last_hit", {"shop.example": time.monotonic()})
    monkeypatch.setattr(http, "DEADLINE", time.monotonic() + 10)
    began = time.monotonic()
    with pytest.raises(http.OutOfTime):
        http.get("https://shop.example/x")
    assert time.monotonic() - began < 1
    assert issubclass(http.OutOfTime, http.Blocked)   # the readers skip a broken page but stop the store on Blocked


def test_the_deadline_covers_the_stores_only(job):
    during = []

    def read(name, cfg, catalog):
        during.append(http.DEADLINE)
        return [offer(name)]
    job({"sitemap": read}, {"a": {"type": "sitemap"}})
    left = (during[0] - time.monotonic()) / 60
    assert run.STORES_BY_MIN - 1 < left <= run.STORES_BY_MIN and http.DEADLINE is None


def test_daily_checks_wait_for_the_next_run_when_the_stores_took_long(job, monkeypatch):
    stores = {"a": {"type": "sitemap"}}
    seen = job({"sitemap": lambda n, c, k: [offer(n)]}, stores)
    assert seen["order"] == ["promos", "terms"] and seen["built"] == {"terms": "read"}
    seen["order"].clear()
    late = iter([0.0])   # the run starts at minute 0; every later look at the clock says minute 34
    monkeypatch.setattr(run, "clock", lambda: next(late, 34 * 60.0))
    seen = job({"sitemap": lambda n, c, k: [offer(n)]}, stores)
    assert seen["order"] == [] and seen["built"] == {"terms": "saved"}   # the site is still built, on time


def test_the_time_limits_fit_the_workflow():
    """Measured 2026-11-18 to 12-10: a promotions check takes up to 9 min and a terms check up to 15; setup, tests,
    build and deploy need about 4."""
    limit = int(re.search(r"timeout-minutes: (\d+)", Path(".github/workflows/hourly.yml").read_text()).group(1))
    assert run.STORES_BY_MIN + 4 < limit
    assert run.PROMOS_BY_MIN + 9 + 4 < limit
    assert run.TERMS_BY_MIN + 15 + 4 < limit


def test_stores_read_at_once_keep_each_others_cache_entries(tmp_path):
    f = tmp_path / "data" / "rates.json"
    threads = [threading.Thread(target=jsoncache.put, args=(f, f"store{i}", {"n": i})) for i in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert json.loads(f.read_text()) == {f"store{i}": {"n": i} for i in range(40)} == jsoncache.read(f)
    assert jsoncache.read(tmp_path / "none.json") == {}
