"""The versioned data files the browser loads (build/data/v1/): one per phone, one for the home page, one for the import
tax config. Each is named <name>.<first 10 hex of its sha256>.json, so a changed file gets a new URL and can be cached
for a year; every file stays under BUDGET bytes (before gzip). Store notes, coupons and other prose stay in the HTML."""
import hashlib
import json
from pathlib import Path

from .. import carriers, derive, specs, terms
from . import offers as offers_mod
from .context import SiteData

VERSION = "v1"
BUDGET = 60_000

# what pricing.cost()/rank() read, plus what the page shows for a row
_COST_KEYS = ("money", "pay", "pay_ok", "ship", "duties", "old", "available")
_SHOW_KEYS = ("store_label", "edition", "storage", "link", "days", "days_note", "trust", "checked")
_PAGE_ONLY = ("link", "days", "days_note", "trust", "checked")   # shown on the phone page, not in the home list


def _promo(p: dict | None) -> dict | None:
    return {k: p[k] for k in ("pct", "stacks_with_bank", "label") if k in p} if p else None


def _lean(v):
    """Without the nulls (pricing.js reads an absent key as null) and the `_approx` flags that are 0 (it tests == 1)."""
    if isinstance(v, dict):
        return {k: _lean(x) for k, x in v.items() if x is not None and not (k.endswith("_approx") and x == 0)}
    return v


def offer_inputs(o: dict) -> dict:
    """One offer as the browser needs it: exactly what pricing.js cost() reads, and the fields a row displays.
    Null values are left out (the browser reads a missing key as null) to keep the files small."""
    return _lean({**{k: o.get(k) for k in _COST_KEYS + _SHOW_KEYS}, "promo": _promo(o.get("promo"))})


def _dump(doc) -> bytes:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()


def _put(out: Path, name: str, doc) -> str:
    """Write data/v1/<name>.<hash>.json under out; return the published path."""
    body = _dump(doc)
    rel = f"data/{VERSION}/{name}.{hashlib.sha256(body).hexdigest()[:10]}.json"
    path = out / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    if len(body) > BUDGET:   # warn, never fail the build: the hourly price run must still publish
        print(f"  [data] {rel} is {len(body)} bytes, over the {BUDGET:,}-byte budget")
    return "/" + rel


def trend_series(rows: list[dict], model_id: str, offers: list[dict], rates: dict | None = None) -> dict:
    """{edition: {storage: {store_label: {"cur": native currency, "pts": [[day, ratio | null]]}}}}: a listing's end-of-day
    price over the current price of the same store, edition and storage offer (both native), as change points over all
    of `rows`: [day, ratio] on its first day and whenever the ratio changes, [day, null] when it goes out of stock.
    Listings with no current offer are left out. A history row in another currency than the offer's is converted
    through EUR with `rates`; without rates it is skipped."""
    cur: dict = {}
    for o in offers:   # offers come in-stock and cheapest first: keep the first of a listing
        cur.setdefault((o["store"], o["edition"], o["storage"]), o)
    same = []
    for r in rows:
        if r["model_id"] != model_id:
            continue
        o = cur.get((r["store"], r["edition"], r["storage"]))
        if o and o["currency"] != r["currency"]:
            if not rates:
                continue
            r = {**r, "price": derive._eur(r["price"], r["currency"], rates) * rates[o["currency"]], "currency": o["currency"]}
        same.append(r)
    out: dict = {}
    for (store, e, storage), pts in derive.listing_days(same, model_id).items():
        if o := cur.get((store, e, storage)):
            series: list = []
            for d, p in pts:
                v = None if p is None else round(p / o["price"], 4)
                if not series or series[-1][1] != v:   # two prices can round to one ratio
                    series.append([d, v])
            out.setdefault(e, {}).setdefault(storage, {})[o["store_label"]] = {"cur": o["currency"].lower(), "pts": series}
    return out


