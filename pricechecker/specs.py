"""Spec sheets: config/specs/<id>.yaml, one file per phone, and the EU band check (config/region_bands.yaml).

File: id; sources {china|global: {url, checked, lang?}}; key {chip, screen, battery, charging} (what every page shows);
groups {<group>: {<field>: value}}; bands {china|global: {lte: [int]|null, nr: [int]|null}} (null = the page publishes no list for that generation: unknown; not both null).
A value is a string, null (not on the brand's page), {china: str|null, global: str|null} (the two pages disagree)
or {value: str, from: china|global} (only that page lists the same hardware fact).
bands_unpublished: [china|global]: versions whose spec page we read and found no band list on (the brand doesn't publish one).
A version with no `sources` entry or no `bands` entry (and not in bands_unpublished) has not been read yet."""
import datetime
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

import yaml

from .carriers import band_table

SPECS_DIR = Path("config/specs")
BANDS_FILE = Path("config/region_bands.yaml")
CATALOG_FILE = Path("config/catalog.yaml")

VERSIONS = ("china", "global")
KEY_FIELDS = ("chip", "screen", "battery", "charging")

# group -> {field key: label shown on the page}; adding a field means adding it here
FIELDS: dict[str, dict[str, str]] = {
    "display": {"size": "Size", "panel": "Panel", "resolution": "Resolution", "refresh_rate": "Refresh rate",
                "brightness": "Brightness", "colour": "Colour", "dimming": "Dimming"},
    "performance": {"chip": "Chip", "cpu": "CPU", "top_cpu_speed": "Top CPU speed", "gpu": "GPU", "ram": "RAM",
                    "storage": "Storage", "versions": "Versions"},
    "battery": {"battery": "Battery", "wired": "Wired", "wireless": "Wireless"},
    "cameras": {"main": "Main", "telephoto": "Telephoto", "periscope": "Periscope", "ultra_wide": "Ultra-wide",
                "colour_lens": "Colour lens", "front": "Front", "video": "Video"},
    "video": {},
    "build": {"size": "Size", "weight": "Weight", "colours": "Colours", "water_and_dust": "Water and dust", "frame": "Frame"},
    "connectivity": {"wi_fi": "Wi-Fi", "bluetooth": "Bluetooth", "le_audio": "LE Audio", "nfc": "NFC", "sim": "SIM",
                     "usb": "USB", "satellite_positioning": "Satellite positioning", "also": "Also",
                     "china_model_number": "China model number"},
    "software": {"system": "System", "updates": "Updates"},
    "other": {"speakers": "Speakers", "fingerprint": "Fingerprint", "face_unlock": "Face unlock",
              "infrared_remote": "Infrared remote", "sensors": "Sensors", "in_the_box": "In the box"},
}
GROUPS: tuple[str, ...] = tuple(FIELDS)

# brand (lowercase, as in the catalog) -> the brand's own domains; a source URL must be on one of them
BRAND_HOSTS: dict[str, tuple[str, ...]] = {
    "apple": ("apple.com", "apple.com.cn"),
    "google": ("google.com",),
    "honor": ("honor.com",),
    "huawei": ("huawei.com",),
    "motorola": ("motorola.com", "lenovo.com.cn"),   # motorola.com/cn redirects to Lenovo's China shop
    "oneplus": ("oneplus.com",),
    "oppo": ("oppo.com",),
    "realme": ("realme.com",),
    "redmagic": ("redmagic.gg", "redmagic.com"),   # Global store (global.redmagic.gg) and China shop (shop.redmagic.com)
    "redmi": ("mi.com", "xiaomi.com"),
    "samsung": ("samsung.com", "samsung.com.cn"),   # samsung.com/cn redirects to samsung.com.cn
    "sony": ("sony.com", "sony.co.uk", "sony.com.hk"),   # sony.com.hk: the Asian model (XQ-xx72/74) the stores sell
    "vivo": ("vivo.com", "vivo.com.cn"),
    "xiaomi": ("xiaomi.com", "mi.com"),
    "iqoo": ("iqoo.com", "vivo.com", "vivo.com.cn"),
}


