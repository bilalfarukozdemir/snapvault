import json
from pathlib import Path

import pytest
import requests

from snapvault.extractors import extract, flathub
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://flathub.org/apps/org.mozilla.firefox"
FIXTURE = Path(__file__).parent / "fixtures" / "flathub.json"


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
    assert source == "flathub"
    assert http.calls == [
        ("https://flathub.org/api/v2/appstream/org.mozilla.firefox", None)
    ]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, URL + "/", URL + "?tab=1",
    "https://flathub.org/en/apps/org.mozilla.firefox",
    "https://www.flathub.org/apps/org.mozilla.firefox",
])
def test_app(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "Firefox"
    assert note.metadata == {
        "developer": "Mozilla",
        "license": "MPL-2.0",
        "homepage": "https://www.mozilla.org/firefox/",
    }
    assert "Fast, Private &amp; Safe Web Browser" in body
    assert "Developer: Mozilla" in body
    assert "License: MPL-2.0" in body
    assert "[Home page](<https://www.mozilla.org/firefox/>)" in body
    assert f"[Open on Flathub](<{url}>)" in body
    assert note.warnings == []


@pytest.mark.parametrize("url", [
    "https://flathub.org/apps/",
    "https://flathub.org/apps/org.mozilla.firefox/install",
    "https://flathub.org/english/apps/org.mozilla.firefox",
    "https://example.org/apps/org.mozilla.firefox",
    "https://flathub.org.example.org/apps/org.mozilla.firefox",
    "https://example.org@flathub.org/apps/org.mozilla.firefox",
    "https://flathub.org:1234/apps/org.mozilla.firefox",
    "ftp://flathub.org/apps/org.mozilla.firefox",
])
def test_other_pages_do_not_match(url):
    assert not flathub.matches({"kind": "url", "url": url})
    assert not flathub.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("result,warning", [
    (http_error(403), "fetch failed: HTTP 403"),
    (http_error(404), "fetch failed: HTTP 404"),
    (OSError("offline"), "fetch failed: network error"),
    ("[]", "parse failed: invalid app metadata"),
    ("not json", "parse failed: invalid app metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open on Flathub](<{URL}>)"
    assert note.warnings == [warning]


@pytest.mark.parametrize("key,value", [
    ("name", ""),
    ("name", 42),
    ("summary", None),
])
def test_invalid_app_metadata(tmp_path, key, value):
    payload = json.loads(FIXTURE.read_text())
    payload[key] = value
    note, body = run(tmp_path, json.dumps(payload))
    assert note.title == fallback_title(URL)
    assert body == f"[Open on Flathub](<{URL}>)"
    assert note.warnings == ["parse failed: invalid app metadata"]


@pytest.mark.parametrize("key", ["project_license", "developer_name"])
def test_missing_optional_fields_keep_the_note(tmp_path, key):
    payload = json.loads(FIXTURE.read_text())
    del payload[key]
    note, body = run(tmp_path, json.dumps(payload))
    assert note.title == "Firefox"
    assert note.warnings == []
    assert body.startswith("Fast, Private &amp; Safe Web Browser")
    assert ("License:" in body) == (key != "project_license")
    assert ("Developer:" in body) == (key != "developer_name")
    assert note.metadata.get(key.replace("project_license", "license").replace("developer_name", "developer")) is None


def test_alternative_home_page_fields(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    del payload["urls"]
    payload["homepage"] = "https://example.org/other"
    note, body = run(tmp_path, json.dumps(payload))
    assert "[Home page](<https://example.org/other>)" in body
    payload = json.loads(FIXTURE.read_text())
    payload["urls"] = {"bugtracker": "https://example.org/issues"}
    note, body = run(tmp_path, json.dumps(payload))
    assert "Home page" not in body
    assert "homepage" not in note.metadata


def test_description_is_rendered_as_literal_text(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    payload["summary"] = "<script>test</script> [link](javascript:alert(1))"
    note, body = run(tmp_path, json.dumps(payload))
    assert "<script>" not in body
    assert "&lt;script&gt;" in body
    assert "[link](javascript:" not in body
    assert note.warnings == []
