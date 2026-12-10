"""Polite HTTP: honest user agent, robots.txt check, per-host delay, retries."""
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlsplit

import requests

from . import jsoncache

USER_AGENT = "PriceCheckerBot/0.1 (hourly price comparison; affiliate partner)"
_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en"})
_robots: dict[str, list[tuple[bool, str]]] = {}   # host -> its robots.txt rules for us
_last_hit: dict[str, float] = {}
MIN_DELAY_SEC = 3.0
MAX_BYTES = 20 * 1024 * 1024   # no product page, sitemap or feed is near this: a bigger body is an error, not data
HOST_DELAY: dict[str, float] = {}   # stricter per-host spacing, e.g. Shopify allows ~1 request/min per IP
HOST_GROUP: dict[str, str] = {}     # hosts that share one rate limit (all Shopify shops) are spaced as one
DEADLINE: float | None = None        # time.monotonic() after which no request may start (set by run.py for the stores)
MAX_REDIRECTS = 5
ROBOTS_CACHE = Path("data/robots_cache.json")
ROBOTS_TTL = timedelta(hours=24)


class Blocked(Exception):
    """robots.txt disallows the URL, or the site refuses automated access (401/403/429)."""


class OutOfTime(Blocked):
    """The run's time for reading stores is up. A Blocked, so a reader stops the store instead of skipping the page."""


_URL = re.compile(r"([a-z][a-z0-9+.-]*)://([^/\s'\"<>]+)[^\s'\"<>)]*", re.IGNORECASE)
_PATH = re.compile(r"(\burl[:=] ?)/[^\s'\"<>)]*")   # urllib3: "Max retries exceeded with url: /path?token=..."


def redact(text: str) -> str:
    """Exception text for the public Actions log: every URL keeps only its scheme and host (scheme://host/[redacted]),
    so a secret path or query (a feed token, the Telegram bot's) never shows."""
    return _PATH.sub(r"\1/[redacted]", _URL.sub(r"\1://\2/[redacted]", text))


