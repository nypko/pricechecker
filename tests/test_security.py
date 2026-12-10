"""What a hostile or broken store, page or visitor can't do (security check, 2026-12-11). Store pages, sitemaps and
buyer reports are untrusted; the repo, its Actions logs and the site are public."""
import json
import math
import re
from pathlib import Path

import pytest

from pricechecker import http, run, telegram
from pricechecker.models import Offer
from pricechecker.stores import magento, sitemap

RATES = {"rates": {"EUR": 1.0, "USD": 1.16, "GBP": 0.87, "HKD": 9.0}}


def offer(**kw):
    return Offer(**{**dict(store="s", model_id="m", edition="china", storage="12/256", title="Phone", price=900.0, currency="USD",
                           available=True, url="https://s.example/p", prices={"USD": 900.0, "EUR": 780.0}), **kw})


# ---------- one store's bad value can't break the site for every store ----------
@pytest.mark.parametrize("bad", [
    {"price": math.nan}, {"price": math.inf}, {"price": 0.0}, {"price": -50.0}, {"price": 1.0}, {"price": 5e6}, {"price": True}, {"price": "900"},
    {"currency": "XYZ"}, {"currency": "<b>"}, {"currency": None}, {"currency": ["USD"]},
    {"prices": {"USD": math.nan}}, {"prices": {"USD": 900.0, "EUR": 0}}, {"prices": {"USD": 900.0, "EUR": 2.0}}, {"prices": {"XYZ": 900.0}}, {"prices": [900]},
    {"title": None}, {"title": {"a": 1}}, {"title": "x" * 1000}, {"url": None}, {"url": "https://s.example/" + "x" * 3000}, {"storage": '12/256"><img>'},
])
def test_an_impossible_offer_is_refused(bad):
    assert run.refused(offer(**bad), RATES)


def test_real_offers_pass():
    assert run.refused(offer(), RATES) is None
    assert run.refused(offer(prices=None, price=700, currency="EUR"), RATES) is None
    assert run.refused(offer(prices=None, price=9000.0, currency="HKD", storage="base"), RATES) is None


@pytest.mark.live
def test_every_saved_offer_passes():
    rates = json.loads(Path("data/fx.json").read_text())
    for store, st in json.loads(Path("data/latest.json").read_text())["stores"].items():
        for o in st["offers"]:
            assert run.refused(Offer(**o), rates) is None, (store, o)


# ---------- store data can't send the bot to another host ----------
def test_same_site():
    a = "https://www.shop.example/x"
    for ok in ("https://shop.example/y", "https://www.shop.example/", "https://cdn.shop.example/y", "https://SHOP.example/y"):
        assert http.same_site(ok, a), ok
    for bad in ("http://shop.example/y", "https://evil.example/", "https://shop.example.evil.example/", "https://notshop.example/",
                "https://127.0.0.1/", "https://shop.example@evil.example/", "file:///etc/passwd", "//shop.example/y", "", None, "https://[bad/"):
        assert not http.same_site(bad, a), bad


class Answer:
    def __init__(self, status=200, location=None, body=b"ok"):
        self.status_code, self.body, self.closed = status, body, False
        self.headers = {"Location": location} if location else {}
        self.is_redirect = bool(location)

    def iter_content(self, n):
        yield self.body

    def close(self):
        self.closed = True


def served(monkeypatch, answers):
    asked = []

    def get(url, **kw):
        assert kw["allow_redirects"] is False
        asked.append(url)
        return answers[url]
    monkeypatch.setattr(http._session, "get", get)
    return asked


def test_redirects_stay_on_the_stores_site(monkeypatch):
    a = "https://shop.example/a"
    asked = served(monkeypatch, {a: Answer(301, "/b"), "https://shop.example/b": Answer(302, "https://www.shop.example/c"),
                                 "https://www.shop.example/c": Answer(body=b"page")})
    assert http.capped_get(a)._content == b"page" and len(asked) == 3
    for target in ("https://evil.example/", "http://shop.example/b", "http://169.254.169.254/latest", "//evil.example/x"):
        asked = served(monkeypatch, {a: Answer(301, target)})
        with pytest.raises(http.Blocked, match="redirect"):
            http.capped_get(a)
        assert asked == [a]
    served(monkeypatch, {a: Answer(301, a)})
    with pytest.raises(http.requests.RequestException, match="redirects"):
        http.capped_get(a)


