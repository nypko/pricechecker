"""Per phone: every store's offers with terms, payment, shipping and trust attached, plus what each page shows
from them (charts, stats, title price, related phones). assemble() returns the phone dicts the pages use."""
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from .. import affiliate, fx, normalize, promos, terms
from .common import EDITIONS, _money, _specs, ed_labels, photo_of, spec_line
from .context import SiteData
from .seo import _product_ld, _title_price

OLD_AFTER = timedelta(hours=48)


def _too_old(checked: str | None, updated_at: datetime | None) -> bool:
    """True when a store's last successful check is more than OLD_AFTER before this run: its prices are then shown
    as "last checked …" and never lead a ranking, the page title or search data."""
    if not checked or not updated_at:
        return False
    try:
        return updated_at - datetime.strptime(checked, "%Y-%m-%dT%H:%M:%SZ") > OLD_AFTER
    except ValueError:
        return False


def store_hosts(store: str, stores_cfg: dict) -> set[str]:
    """The hosts a store's product links may point at: its base_url and sitemap_url, its parent's for an EU-warehouse
    section (part_of), and any extra `hosts:` listed in stores.yaml. Without "www."."""
    cfgs = [stores_cfg.get(store) or {}]
    if cfgs[0].get("part_of") in stores_cfg:
        cfgs.append(stores_cfg[cfgs[0]["part_of"]])
    out = {h for c in cfgs for h in (c.get("hosts") or [])}
    out |= {urlsplit(c[k]).hostname or "" for c in cfgs for k in ("base_url", "sitemap_url") if c.get(k)}
    return {h.lower().removeprefix("www.") for h in out if h}


def safe_link(url: str | None, store: str, stores_cfg: dict) -> str | None:
    """The affiliate link for a scraped product URL, or None (the offer then shows no store button) unless the URL is
    https on the store's own host or a subdomain of it: a broken or hostile page or feed can't put javascript: or
    another shop's address behind "View at <store>"."""
    try:
        u = urlsplit(url or "")
        host = (u.hostname or "").lower().removeprefix("www.")
    except ValueError:
        u, host = None, ""
    hosts = store_hosts(store, stores_cfg)
    if not (u and u.scheme == "https" and host and any(host == h or host.endswith("." + h) for h in hosts)):
        print(f"  warning: {store}: dropped a product link that is not https on {sorted(hosts) or 'a known host'}: {str(url)[:80]!r}")
        return None
    return affiliate.link(url, stores_cfg[store])


def _trust(t: dict | None) -> dict | None:
    """stores.yaml trust block, JSON-ready (YAML reads the checked date as a date)."""
    return {**t, "checked": str(t["checked"])} if t and t.get("checked") else t


def _models(catalog: list[dict], offers: list[dict] = ()) -> list[dict]:
    """One entry per phone model; its Global and China editions are combined so the price difference between them
    is visible side by side. Editions come from catalog.yaml plus whatever the stores actually sell."""
    models: dict[str, dict] = {}
    for ph in catalog:
        m = models.setdefault(ph["id"], {"id": ph["id"], "name": ph["name"], "brand": ph["brand"], "editions": [],
                                         "announced": str(ph.get("announced") or "")})   # first official launch, YYYY-MM-DD
        if ph["edition"] not in m["editions"]:
            m["editions"].append(ph["edition"])
        if ph.get("sold_as"):   # a version the brand sells under another name: {"global": "POCO F9 Ultra"}
            m.setdefault("sold_as", {})[ph["edition"]] = ph["sold_as"]
    for o in offers:
        m = models.get(o["model_id"])
        if m and o["edition"] not in m["editions"]:
            m["editions"].append(o["edition"])
    for m in models.values():
        m["editions"].sort(key=EDITIONS.index)
    return list(models.values())