def load(dir: Path = SPECS_DIR) -> dict[str, dict]:
    """{phone id: sheet} for every <id>.yaml in dir."""
    return {p.stem: yaml.safe_load(p.read_text()) or {} for p in sorted(Path(dir).glob("*.yaml"))}


@lru_cache(maxsize=1)
def _catalog_brands() -> dict[str, str]:
    cat = yaml.safe_load(CATALOG_FILE.read_text())["phones"]
    return {p["id"]: (p.get("brand") or p["name"].split()[0]).lower() for p in cat}


def _is_date(x) -> bool:
    return isinstance(x, datetime.date) or (isinstance(x, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", x) is not None)


def _value_problems(where: str, v) -> list[str]:
    if v is None or isinstance(v, str):
        return []
    if isinstance(v, dict) and set(v) == {"china", "global"}:
        return [f"{where}: {k} must be text or null" for k in v if not (v[k] is None or isinstance(v[k], str))]
    if isinstance(v, dict) and set(v) == {"value", "from"}:
        if not isinstance(v["value"], str) or v["from"] not in VERSIONS:
            return [f"{where}: expected {{value: text, from: china|global}}"]
        return []
    return [f"{where}: a value is text, null, {{china, global}} or {{value, from}}"]


def _on_brand_site(url, brand: str) -> bool:
    host = (urlparse(str(url or "")).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in BRAND_HOSTS.get(brand, ()))


def _photo_problems(photo, brand: str) -> list[str]:
    """photo: {url: https (any host: brand image CDNs differ from the site), page: on the brand's own sites, checked, credit?}"""
    if not isinstance(photo, dict):
        return ["photo: expected {url, page, checked}"]
    out = [f"photo.{k}: unknown" for k in photo if k not in ("url", "page", "checked", "credit")]
    u = urlparse(str(photo.get("url") or ""))
    if u.scheme != "https" or not u.hostname:
        out.append("photo.url must be an https URL")
    if not _on_brand_site(photo.get("page"), brand):
        out.append(f"photo.page: not one of {brand}'s own sites")
    if not _is_date(photo.get("checked")):
        out.append("photo.checked must be YYYY-MM-DD")
    if "credit" in photo and not isinstance(photo["credit"], str):
        out.append("photo.credit must be text")
    return out


def validate(sheet: dict, brand: str | None = None) -> list[str]:
    """Problems with one sheet (empty list = valid). The brand defaults to the catalog's brand for the sheet's id."""
    out: list[str] = []
    pid = sheet.get("id")
    if not pid:
        return ["id missing"]
    brand = (brand or _catalog_brands().get(pid) or "").lower()
    if brand not in BRAND_HOSTS:
        out.append(f"{pid}: not in the catalog (no brand)")
    for k in sheet:
        if k not in ("id", "sources", "key", "groups", "bands", "bands_unpublished", "photo"):
            out.append(f"unknown top-level key {k}")
    for ver, s in (sheet.get("sources") or {}).items():
        if ver not in VERSIONS:
            out.append(f"sources.{ver}: not china/global")
            continue
        host = (urlparse(str((s or {}).get("url", ""))).hostname or "").lower()
        if not any(host == h or host.endswith("." + h) for h in BRAND_HOSTS.get(brand, ())):
            out.append(f"sources.{ver}: {host or 'no url'} is not one of {brand}'s own sites")
        if not _is_date((s or {}).get("checked")):
            out.append(f"sources.{ver}.checked must be YYYY-MM-DD")
    if "photo" in sheet:
        out += _photo_problems(sheet["photo"], brand)
    key = sheet.get("key")
    if not isinstance(key, dict):
        out.append("key missing")
    else:
        for k, v in key.items():
            if k not in KEY_FIELDS:
                out.append(f"key.{k}: unknown")
            elif not isinstance(v, (str, int, float)) or isinstance(v, bool):
                out.append(f"key.{k}: text or number")
    for g, fields in (sheet.get("groups") or {}).items():
        if g not in FIELDS:
            out.append(f"groups.{g}: unknown group")
            continue
        for f, v in (fields or {}).items():
            if f not in FIELDS[g]:
                out.append(f"groups.{g}.{f}: unknown field")
            else:
                out += _value_problems(f"groups.{g}.{f}", v)
    for ver, b in (sheet.get("bands") or {}).items():
        if ver not in VERSIONS:
            out.append(f"bands.{ver}: not china/global")
            continue
        if isinstance(b, dict) and b.get("lte") is None and b.get("nr") is None:
            out.append(f"bands.{ver}: lte and nr cannot both be null")
        for kind in ("lte", "nr"):
            xs = (b or {}).get(kind)
            if xs is None and isinstance(b, dict) and kind in b:
                continue
            if not isinstance(xs, list) or not all(isinstance(x, int) for x in xs):
                out.append(f"bands.{ver}.{kind}: list of band numbers")
            else:
                known = band_table()[kind]
                out += [f"bands.{ver}.{kind}: band {x} is not in config/bands.yaml" for x in xs if x not in known]
    unpub = sheet.get("bands_unpublished")
    if unpub is not None:
        if not isinstance(unpub, list):
            out.append("bands_unpublished: list of versions")
        else:
            for ver in unpub:
                if ver not in VERSIONS:
                    out.append(f"bands_unpublished: {ver} is not china/global")
                elif ver not in (sheet.get("sources") or {}):
                    out.append(f"bands_unpublished: {ver} needs a sources entry (the page we read)")
                elif ver in (sheet.get("bands") or {}):
                    out.append(f"bands_unpublished: {ver} also has bands")
    return out


def bands_unpublished(sheet: dict | None, edition: str) -> bool:
    """Whether we read this version's spec page and it lists no bands (so they can't be checked, rather than not yet)."""
    return edition in ((sheet or {}).get("bands_unpublished") or [])


@lru_cache(maxsize=1)
def _regions() -> dict:
    return yaml.safe_load(BANDS_FILE.read_text())


def band_check(sheet: dict, edition: str, region: str = "EU") -> dict | None:
    """Main bands of the region that this version lacks: {"lte": [...], "nr": [...], "why": {band: text}, "unknown": [lists the page does not publish: "lte" and/or "nr"]};
    an unknown (null) list adds no missing bands. None when we have not read that version's bands."""
    have = (sheet.get("bands") or {}).get(edition)
    if not have:
        return None
    r = _regions()[region]
    lte = [b for b in r["lte"] if b not in have["lte"]] if have.get("lte") is not None else []
    nr = [b for b in r["nr"] if b not in have["nr"]] if have.get("nr") is not None else []
    why = {b: r["why"][b] for b in dict.fromkeys(lte + nr) if b in r.get("why", {})}
    unknown = [k for k in ("lte", "nr") if have.get(k) is None]
    return {"lte": lte, "nr": nr, "why": why, "unknown": unknown}


def differences(sheet: dict) -> int:
    """Fields where both versions' pages give a value and the values differ (a one-sided value is not counted)."""
    n = 0
    for fields in (sheet.get("groups") or {}).values():
        for v in (fields or {}).values():
            if isinstance(v, dict) and set(v) == {"china", "global"} and v["china"] is not None \
                    and v["global"] is not None and v["china"] != v["global"]:
                n += 1
    return n


def spec_count(sheet: dict) -> int:
    """How many fields the sheet's groups list (what "All N specs" counts)."""
    return sum(len(fields or {}) for fields in (sheet.get("groups") or {}).values())


def has_page(sheet: dict) -> bool:
    """Whether the phone gets a phones/<id>/specs page, and so a link to it: the sheet lists at least one field.
    The phone page and the specs page both use this one rule."""
    return spec_count(sheet) > 0
