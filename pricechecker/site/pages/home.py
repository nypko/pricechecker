"""The home page (spec §5.1) and the 404 page. Every phone is a `home_row` block (templates/_d/blocks.html) rendered for
the default settings from the same rows the browser loads (data_files.home_offers, EU); static/js/home.js filters, sorts
and, for other settings or a storage size, re-renders the rows from the region's home files with blocks.js. The page
also embeds a small summary per phone (what the chips, sorts and storage list need) so they work without fetching."""
import hashlib
import re
from collections import Counter

from jinja2 import Environment

from ... import derive
from ..context import SiteData
from ..data_files import BUDGET, VERSION, _dump, home_offers
from ..view import DEFAULT, best_of, gap
from ..view import rows as view_rows
from . import drops as drops_page
from .stores import page_names

MIN_PHONES_PER_ROM = 3   # a memory or storage size is offered in the search when this many phones are sold with it
FIRST = 20               # rows shown before "Show all"

# The spec search (static/js/home.js). Processor families as the spec sheets name the chip; a sheet naming two ("Snapdragon
# 8 Elite Gen 5 or Exynos 2600 (by market)") puts the phone in both.
CPU = [("snapdragon", "Snapdragon", r"\bSnapdragon\b"), ("dimensity", "Dimensity", r"\bDimensity\b"), ("kirin", "Kirin", r"\bKirin\b"),
       ("tensor", "Google Tensor", r"\bTensor\b"), ("apple", "Apple A-series", r"\bApple A\d"), ("exynos", "Exynos", r"\bExynos\b"),
       ("xring", "Xiaomi XRING", r"\bXRING\b")]
# The software each version ships with, by brand (the sheets don't state it): Apple's iOS; Huawei's China versions run
# HarmonyOS and its Global versions EMUI, which is built on Android; every other brand's phones run Android.
OS = [("android", "Android"), ("harmony", "HarmonyOS (Huawei, China versions)"), ("ios", "iOS")]
SCREEN = [("s", "Under 6.5″"), ("m", "6.5–6.8″"), ("l", "Over 6.8″"), ("fold", "Foldable")]


def _mem(storage: str) -> tuple[int, int] | None:
    ram, _, rom = (storage or "").partition("/")
    return (int(ram), int(rom)) if ram.isdigit() and rom.isdigit() else None


def _rom(storage: str) -> int | None:
    m = _mem(storage)
    return m[1] if m else None


def _ram(storage: str) -> int | None:
    m = _mem(storage)
    return m[0] if m else None


def cpu_families(chip) -> list[str]:
    """"Snapdragon 8 Elite Gen 5 or Exynos 2600 (by market)" -> ["snapdragon", "exynos"]; [] for a chip we don't group."""
    return [k for k, _, rx in CPU if re.search(rx, str(chip or ""))]


def os_of(brand: str, editions: list[str]) -> list[str]:
    """The systems a phone's versions ship with (see OS)."""
    b = (brand or "").lower()
    if b == "apple":
        return ["ios"]
    if b == "huawei":
        return [x for e, x in (("china", "harmony"), ("global", "android")) if e in editions]
    return ["android"]


def screen_band(screen) -> str | None:
    """A sheet's key.screen -> SCREEN key: 6.9 -> "l"; "8.0 inside" or "10.2 unfolded" (a foldable's main screen) -> "fold"."""
    t = str(screen if screen is not None else "").strip()
    if not t:
        return None
    if "inside" in t or "unfolded" in t:
        return "fold"
    try:
        size = float(t.split()[0])
    except ValueError:
        return None
    return "s" if size < 6.5 else "m" if size <= 6.8 else "l"


def specs_of(p: dict, sheet: dict | None) -> dict:
    """What the spec search filters a phone by: processor families, operating systems, screen band (absent keys: unknown)."""
    key = (sheet or {}).get("key") or {}
    k: dict = {"os": os_of(p["brand"], p["editions"])}
    if cpu := cpu_families(key.get("chip")):
        k["cpu"] = cpu
    if scr := screen_band(key.get("screen")):
        k["scr"] = scr
    return k


def summary(rows: list[dict]) -> dict:
    """What home.js summarize() works out from a phone's rows (the same keys, only those that apply): which versions
    have a current price, the lowest current total, the settled China saving and the storage sizes sold."""
    ok = [r for r in rows if r["state"] == "ok"]
    out: dict = {}
    for e in ("china", "global"):
        if best_of(rows, e):
            out[e] = 1
    if ok:
        out["cheap"] = round(min(r["total"] for r in ok), 2)
    g = gap(rows)
    if g:
        out["gap"] = round(g["diff"], 2)
    roms = sorted({r for r in (_rom(x["storage"]) for x in rows) if r})
    if roms:
        out["roms"] = roms
    rams = sorted({r for r in (_ram(x["storage"]) for x in rows) if r})
    if rams:
        out["rams"] = rams
    return out


def _label(n: int) -> str:
    return f"{n // 1024} TB" if n >= 1024 else f"{n} GB"