def assemble(data: SiteData) -> list[dict]:
    """One dict per phone, newest first, with its offers and everything its pages show; `related` links them up."""
    stores_cfg, rates, terms_status, updated_at = data.stores_cfg, data.rates, data.terms_status, data.updated_at
    live_stores, buyers, tax_cfg, specs, google, variants = data.live_stores, data.buyers, data.tax_cfg, data.specs, data.google, data.variants
    site_cfg = data.site_cfg
    old = {s: _too_old(st.get("checked"), updated_at) for s, st in live_stores.items()}
    phones = []
    for m in _models(data.catalog, [o for st in live_stores.values() for o in st["offers"]]):
        offers = []
        for store, st in live_stores.items():
            # an EU-warehouse section (part_of) shares its store's promotions, coupons and their watch state
            shop = stores_cfg[store]["part_of"] if stores_cfg[store].get("part_of") in stores_cfg else store
            notice = terms.notice(stores_cfg[store], updated_at.date()) if updated_at else None
            for o in st["offers"]:
                if normalize._CHINA_UNIT.search(o.get("title") or ""):   # saved before the rule existed: same verdict now
                    o = {**o, "edition": "china"}
                if o["model_id"] == m["id"] and o["edition"] in m["editions"]:
                    usd = (o.get("prices") or {}).get("USD") or fx.convert(o["price"], o["currency"], "USD", rates)
                    offers.append({**o, "store_label": stores_cfg[store].get("label", store), "stale": not st.get("ok", True), "old": old[store],
                                   "checked": st.get("checked"),   # when this store's prices were last read (ISO, UTC)
                                   "link": safe_link(o.get("url"), store, stores_cfg), "money": _money(o, rates), "usd": usd,
                                   "pay": {k: terms.payment_pct(stores_cfg[store], k) for k in terms.METHODS},
                                   "pay_ok": {k: terms.payment_available(stores_cfg[store], k, usd) for k in terms.METHODS},
                                   "ship": {r: terms.shipping(stores_cfg[store], r, o, rates) for r in terms.REGIONS},
                                   "notes": terms.notes(stores_cfg[store]), "promo": terms.promo(stores_cfg[shop]) if promos.active(shop, stores_cfg[shop]) else None,
                                   "coupons": promos.coupons(shop, stores_cfg[shop]),
                                   "duties": {r: terms.duties_included(stores_cfg[store], r) for r in terms.REGIONS},
                                   "days": {r: terms.delivery(stores_cfg[store], r) for r in terms.REGIONS},
                                   "days_note": (notice or {}).get("short"),
                                   "buyers": buyers.get(store),
                                   "grom": 1 if normalize.GLOBAL_ROM.search(o.get("title") or "") else 0,   # China unit, global software
                                   "gplay": stores_cfg[store].get("google_play") or stores_cfg.get(stores_cfg[store].get("part_of"), {}).get("google_play")
                                            if o["edition"] == "china" else None,
                                   "trust": _trust(stores_cfg[store].get("trust") or stores_cfg.get(stores_cfg[store].get("part_of"), {}).get("trust")),
                                   "terms_ok": terms_status.get(store, {}).get("ok", True)})
        offers.sort(key=lambda o: (not o["available"], o["usd"]))
        offers.sort(key=lambda o: o["old"])   # stable: current prices first, a store that hasn't answered for days last
        in_stock = [o for o in offers if o["available"] and not o["old"]]   # what the index, compare, title and search data rank
        eds = [{"edition": e, "label": ed_labels(m["brand"])[e],
                "best": next((o for o in in_stock if o["edition"] == e), None),
                "listed": any(o["edition"] == e for o in offers)} for e in m["editions"]]
        phones.append({**m, "slug": m["id"], "best": in_stock[0] if in_stock else None, "eds": eds,
                       "n_stores": len({o["store"] for o in in_stock}), "offers": offers,
                       "made": {e: [str(x) for x in v["made"]] for e, v in (variants.get(m["id"]) or {}).items()},
                       "title_price": _title_price(offers, tax_cfg),
                       "title_offer": (_title_price(offers, tax_cfg, with_offer=True) or [None] * 4)[3],
                       "ld": _product_ld(m, in_stock, site_cfg),
                       "specs": _specs(specs.get(m["id"])), "spec_line": spec_line(specs.get(m["id"])),
                       "photo": photo_of(m["id"], data.spec_sheets.get(m["id"]), m["brand"]),
                       "ed_label": ed_labels(m["brand"]),
                       "google": {"caveat": google["caveat"] if m["brand"].lower() != "huawei" else "",   # a brand's own caveat wins
                                  **google["brands"].get(m["brand"].lower(), google["brands"]["default"])}})
    phones.sort(key=lambda p: p["name"])
    phones.sort(key=lambda p: p["announced"], reverse=True)   # newest first; the index can re-sort by price or saving
    # end of each phone page: the same brand's other phones (newest first) and the nearest in price from other brands
    card = lambda q: {"name": q["name"], "slug": q["slug"], "announced": q["announced"], "editions": q["editions"], "ed_label": q["ed_label"],
                      "money": q["best"]["money"] if q["best"] else None}
    for ph in phones:
        same = [q for q in phones if q["brand"] == ph["brand"] and q is not ph][:4]
        others = [q for q in phones if q["brand"] != ph["brand"] and q["best"]]
        near = sorted(others, key=lambda q: abs(q["best"]["usd"] - ph["best"]["usd"]))[:3] if ph["best"] else []
        ph["related"] = {"brand": [card(q) for q in same], "near": [card(q) for q in near]}
    return phones
