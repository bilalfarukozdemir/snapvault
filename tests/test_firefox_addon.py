import json
from pathlib import Path

import pytest
import requests

from snapvault.extractors import extract, firefox_addon
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://addons.mozilla.org/en-US/firefox/addon/ublock-origin/"
FIXTURE = Path(__file__).parent / "fixtures" / "firefox_addon.json"


class Response:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class HTTP:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs.get("params")))
        if isinstance(self.result, Exception):
            raise self.result
        return Response(self.result)


def http_error(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(response=response)


def run(tmp_path, result, url=URL):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "firefox_addon"
    assert http.calls == [
        ("https://addons.mozilla.org/api/v5/addons/addon/ublock-origin/", None)
    ]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url,title,summary", [
    (URL, "Sample Add-on", "A sample add-on for blocking distractions."),
    ("https://addons.mozilla.org/firefox/addon/ublock-origin/", "Sample Add-on",
     "A sample add-on for blocking distractions."),
    ("https://addons.mozilla.org/en-US/firefox/addon/ublock-origin", "Sample Add-on",
     "A sample add-on for blocking distractions."),
    ("https://addons.mozilla.org/fr/firefox/addon/ublock-origin/", "Module complémentaire",
     "Un module complémentaire pour bloquer les distractions."),
    ("https://addons.mozilla.org/de/firefox/addon/ublock-origin/", "Sample Add-on",
     "A sample add-on for blocking distractions."),
    ("https://www.addons.mozilla.org/en-US/firefox/addon/ublock-origin/", "Sample Add-on",
     "A sample add-on for blocking distractions."),
])
def test_addon(tmp_path, url, title, summary):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == title
    assert note.metadata == {"version": "1.60.0", "license": "GPL-3.0", "daily_users": 9000000}
    assert summary in body
    assert "Version: 1.60.0" in body
    assert "License: GPL-3.0" in body
    assert "Daily users: 9,000,000" in body
    assert f"[Open on Firefox Add-ons](<{url}>)" in body
    assert note.warnings == []


def test_untranslated_text_uses_default_locale(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    payload["name"]["fr"] = ""
    del payload["summary"]["fr"]
    note, body = run(tmp_path, json.dumps(payload),
                     "https://addons.mozilla.org/fr/firefox/addon/ublock-origin/")
    assert note.title == "Sample Add-on"
    assert "A sample add-on for blocking distractions." in body


@pytest.mark.parametrize("url", [
    "https://addons.mozilla.org/firefox/addon/",
    "https://addons.mozilla.org/en-US/firefox/addon/ublock-origin/reviews/",
    "https://addons.mozilla.org/en-US/firefox/",
    "https://addons.mozilla.org/en-US/firefox/addon/---",
    "https://example.org/en-US/firefox/addon/ublock-origin/",
    "https://addons.mozilla.org.example.org/firefox/addon/ublock-origin/",
    "https://example.org@addons.mozilla.org/firefox/addon/ublock-origin/",
    "https://addons.mozilla.org:1234/firefox/addon/ublock-origin/",
    "ftp://addons.mozilla.org/firefox/addon/ublock-origin/",
])
def test_other_pages_do_not_match(url):
    assert not firefox_addon.matches({"kind": "url", "url": url})
    assert not firefox_addon.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("result,warning", [
    (http_error(403), "fetch failed: HTTP 403"),
    (http_error(404), "fetch failed: HTTP 404"),
    (OSError("offline"), "fetch failed: network error"),
    ("[]", "parse failed: invalid add-on metadata"),
    ("not json", "parse failed: invalid add-on metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open on Firefox Add-ons](<{URL}>)"
    assert note.warnings == [warning]


@pytest.mark.parametrize("changes", [
    {"name": {}},
    {"name": "Sample Add-on"},
    {"summary": None},
    {"current_version": {}},
    {"current_version": "1.0"},
    {"license": {"name": "   "}},
    {"license": "MIT"},
    {"average_daily_users": -1},
    {"average_daily_users": True},
    {"default_locale": None, "name": {"en-US": ""}},
])
def test_invalid_addon_metadata(tmp_path, changes):
    payload = json.loads(FIXTURE.read_text()) | changes
    note, body = run(tmp_path, json.dumps(payload))
    assert note.title == fallback_title(URL)
    assert body == f"[Open on Firefox Add-ons](<{URL}>)"
    assert note.warnings == ["parse failed: invalid add-on metadata"]


def test_summary_is_rendered_as_literal_text(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    payload["summary"]["en-US"] = "<script>test</script> [link](javascript:alert(1))"
    note, body = run(tmp_path, json.dumps(payload))
    assert "<script>" not in body
    assert "&lt;script&gt;" in body
    assert "[link](javascript:" not in body
    assert note.warnings == []
