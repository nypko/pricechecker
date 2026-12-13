"""Hourly job: check every enabled store, record price changes, rebuild the site.
Usage: python -m pricechecker.run [--only wonda,giztop] [--no-build]
Exit codes: 0 ok, 3 no store could be checked this time (the site is still rebuilt from the last known prices)."""
import argparse
import math
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from . import fx, history, http, promos, site, terms
from .http import redact
from .models import Offer, StoreNotConfigured
from .stores import ADAPTERS

# Minutes into the run. GitHub stops the job at 55 (hourly.yml) and then nothing is published, so whatever isn't done
# in time waits for the next run and the site is built from what there is.
STORES_BY_MIN = 35   # no store request starts later: a store not finished by then keeps its last prices, marked as such
PROMOS_BY_MIN = 30   # the once-a-day promotions check (up to 9 min) starts no later than this
TERMS_BY_MIN = 32    # the once-a-day terms check (up to 15 min) starts no later than this
clock = time.monotonic

PRICE_USD = (100, 20_000)   # what a tracked phone can cost; the cheapest and dearest seen so far: about 500 and 7,000


def refused(o: Offer, rates: dict) -> str | None:
    """Why an offer can't be real, or None. Store pages are untrusted: a price of 0 or NaN, or a currency nobody knows,
    used to stop the whole site from being built, and was saved, so every later run stopped too."""
    def usd(price, currency) -> float | None:
        if isinstance(price, bool) or not isinstance(price, int | float) or not math.isfinite(price):
            return None
        return fx.convert(price, currency, "USD", rates["rates"]) if isinstance(currency, str) and currency in rates["rates"] else None
    if not all(isinstance(x, str) for x in (o.title, o.url, o.storage)) or len(o.title) > 300 or len(o.url) > 1000:
        return "its title, address or memory isn't plain, short text"
    if o.storage != "base" and not re.fullmatch(r"\d{1,3}/\d{2,5}", o.storage):
        return "unknown memory size"
    if o.prices is not None and not isinstance(o.prices, dict):
        return "unreadable prices"
    for price, currency in [(o.price, o.currency), *((p, c) for c, p in (o.prices or {}).items())]:
        v = usd(price, currency)
        if v is None or not PRICE_USD[0] <= v <= PRICE_USD[1]:
            return f"impossible price: {price} {currency}"
    return None


def load_config():
    stores = yaml.safe_load(Path("config/stores.yaml").read_text())["stores"]
    catalog = yaml.safe_load(Path("config/catalog.yaml").read_text())["phones"]
    for p in catalog:
        p.setdefault("edition", "china")
        p.setdefault("brand", p["name"].split()[0])
    return stores, catalog