def _phone_doc(data: SiteData, p: dict) -> dict:
    sheet = data.spec_sheets.get(p["id"]) or {}
    labels = {s: c.get("label", s) for s, c in data.stores_cfg.items()}
    lines = {}
    for e in p["editions"]:
        per_store = derive.store_lines(data.rows, p["id"], e, data.rates)
        lines[e] = {labels.get(s, s): [list(pt) for pt in pts] for s, pts in per_store.items()}
    return {"v": 1, "offers": [offer_inputs(o) for o in p["offers"]], "lines": lines,
            "trend": trend_series(data.rows_all, p["id"], p["offers"], data.rates),
            "bands": {e: specs.band_check(sheet, e) if sheet else None for e in p["editions"]}}


def _home_offer(p: dict, o: dict, region: str) -> dict:
    """One home-list row: the pricing inputs for this region only (its shipping and duties), plus phone, store,
    edition and storage."""
    i = offer_inputs(o)
    out = {"id": p["id"], **{k: v for k, v in i.items() if k not in _PAGE_ONLY}}
    for k in ("ship", "duties"):
        if k in out:
            out[k] = {r: v for r, v in out[k].items() if r == region}
    return _lean(out)


def home_offers(p: dict, region: str) -> list[dict]:
    """A phone's rows in the home files for the region: in stock, current, and delivered there. The home page renders
    its default-settings (EU) list from these, the same data the browser loads for other settings."""
    return [_home_offer(p, o, region) for o in p["offers"]
            if o["available"] and not o["old"] and (o.get("ship") or {}).get(region) is not False]


def _home_parts(data: SiteData, phones: list[dict], region: str) -> list[list[dict]]:
    """Every in-stock, current offer that delivers to the region, grouped into parts that each stay inside BUDGET
    (a phone's offers are never split across parts)."""
    parts: list[list[dict]] = [[]]
    for p in phones:
        rows = home_offers(p, region)
        if parts[-1] and len(_dump(_home_doc(region, parts[-1] + rows))) > BUDGET:
            parts.append([])
        parts[-1] += rows
    return parts


def _home_doc(region: str, rows: list[dict]) -> dict:
    return {"v": 1, "region": region, "offers": rows}


def _band_subset(nets: list[dict], table: dict) -> dict:
    """The band table limited to the bands these networks list, plus the whole `covers` table (carriers.js verdict reads it)."""
    out = {k: {n: table[k][n] for n in sorted({n for net in nets for n in net.get(k) or []})} for k in ("lte", "nr")}
    return {**out, "covers": table.get("covers") or {}}


def carrier_doc(cc: str, doc: dict, table: dict) -> dict:
    """The published shape of one country's carrier file (no sources text)."""
    nets = [{"id": n["id"], "name": n["name"], "lte": n.get("lte"), "nr": n.get("nr"), "basis": n.get("basis"),
             "complete": bool(n.get("complete")), "mvnos": n.get("mvnos") or []} for n in doc.get("networks") or []]
    return {"v": 1, "country": cc, "name": carriers.COUNTRY_NAMES[cc], "networks": nets, "bands": _band_subset(nets, table)}


def write_carriers(docs: dict[str, dict], table: dict, out: Path) -> dict[str, str]:
    """One file per country, "carriers/<CC>": {"v": 1, country, name, networks [{id, name, lte, nr, basis, complete,
    mvnos}], bands}; no sources text. Returns {"carriers/<CC>": published path}."""
    return {f"carriers/{cc}": _put(out, f"carriers/{cc}", carrier_doc(cc, doc, table)) for cc, doc in docs.items()}


def write(data: SiteData, out: Path, phones: list[dict] | None = None) -> dict[str, str]:
    """Write the data files under out/data/v1/. Returns {logical name: published path}: "tax", "phone/<id>" and
    "home/<region>" (a list of paths: the region's parts, home-<region>-<n>.<hash>.json) and "carriers/<CC>" for the templates."""
    phones = offers_mod.assemble(data) if phones is None else phones
    names = {"tax": _put(out, "tax", data.tax_cfg)}
    for region in terms.REGIONS:
        names[f"home/{region}"] = [_put(out, f"home-{region}-{n}", _home_doc(region, rows))
                                   for n, rows in enumerate(_home_parts(data, phones, region), 1)]
    for p in phones:
        names[f"phone/{p['id']}"] = _put(out, f"phone/{p['id']}", _phone_doc(data, p))
    names.update(write_carriers(carriers.load(), carriers.band_table(), out))
    return names