def search_options(meta: list[dict]) -> dict:
    """The spec search's choices, [(value, label, phones)], counted over every phone: processor and operating system
    families with at least one phone, memory and storage sizes with MIN_PHONES_PER_ROM, screen bands in SCREEN order."""
    count = lambda key: Counter(x for m in meta for x in m["s"].get(key, []))   # noqa: E731
    cpu, os_ = Counter(x for m in meta for x in m["k"].get("cpu", [])), Counter(x for m in meta for x in m["k"]["os"])
    scr = Counter(m["k"]["scr"] for m in meta if "scr" in m["k"])
    sizes = lambda c: [(n, _label(n), c[n]) for n in sorted(c) if c[n] >= MIN_PHONES_PER_ROM]   # noqa: E731
    return {"cpu": sorted(((k, label, cpu[k]) for k, label, _ in CPU if cpu[k]), key=lambda o: -o[2]),
            "ram": sizes(count("rams")), "rom": sizes(count("roms")),
            "os": [(k, label, os_[k]) for k, label in OS if os_[k]],
            "scr": [(k, label, scr[k]) for k, label in SCREEN if scr[k]]}


def row_meta(p: dict) -> dict:
    """What a home_row block draws a phone from besides its rows (blocks.html home_row, blocks.js homeRow): id, name,
    launch day, small photo (only when it has one), key specs line and the versions it is made in. The home list and the
    phone page's "More from {brand}" rows are both built on it, so the server and the browser draw them from one object."""
    m = {"id": p["id"], "name": p["name"], "announced": p["announced"] or ""}
    if p["photo"]:
        m["ph"] = p["photo"]["s"]
    m["sp"] = p["spec_line"]
    m["eds"] = p["editions"]
    if p.get("sold_as"):   # a version sold under another name: shown on the row, and the search finds it by that name
        m["sa"] = p["sold_as"]
        m["aka"] = " ".join(p["sold_as"].values())
    return m


def page(data: SiteData, ctx: dict, phones: list[dict]) -> dict:
    """The home page's own context, `v`."""
    drops = drops_page.this_week(data, phones)
    big: dict[str, float] = {}
    for d in drops:
        big[d["slug"]] = max(big.get(d["slug"], 0), d["eur"])
    ordered = sorted(phones, key=lambda p: p["announced"] or "", reverse=True)   # newest first, ties keep the catalog order
    meta, rows = [], {}
    for p in ordered:
        rows[p["id"]] = view_rows([{k: v for k, v in o.items() if k != "id"} for o in home_offers(p, DEFAULT.region)], data.tax_cfg, DEFAULT)
        m = {**row_meta(p), "brand": p["brand"], "s": summary(rows[p["id"]]), "k": specs_of(p, data.spec_sheets.get(p["id"]))}
        if p["ed_label"]["china"] != "China":
            m["l"] = p["ed_label"]["china"]
        if p["id"] in big:
            m["drop"] = round(big[p["id"]])
        meta.append(m)
    files = ctx.get("home_files") or {}
    pages = set(page_names(data.stores_cfg))
    return {"s": DEFAULT, "ordered": ordered, "rows": rows, "meta": meta, "meta_of": {m["id"]: m for m in meta}, "n_drops": len(drops), "min_pct": derive.MIN_PCT, "min_eur": derive.MIN_EUR, "drops": set(big), "first": FIRST,
            "search": search_options(meta),
            "brands": sorted({p["brand"] for p in phones}),
            "files": {r: [x.lstrip("/") for x in paths] for r, paths in files.items()},
            "tax_file": (ctx.get("tax_file") or "").lstrip("/"),
            "store_pages": {s["name"] for s in ctx["stores"] if (s["part_of"] or s["name"]) in pages}}


def rest_files(env: Environment, v: dict) -> dict[str, str]:
    """The rows after the first v["first"], drawn as on the page, in data/v1/home-rows-<n>.<hash>.json files of at most
    BUDGET bytes each ({"html": rows}): home.js loads them when the browser is idle, or at once for "Show all", a
    search or a sort. Keeps the page from growing a full row (~1 KB) per phone."""
    macro = env.from_string('{% import "_d/home_rows.html" as hr %}{{ hr.rows(v, ps, s) }}')
    parts: list[str] = [""]
    for p in v["ordered"][v["first"]:]:
        row = macro.render(v=v, ps=[p], s=v["s"])
        if parts[-1] and len(_dump({"html": parts[-1] + row})) > BUDGET:
            parts.append("")
        parts[-1] += row
    out = {}
    for n, html in enumerate((x for x in parts if x), 1):
        body = _dump({"html": html})
        out[f"data/{VERSION}/home-rows-{n}.{hashlib.sha256(body).hexdigest()[:10]}.json"] = body.decode()
    return out


def render(env: Environment, data: SiteData, ctx: dict, phones: list[dict]) -> dict[str, str]:
    v = page(data, ctx, phones)
    rest = rest_files(env, v)
    v["rest"] = list(rest)
    return {**rest, "index.html": env.get_template("index.html").render(v=v, root="", path="", **ctx),
            # a real 404 (Cloudflare Pages serves /404.html with status 404), so a mistyped address isn't indexed as a page
            "404.html": env.get_template("404.html").render(root="/", path="404", **ctx)}


