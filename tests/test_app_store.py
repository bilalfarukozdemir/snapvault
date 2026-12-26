import json
import shutil
from pathlib import Path

import pytest
import requests
import yaml

from snapvault.capture import create_capture
from snapvault.extractors import app_store, extract
from snapvault.models import Context, fallback_title
from snapvault.processor import process
from snapvault.render import render_blocks

URL = "https://apps.apple.com/us/app/sample-app/id123456789"
FIXTURE = Path(__file__).parent / "fixtures" / "app_store.json"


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


def run(tmp_path, result, url=URL, country="us", **extra):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "app_store"
    assert http.calls == [
        ("https://itunes.apple.com/lookup", {"id": "123456789", "country": country, **extra})
    ]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url,country,extra", [
    (URL, "us", {}),
    (URL + "/", "us", {}),
    ("https://apps.apple.com/app/id123456789", "us", {}),
    ("https://apps.apple.com/app/sample-app/id123456789", "us", {}),
    ("https://apps.apple.com/tr/app/id123456789?l=tr", "tr", {"lang": "tr_tr"}),
    ("https://apps.apple.com/GB/app/sample-app/id123456789?ct=test", "gb", {}),
])
def test_app(tmp_path, url, country, extra):
    note, body = run(tmp_path, FIXTURE.read_text(), url, country, **extra)
    assert note.title == "Sample App"
    assert note.metadata == {"developer": "Example Developer", "genre": "Productivity"}
    assert "A sample app for organizing notes &amp; tasks." in body
    assert "Works offline." in body
    assert "Developer: Example Developer" in body
    assert "Genre: Productivity" in body
    assert f"[Open in App Store](<{url}>)" in body
    assert note.warnings == []


@pytest.mark.parametrize("url", [
    "https://apps.apple.com/us/app/",
    "https://apps.apple.com/us/app/example/idabc",
    "https://apps.apple.com/us/app/example/id0",
    "https://apps.apple.com/us/app/example/id123456789/reviews",
    "https://apps.apple.com/usa/app/id123456789",
    "https://apps.apple.com/u1/app/id123456789",
    "https://apps.apple.com/us/genre/example/id123456789",
    "https://example.org/us/app/example/id123456789",
    "https://apps.apple.com.example.org/us/app/example/id123456789",
    "https://example.org@apps.apple.com/us/app/id123456789",
    "https://apps.apple.com:1234/us/app/id123456789",
    "https://apps.apple.com:bad/us/app/id123456789",
    "ftp://apps.apple.com/us/app/id123456789",
])
def test_other_pages_do_not_match(url):
    assert not app_store.matches({"kind": "url", "url": url})
    assert not app_store.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("result,warning", [
    (http_error(403), "fetch failed: HTTP 403"),
    (http_error(404), "fetch failed: HTTP 404"),
    (OSError("offline"), "fetch failed: network error"),
    ('{"resultCount": 0, "results": []}', "parse failed: invalid app metadata"),
    ('{"resultCount": 1, "results": []}', "parse failed: invalid app metadata"),
    ('{"resultCount": 1, "results": [42]}', "parse failed: invalid app metadata"),
    ('{"resultCount": true, "results": [{}]}', "parse failed: invalid app metadata"),
    ('{"resultCount": 1, "results": {}}', "parse failed: invalid app metadata"),
    ("[]", "parse failed: invalid app metadata"),
    ("not json", "parse failed: invalid app metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open in App Store](<{URL}>)"
    assert note.warnings == [warning]


@pytest.mark.parametrize("key,value", [
    ("trackName", ""),
    ("trackName", 42),
    ("artistName", None),
    ("primaryGenreName", []),
    ("description", {}),
    ("trackId", 999999999),
])
def test_invalid_app_metadata(tmp_path, key, value):
    payload = json.loads(FIXTURE.read_text())
    payload["results"][0][key] = value
    note, body = run(tmp_path, json.dumps(payload))
    assert note.title == fallback_title(URL)
    assert body == f"[Open in App Store](<{URL}>)"
    assert note.warnings == ["parse failed: invalid app metadata"]


def test_description_is_rendered_as_literal_text(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    payload["results"][0]["description"] = "<script>test</script> [link](javascript:alert(1))"
    note, body = run(tmp_path, json.dumps(payload))
    assert "<script>" not in body
    assert "&lt;script&gt;" in body
    assert "[link](javascript:" not in body
    assert note.warnings == []


def test_app_store_capture_produces_a_markdown_note(tmp_path):
    shutil.copytree(Path(__file__).resolve().parents[1] / "templates", tmp_path / "templates")
    folder = create_capture(tmp_path, url=URL)
    http = HTTP(FIXTURE.read_text())
    assert process(tmp_path, http=http) == 0
    assert http.calls == [("https://itunes.apple.com/lookup", {"id": "123456789", "country": "us"})]
    assert not folder.exists()
    note, = (tmp_path / "notes").glob("*.md")
    assert note.name.endswith("-sample-app.md")
    _, frontmatter, body = note.read_text().split("---", 2)
    data = yaml.safe_load(frontmatter)
    assert data["source_type"] == "app_store"
    assert data["metadata"] == {"developer": "Example Developer", "genre": "Productivity"}
    assert "# Sample App" in body
    assert "Works offline." in body