def read_stores(stores: dict, catalog: list[dict]) -> dict:
    """{store: its offers, or the exception that stopped it}, in config order. Stores are read at the same time, each at
    its own polite pace; the Shopify shops share one rate limit per visitor, so they are read one after another."""
    lanes: dict[str, list[str]] = {}
    for name, cfg in stores.items():
        lanes.setdefault("shopify" if cfg["type"] == "shopify" else name, []).append(name)
    out = {}

    def read(names: list[str]) -> None:
        for name in names:
            print(f"[{name}] checking ({stores[name]['type']})")
            began = clock()
            try:
                out[name] = ADAPTERS[stores[name]["type"]](name, stores[name], catalog)
            except Exception as e:  # noqa: BLE001
                out[name] = e
            print(f"[{name}] done in {(clock() - began) / 60:.1f} min")
    with ThreadPoolExecutor(max_workers=max(len(lanes), 1)) as pool:
        for lane in [pool.submit(read, names) for names in lanes.values()]:
            lane.result()
    return {name: out[name] for name in stores}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated store names to check")
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--build-only", action="store_true", help="rebuild the site from saved data, no price checks")
    ap.add_argument("--offline", action="store_true", help="with --build-only: no network at all (saved exchange rates "
                                                             "and terms status), for local previews and the testing site")
    args = ap.parse_args(argv)
    os.chdir(Path(__file__).resolve().parent.parent)
    stores, catalog = load_config()
    if args.build_only:
        if args.offline:
            site.build(catalog, stores, fx.cached(), terms.saved_status())
        else:
            site.build(catalog, stores, fx.rates(), terms.check_pages(stores))
        return 0
    tracked = {p["id"] for p in catalog}   # by model: any edition a store sells is shown (Global and China side by side)
    also = {name: p["id"] for p in catalog for name in p.get("also") or []}
    no_china = {p["id"] for p in catalog if p.get("no_china")}   # the brand sells no China version: an untagged title is Global
    only = set(args.only.split(",")) if args.only else None
    results, failures, untracked_lines = {}, {}, []
    had = {s: len(st.get("offers", [])) for s, st in history.load_latest()["stores"].items()}   # offers each store had last time
    rates = fx.cached() if fx.CACHE.exists() else fx.rates()   # only to judge prices; the build asks for today's

    def fail(name: str, why: str) -> None:
        print(f"[{name}] FAILED: {why}")   # the log is public: callers pass no secret feed URL
        failures[name] = why[:300]
        failures.update({sub: failures[name] for sub, c in stores.items() if c.get("part_of") == name})
    start = clock()
    http.DEADLINE = start + STORES_BY_MIN * 60
    try:   # part_of: filled in by its parent store's check (e.g. an EU-warehouse section)
        read = read_stores({n: c for n, c in stores.items()
                            if c.get("enabled", True) and not c.get("part_of") and (not only or n in only)}, catalog)
    finally:
        http.DEADLINE = None
    for name, offers in read.items():
        if isinstance(offers, StoreNotConfigured):
            print(f"[{name}] skipped: {offers}")
            continue
        if isinstance(offers, Exception):
            fail(name, f"{type(offers).__name__}: {http.log_safe(redact(str(offers)))}")
            continue
        if not offers and had.get(name):
            # an answer with nothing in it (a changed page layout, a half-written sitemap) is a failure, not a sold-out store:
            # keep the last prices, marked stale, rather than wiping the store off the site
            fail(name, f"no offers returned (had {had[name]} last run)")
            continue
        for o in offers:   # a store's own name for a catalog phone ("Mate 90 RS Ultimate") -> the catalog id
            o.model_id = also.get(o.model_id, o.model_id)
            if o.model_id in no_china:
                o.edition = "global"
        kept = []
        for o in offers:
            if o.model_id in tracked:
                why = refused(o, rates)
                if why:
                    print(f"[{name}] refused {http.log_safe(o.title)}: {http.log_safe(why)}")
                else:
                    kept.append(o)
        if not kept and had.get(name) and any(o.model_id in tracked for o in offers):
            fail(name, f"every offer was refused (had {had[name]} last run)")
            continue
        untracked = Counter(o.model_id + "/" + o.edition for o in offers if o.model_id not in tracked)
        print(f"[{name}] {len(offers)} offers, {len(kept)} for tracked phones" + (f"; untracked models: {len(untracked)}" if untracked else ""))
        untracked_lines += [f"{name}\t{k}\n" for k in sorted(untracked)]
        results[name] = [o for o in kept if o.store == name]
        for sub, sub_cfg in stores.items():
            if sub_cfg.get("part_of") == name:
                results[sub] = [o for o in kept if o.store == sub]
    Path("data/untracked.txt").write_text("".join(untracked_lines))  # models seen but not in catalog.yaml
    history.save(results, failures)
    if clock() - start < PROMOS_BY_MIN * 60:
        try:
            promos.scan(stores)   # once a day: new promotion text -> report; configured promotions expire with their banner
        except Exception as e:  # noqa: BLE001
            print(f"  [promos] scan failed: {type(e).__name__}: {e}")
    else:
        print("  [promos] left for the next run: the stores took long")
    if not args.no_build:
        on_time = clock() - start < TERMS_BY_MIN * 60
        if not on_time:
            print("  [terms] left for the next run: the stores took long")
        site.build(catalog, stores, fx.rates(), terms.check_pages(stores) if on_time else terms.saved_status())
    return 0 if results else 3


if __name__ == "__main__":
    sys.exit(main())