def log_safe(text) -> str:
    """Text from a store page for the public log: one line of at most 300 characters without control characters, so it
    can't start a line of its own (GitHub runs `::command::` lines) or restyle a terminal."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", str(text))[:300]


def same_site(url: str | None, site: str) -> bool:
    """Is `url` an https address on the host of `site` (with or without "www.") or a subdomain of it?"""
    try:
        u, home = urlsplit(url or ""), urlsplit(site)
        host, own = ((x.hostname or "").lower().removeprefix("www.") for x in (u, home))
    except ValueError:
        return False
    return u.scheme == "https" and bool(own) and (host == own or host.endswith("." + own))


def _robots_text(host: str) -> str:
    """robots.txt, cached on disk for a day: on rate-limited stores every saved request counts."""
    hit = jsoncache.read(ROBOTS_CACHE).get(host)
    if hit and datetime.now(UTC) - datetime.fromisoformat(hit["fetched"]) < ROBOTS_TTL:
        return hit["text"]
    try:
        _wait(urlparse(host).netloc)
        r = follow(_session, host + "/robots.txt", timeout=20)
        text = r.text if r.ok else ""
        if r.status_code == 429:
            return ""   # rate limited: don't cache, try again next run
    except OutOfTime:
        raise
    except (requests.RequestException, Blocked):
        return ""
    jsoncache.put(ROBOTS_CACHE, host, {"text": text, "fetched": datetime.now(UTC).isoformat(timespec="seconds")})
    return text


def robots_rules(text: str, agent: str = USER_AGENT) -> list[tuple[bool, str]]:
    """(allow, path pattern) rules that apply to us: the groups naming our product token ("pricecheckerbot"), else
    the `*` group. Read as search engines do (RFC 9309): Python's urllib.robotparser takes `*` literally, so a rule
    like Giztop's `Disallow: /*?p=` never matched."""
    groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (x.strip() for x in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if not groups or groups[-1][1]:   # a user-agent line after rules starts a new group
                groups.append(([], []))
            groups[-1][0].append(value.lower())
        elif key in ("allow", "disallow") and groups:
            groups[-1][1].append((key == "allow", value))
    token = agent.split("/")[0].lower()
    mine = [g for g in groups if any(a != "*" and a in token for a in g[0])]
    return [r for g in (mine or [g for g in groups if "*" in g[0]]) for r in g[1]]


def _pattern(path: str) -> re.Pattern:
    """A robots.txt path: `*` = any characters, a final `$` = end of the URL, everything else literal."""
    end = path.endswith("$")
    return re.compile("".join(".*" if c == "*" else re.escape(c) for c in path.rstrip("$")) + ("$" if end else ""))


def robots_allow(rules: list[tuple[bool, str]], path: str) -> bool:
    """The longest matching rule decides; Allow wins a tie; an empty `Disallow:` matches nothing."""
    best, ok = -1, True
    for allow, pat in rules:
        if pat and _pattern(pat).match(path) and (len(pat) > best or (len(pat) == best and allow)):
            best, ok = len(pat), allow
    return ok


def allowed(url: str) -> bool:
    u = urlparse(url)
    host = u.scheme + "://" + u.netloc
    if host not in _robots:
        _robots[host] = robots_rules(_robots_text(host))
    return robots_allow(_robots[host], (u.path or "/") + (f"?{u.query}" if u.query else ""))


def _wait(host: str) -> None:
    key = HOST_GROUP.get(host, host)
    wait = HOST_DELAY.get(host, MIN_DELAY_SEC) - (time.monotonic() - _last_hit.get(key, 0))
    if DEADLINE is not None and time.monotonic() + max(wait, 0) > DEADLINE:
        raise OutOfTime(f"{host}: the time for reading stores was up before every page was read")
    if wait > 0:
        time.sleep(wait)
    _last_hit[key] = time.monotonic()


def follow(session: requests.Session, url: str, **kw) -> requests.Response:
    """session.get, with redirects followed only within the site asked: a store page must not send the bot (and what it
    then reads as that store's prices) to another host, plain http or an address inside GitHub's network."""
    at = url
    for _ in range(MAX_REDIRECTS + 1):
        r = session.get(at, allow_redirects=False, **kw)
        if not r.is_redirect:
            return r
        target = urljoin(at, r.headers["Location"])
        r.close()
        if not same_site(target, url):
            raise Blocked(f"{urlparse(url).netloc} redirects to another site ({log_safe(urlparse(target).netloc)}): not followed")
        at, kw = target, {k: v for k, v in kw.items() if k != "params"}   # the target names its own query
    raise requests.TooManyRedirects(f"{urlparse(url).netloc}: more than {MAX_REDIRECTS} redirects")


class TooLarge(requests.RequestException):
    """The body passed MAX_BYTES: the download was stopped."""


def capped_get(url: str, max_bytes: int = MAX_BYTES, timeout: float = 30, **kw) -> requests.Response:
    """A GET (see follow), streamed and stopped past max_bytes (a hostile or broken server can't stall or fill memory with
    an endless body; the timeout, 30 s by default, is per read, not total). Returns the response with its body read, as usual."""
    r = follow(_session, url, timeout=timeout, stream=True, **kw)
    try:
        if int(r.headers.get("Content-Length") or 0) > max_bytes:
            raise TooLarge(f"{urlparse(url).netloc}: body of {r.headers['Content-Length']} bytes is over the {max_bytes}-byte limit")
        body = bytearray()
        for chunk in r.iter_content(64 * 1024):
            body += chunk
            if len(body) > max_bytes:
                raise TooLarge(f"{urlparse(url).netloc}: body over the {max_bytes}-byte limit, download stopped")
    finally:
        r.close()
    r._content = bytes(body)   # what requests itself sets once a streamed body is read
    r._content_consumed = True
    return r


def get(url: str, *, retries: int = 2, respect_robots: bool = True, **kw) -> requests.Response:
    if respect_robots:   # judged on the URL as requested, query (`params`) included
        full = requests.Request("GET", url, params=kw["params"]).prepare().url if kw.get("params") else url
        if not allowed(full):
            raise Blocked(f"robots.txt disallows {full}")
    host = urlparse(url).netloc
    for attempt in range(retries + 1):
        _wait(host)
        try:
            r = capped_get(url, **kw)
        except TooLarge:
            raise
        except requests.RequestException:
            if attempt == retries:
                raise
            continue
        # rate limited: back off and try again - except on hosts with strict spacing (Shopify), where every retry
        # inside the penalty window seems to extend it; those wait for the next hourly run instead
        if r.status_code == 429 and attempt < retries and host not in HOST_DELAY:
            retry_after = r.headers.get("Retry-After", "")
            time.sleep(min(int(retry_after) if retry_after.isdigit() else 20 * (attempt + 1), 90))
            continue
        if r.status_code in (401, 403, 429):
            raise Blocked(f"{r.status_code} from {host} - the site refuses or rate-limits automated access; use its affiliate feed/API")
        if r.status_code >= 500 and attempt < retries:
            continue
        r.raise_for_status()
        return r
    raise RuntimeError("unreachable")
