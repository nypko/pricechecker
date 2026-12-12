from pricechecker import specpages

SHEETS = {"phone-a": {"sources": {"global": {"url": "https://brand.example/a"}}}}
LONG = "\n".join(f"<p>Spec line number {i} with a value</p>" for i in range(40))


def test_page_text_strips_scripts_and_blank_lines():
    html = "<html><head><style>p{}</style><script>var x=1;</script></head><body><p>  Chip </p>\n\n<div> </div><li>Snapdragon<b>8</b></li></body></html>"
    assert specpages.page_text(html) == "Chip\nSnapdragon\n8"


def _setup(tmp_path, old_html):
    snaps = tmp_path / "snaps"
    snaps.mkdir()
    (snaps / "phone-a-global.txt").write_text(specpages.page_text(old_html))
    return snaps, tmp_path / "report.md"


def test_watch_reports_changed_text_only(tmp_path):
    snaps, report = _setup(tmp_path, LONG + "<p>Updated 12</p>")
    # same text, only a counter digit line differs -> no report
    specpages.watch(snaps, report, SHEETS, lambda url: LONG + "<p>Updated 12</p><p>345</p>")
    assert not report.exists()
    # a changed spec line -> reported with the phone
    specpages.watch(snaps, report, SHEETS, lambda url: LONG.replace("number 3 ", "number three ") + "<p>Updated 12</p>")
    assert "phone-a" in report.read_text() and "number three" in report.read_text()


def test_watch_by_hand_only_writes_no_report(tmp_path):
    snaps, report = _setup(tmp_path, LONG)
    specpages.watch(snaps, report, SHEETS, lambda url: "<html><body><div id=app></div><script>x</script></body></html>")
    assert not report.exists()


def test_watch_by_hand_pages_ride_along_with_a_real_change(tmp_path):
    snaps, report = _setup(tmp_path, LONG)
    (snaps / "phone-b-global.txt").write_text(specpages.page_text(LONG))
    sheets = {**SHEETS, "phone-b": {"sources": {"global": {"url": "https://brand.example/b"}}}}
    fetch = lambda url: LONG.replace("number 3 ", "number three ") if url.endswith("/a") else "<html></html>"
    specpages.watch(snaps, report, sheets, fetch)
    text = report.read_text()
    assert "number three" in text and "check by hand" in text and "phone-b" in text


def test_fetch_saves_what_the_watch_will_see(tmp_path, monkeypatch):
    monkeypatch.setattr(specpages.shutil, "which", lambda n: "/usr/bin/chromium")
    monkeypatch.setattr(specpages.specs, "load", lambda: SHEETS)
    monkeypatch.setattr(specpages, "_get", lambda url: LONG)
    (path,) = specpages.fetch("phone-a", "global", tmp_path)
    assert path.read_text() == specpages.page_text(LONG) + "\n"


def test_get_reads_utf8_pages_that_name_no_charset(monkeypatch):
    """honor.com/cn sends text/html with no charset; requests would read it as Latin-1 and garble every Chinese line."""
    import requests
    from pricechecker import specpages

    def fake(body: bytes, ctype: str):
        r = requests.Response()
        r.status_code, r._content, r.headers["Content-Type"] = 200, body, ctype
        r.encoding = requests.utils.get_encoding_from_headers(r.headers)   # as requests' adapter sets it
        return lambda url: r

    page = "<html><body><p>网络制式</p></body></html>".encode()
    monkeypatch.setattr(specpages.http, "capped_get", fake(page, "text/html"))
    assert "网络制式" in specpages._get("https://x.test/")
    gbk = '<html><head><meta charset="gbk"></head><body><p>网络制式</p></body></html>'.encode("gbk")
    monkeypatch.setattr(specpages.http, "capped_get", fake(gbk, "text/html"))
    assert "网络制式" in specpages._get("https://x.test/")
    monkeypatch.setattr(specpages.http, "capped_get", fake("café".encode("latin-1"), "text/html; charset=ISO-8859-1"))
    assert specpages._get("https://x.test/") == "café"   # a charset the server names still wins
