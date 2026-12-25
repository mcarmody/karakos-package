"""Tests for lib/gif_search.py. Mocks only, no network.
Run: python3 -m pytest -q lib/test_gif_search.py"""
import io
import json
import logging
import os
import pathlib
import sys
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(os.path.abspath(__file__)).parent))
import gif_search as gs  # noqa: E402

TENOR_HTML = (
    '<html><body>'
    '<img src="https://media.tenor.com/AbC_def-1234AAAAM/hal-9000-one.gif">'
    '<img src="https://media2.tenor.com/XyZ987AAAAM/hal-two.gif">'
    '<img src="https://media.tenor.com/AbC_def-1234AAAAM/hal-9000-one.gif">'
    '<img src="https://media.tenor.com/QQQAAAAS/static.gif">'
    '<img src="https://media.tenor.com/ZZZAAAAM/hal-three.png">'
    '</body></html>'
)
GIPHY_KEY = "SECRETKEY123"
GIPHY_JSON = {
    "data": [
        {
            "slug": "hal-giphy",
            "images": {
                "original": {"url": "https://media.giphy.com/media/g1/giphy.gif"},
                "fixed_width_small_still": {"url": "https://media.giphy.com/media/g1/still.gif"},
            },
        },
        {"slug": "no-original", "images": {}},
    ]
}


class _Resp:
    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    return home


def _write_key(home, text):
    secrets = home / ".karakos" / "secrets"
    secrets.mkdir(parents=True, exist_ok=True)
    (secrets / "giphy-api-key").write_text(text)


def _fake_urlopen(monkeypatch, routes):
    """routes: callable(url_str, headers_or_none) -> bytes, or raises. Records every call."""
    calls = []

    def fake(req, timeout=None):
        url = req.full_url if isinstance(req, urllib.request.Request) else req
        calls.append({"url": url, "timeout": timeout})
        return _Resp(routes(url))

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return calls


def test_slug_building():
    assert gs._slug("HAL 9000!") == "hal-9000"
    assert gs._slug("  access   denied ") == "access-denied"
    assert gs._slug("!!!") == ""


def test_tenor_search_builds_url_and_sends_user_agent(monkeypatch):
    seen = []

    def fake(req, timeout=None):
        seen.append((req.full_url, req.get_header("User-agent"), timeout))
        return _Resp(b"<html></html>")

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    assert gs.tenor_search("HAL 9000!") == []
    assert seen == [("https://tenor.com/search/hal-9000-gifs", "Mozilla/5.0", 10)]


def test_tenor_extraction_dedup_and_aaaac_rewrite(monkeypatch):
    _fake_urlopen(monkeypatch, lambda url: TENOR_HTML.encode())
    out = gs.tenor_search("hal 9000", limit=10)
    assert out == [
        {
            "url": "https://media.tenor.com/AbC_def-1234AAAAC/hal-9000-one.gif",
            "preview": "https://media.tenor.com/AbC_def-1234AAAAM/hal-9000-one.gif",
            "slug": "hal-9000-one",
        },
        {
            "url": "https://media2.tenor.com/XyZ987AAAAC/hal-two.gif",
            "preview": "https://media2.tenor.com/XyZ987AAAAM/hal-two.gif",
            "slug": "hal-two",
        },
    ]


def test_tenor_limit_truncates_preserving_order(monkeypatch):
    _fake_urlopen(monkeypatch, lambda url: TENOR_HTML.encode())
    out = gs.tenor_search("hal", limit=1)
    assert [r["slug"] for r in out] == ["hal-9000-one"]


def test_tenor_network_error_returns_empty_and_warns(monkeypatch, caplog):
    def boom(url):
        raise urllib.error.URLError("offline")

    _fake_urlopen(monkeypatch, boom)
    with caplog.at_level(logging.WARNING, logger="gif_search"):
        assert gs.tenor_search("hal 9000") == []
    assert "tenor search failed" in caplog.text


def test_tenor_http_error_returns_empty(monkeypatch):
    def http_500(url):
        raise urllib.error.HTTPError(url, 500, "boom", {}, io.BytesIO(b""))

    _fake_urlopen(monkeypatch, http_500)
    assert gs.tenor_search("hal 9000") == []


def test_giphy_search_maps_fields_and_params(monkeypatch):
    calls = _fake_urlopen(monkeypatch, lambda url: json.dumps(GIPHY_JSON).encode())
    out = gs.giphy_search("cats", GIPHY_KEY, limit=1)
    assert out == [{
        "url": "https://media.giphy.com/media/g1/giphy.gif",
        "preview": "https://media.giphy.com/media/g1/still.gif",
        "slug": "hal-giphy",
    }]
    url = calls[0]["url"]
    assert url.startswith("https://api.giphy.com/v1/gifs/search?")
    assert "limit=1" in url and "rating=pg-13" in url and "q=cats" in url
    assert calls[0]["timeout"] == 10


def test_giphy_error_returns_empty_without_leaking_key(monkeypatch, caplog):
    def boom(url):
        raise OSError("connection reset")

    _fake_urlopen(monkeypatch, boom)
    with caplog.at_level(logging.DEBUG, logger="gif_search"):
        assert gs.giphy_search("cats", GIPHY_KEY) == []
    assert GIPHY_KEY not in caplog.text
    assert "api.giphy" not in caplog.text


def test_search_uses_tenor_when_key_file_absent(monkeypatch, tmp_path):
    _home(monkeypatch, tmp_path)
    calls = _fake_urlopen(monkeypatch, lambda url: TENOR_HTML.encode())
    out = gs.search("hal 9000", limit=2)
    assert [r["url"] for r in out][0] == "https://media.tenor.com/AbC_def-1234AAAAC/hal-9000-one.gif"
    assert len(calls) == 1 and calls[0]["url"].startswith("https://tenor.com/search/")


def test_search_uses_tenor_when_key_file_empty(monkeypatch, tmp_path):
    home = _home(monkeypatch, tmp_path)
    _write_key(home, "  \n")
    calls = _fake_urlopen(monkeypatch, lambda url: TENOR_HTML.encode())
    assert gs.search("hal 9000")[0]["slug"] == "hal-9000-one"
    assert all("giphy" not in c["url"] for c in calls)


def test_search_uses_giphy_when_key_present(monkeypatch, tmp_path):
    home = _home(monkeypatch, tmp_path)
    _write_key(home, f"{GIPHY_KEY}\n")

    def routes(url):
        if "giphy" in url:
            return json.dumps(GIPHY_JSON).encode()
        raise AssertionError("tenor must not be called when giphy returns results")

    calls = _fake_urlopen(monkeypatch, routes)
    out = gs.search("cats", limit=1)
    assert out[0]["url"] == "https://media.giphy.com/media/g1/giphy.gif"
    assert len(calls) == 1 and "limit=1" in calls[0]["url"]


def test_search_falls_back_to_tenor_when_giphy_empty(monkeypatch, tmp_path):
    home = _home(monkeypatch, tmp_path)
    _write_key(home, GIPHY_KEY)

    def routes(url):
        if "giphy" in url:
            return json.dumps({"data": []}).encode()
        return TENOR_HTML.encode()

    _fake_urlopen(monkeypatch, routes)
    assert gs.search("hal 9000")[0]["url"].endswith("AAAAC/hal-9000-one.gif")