def test_sitemaps_only_add_pages_of_their_own_site(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    asked = []
    xml = "".join(f"<url><loc>{u}</loc></url>" for u in ("https://shop.example/phone-x-12gb256gb", "https://evil.example/phone-x-12gb256gb",
                                                         "http://shop.example/phone-x-12gb512gb"))

    def get(url, **kw):
        asked.append(url)
        r = Answer()
        r.text = xml
        return r
    monkeypatch.setattr(http, "get", get)
    sitemap.fetch("shop", {"sitemap_url": "https://shop.example/sitemap.xml"}, [{"id": "phone-x", "name": "Phone X"}])
    assert asked == ["https://shop.example/sitemap.xml", "https://shop.example/phone-x-12gb256gb"]
    index = "<sitemap><loc>https://evil.example/s.xml</loc></sitemap><sitemap><loc>https://shop.example/s1.xml</loc></sitemap>"
    pages = {"https://shop.example/sitemap.xml": index,
             "https://shop.example/s1.xml": "<url><loc>https://evil.example/phone-x.html</loc></url><url><loc>https://shop.example/phone-x.html</loc></url>"}
    asked.clear()

    def get2(url, **kw):
        asked.append(url)
        r = Answer()
        r.text = pages[url]
        return r
    monkeypatch.setattr(http, "get", get2)
    assert magento.sitemap_pages("shop", {"sitemap_url": "https://shop.example/sitemap.xml"}, {"phone-x"}) == {"https://shop.example/phone-x.html": ""}
    assert asked == ["https://shop.example/sitemap.xml", "https://shop.example/s1.xml"]


# ---------- public logs ----------
def test_store_text_in_the_log_is_one_short_line():
    out = http.log_safe("a\n::add-mask::x\r\x1b[31mred b" + "y" * 900)
    assert not re.search(r"[\x00-\x1f\x7f  ]", out) and len(out) <= 300
    assert http.log_safe("https://shop.example/phone-x: 404") == "https://shop.example/phone-x: 404"


def test_the_telegram_token_never_reaches_the_log(monkeypatch, capsys, tmp_path):
    token = "123456789:AAsecretsecretsecret"

    def down(url, **kw):
        raise telegram.requests.ConnectionError(f"HTTPSConnectionPool(host='api.telegram.org', port=443): Max retries exceeded with url: /bot{token}/x")
    monkeypatch.setattr(telegram.requests, "post", down)
    monkeypatch.setattr(telegram.requests, "get", down)
    assert telegram.check(token, "@c", False) == 1 and telegram.welcome(token, "@c", "https://x.example") == 1
    deals = tmp_path / "deals.json"
    deal = {"slug": "a", "name": "A", "eur": 800, "left": "", "edition": "China", "storage": "12/256", "store": "S", "n_stores": 2}
    deals.write_text(json.dumps({"phones": [deal]}))
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"phones": {"a": {"ref": 1000, "left": ""}}}))
    monkeypatch.setattr(telegram, "DEALS", deals)
    monkeypatch.setattr(telegram, "STATE", state)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", token)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "@c")
    assert telegram.main([]) == 0
    out = capsys.readouterr().out
    assert "send failed" in out and "secret" not in out


def test_an_unbelievable_drop_is_not_posted():
    """A store's typo (or a hostile price) must not become an automatic "−80%" post: it waits until the price is back
    in range, and the reference stays what it was."""
    deal = {"slug": "a", "name": "A", "eur": 190, "left": "", "edition": "China", "storage": "12/256", "store": "S", "n_stores": 2}
    drops, new, state = telegram.changes([deal], {"a": {"ref": 1000, "left": ""}})
    assert drops == [] and new == [] and state == {"a": {"ref": 1000, "left": ""}}
    drops, _, state = telegram.changes([{**deal, "eur": 700}], state)
    assert [d["was"] for d in drops] == [1000] and state["a"] == {"ref": 700, "left": ""}


# ---------- pages ----------
def test_json_in_a_script_tag_can_never_open_or_close_one():
    from pricechecker.site.common import script_json
    v = {"a": "</script><script>alert(1)</script><!--<script>"}
    assert "<" not in script_json(v) and json.loads(script_json(v)) == v


# ---------- supply chain ----------
def test_python_and_deploy_tools_are_locked():
    for line in Path("requirements.in").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            assert re.fullmatch(r"[A-Za-z0-9_.-]+==[\w.]+", line.strip()), line
    reqs = re.sub(r"\\\n\s*", " ", re.sub(r"(?m)^\s*#.*\n", "", Path("requirements.txt").read_text())).strip().splitlines()
    assert len(reqs) > 5
    for line in reqs:   # every package pip may install, with the hashes of its files (pip then refuses anything else)
        assert re.match(r"[A-Za-z0-9_.-]+==[\w.]+( ;[^-]+)? +--hash=sha256:[0-9a-f]{64}", line), line
    lock = json.loads(Path("tools/deploy/package-lock.json").read_text())
    for name, p in lock["packages"].items():
        assert not name or (p["resolved"].startswith("https://registry.npmjs.org/") and p["integrity"].startswith("sha512-")), name


def test_the_cloudflare_token_only_meets_the_locked_deploy_tool():
    for f in Path(".github/workflows").glob("*.yml"):
        text = f.read_text()
        assert "wrangler-action" not in text, f   # it installs wrangler's dependencies unlocked, with the token in reach
        for step in re.split(r"\n      - ", text)[1:]:
            if "secrets.CLOUDFLARE_API_TOKEN }}" in step:
                assert "tools/deploy/node_modules/.bin/wrangler pages deploy build" in step and "npm" not in step, (f, step)
        if "wrangler pages deploy" in text:
            assert "npm ci --prefix tools/deploy --ignore-scripts" in text, f
        for block in re.findall(r"run: \|.*?(?=\n      - |\Z)", text, re.DOTALL):
            assert "${{ inputs." not in block and "${{ github.event" not in block, (f, block)
