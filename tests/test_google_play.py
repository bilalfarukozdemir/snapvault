import json
from pathlib import Path

import pytest
import requests

from snapvault.extractors import extract, google_play
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://play.google.com/store/apps/details?id=org.mozilla.firefox"
FIXTURE = Path(__file__).parent / "fixtures" / "google_play.html"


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
    assert source == "google_play"
    assert http.calls == [(url, None)]
    return note, render_blocks(note.blocks)


def page(data):
    return f"<html><head><script type=\"application/ld+json\">{json.dumps(data)}</script></head></html>"


def fixture(**changes):
    return FIXTURE.read_text().replace(
        '"Sample App", "description"',
        f'{json.dumps(changes.pop("name", "Sample App"))}, "description"',
    ) if changes else FIXTURE.read_text()


@pytest.mark.parametrize("url", [
    URL,
    URL + "/",
    "https://play.google.com/store/apps/details?id=org.mozilla.firefox&hl=fr",
    "https://www.play.google.com/store/apps/details?id=org.mozilla.firefox",
])
def test_app(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "Sample App"
    assert note.metadata == {
        "developer": "Example Developer",
        "category": "Productivity",
        "rating": "4.6",
    }
    assert "A sample app for organizing notes and tasks." in body
    assert "Developer: Example Developer" in body
    assert "Category: Productivity" in body
    assert "Rating: 4.6" in body
    assert f"[Open on Google Play](<{url}>)" in body
    assert note.warnings == []


@pytest.mark.parametrize("url", [
    "https://play.google.com/store/apps/details",
    "https://play.google.com/store/apps/details?id=",
    "https://play.google.com/store/apps",
    "https://play.google.com/store/apps/details/extra?id=org.mozilla.firefox",
    "https://example.org/store/apps/details?id=org.mozilla.firefox",
    "https://play.google.com.example.org/store/apps/details?id=org.mozilla.firefox",
    "https://example.org@play.google.com/store/apps/details?id=org.mozilla.firefox",
    "https://play.google.com:1234/store/apps/details?id=org.mozilla.firefox",
    "ftp://play.google.com/store/apps/details?id=org.mozilla.firefox",
])
def test_other_pages_do_not_match(url):
    assert not google_play.matches({"kind": "url", "url": url})
    assert not google_play.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("result,warning", [
    (http_error(403), "fetch failed: HTTP 403"),
    (http_error(404), "fetch failed: HTTP 404"),
    (OSError("offline"), "fetch failed: network error"),
    ("<html><body>No data</body></html>", "parse failed: invalid app metadata"),
    ("<script type=\"application/ld+json\">not json</script>", "parse failed: invalid app metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open on Google Play](<{URL}>)"
    assert note.warnings == [warning]


@pytest.mark.parametrize("data", [
    {"@type": "SoftwareApplication", "name": "Sample App"},
    {"@type": "SoftwareApplication", "name": "", "description": "x",
     "applicationCategory": "Tools", "author": {"name": "Dev"}},
    {"@type": "SoftwareApplication", "name": "Sample App", "description": "x",
     "applicationCategory": "Tools", "author": []},
    {"@type": "SoftwareApplication", "name": "Sample App", "description": "x",
     "applicationCategory": "", "author": {"name": "Dev"}},
    {"@type": "SoftwareApplication", "name": "Sample App", "description": 42,
     "applicationCategory": "Tools", "author": {"name": "Dev"}},
    {"@type": "Thing", "name": "Sample App", "description": "x",
     "applicationCategory": "Tools", "author": {"name": "Dev"}},
    [],
])
def test_invalid_app_metadata(tmp_path, data):
    note, body = run(tmp_path, page(data))
    assert note.title == fallback_title(URL)
    assert body == f"[Open on Google Play](<{URL}>)"
    assert note.warnings == ["parse failed: invalid app metadata"]


@pytest.mark.parametrize("rating,expected", [
    ("4.6", "4.6"),
    (4, "4.0"),
    (4.26, "4.3"),
    ("bad", None),
    (True, None),
    (-1, None),
    (6, None),
])
def test_rating_formatting(tmp_path, rating, expected):
    data = {
        "@type": "SoftwareApplication", "name": "Sample App", "description": "Short text.",
        "applicationCategory": "Tools", "author": {"@type": "Person", "name": "Dev"},
        "aggregateRating": {"ratingValue": rating, "ratingCount": 10},
    }
    note, body = run(tmp_path, page(data))
    if expected is None:
        assert "Rating:" not in body
        assert "rating" not in note.metadata
    else:
        assert f"Rating: {expected}" in body
        assert note.metadata["rating"] == expected


def test_missing_rating_is_allowed(tmp_path):
    data = {
        "@type": "SoftwareApplication", "name": "Sample App", "description": "Short text.",
        "applicationCategory": "Tools", "author": {"@type": "Organization", "name": "Dev"},
    }
    note, body = run(tmp_path, page(data))
    assert note.title == "Sample App"
    assert note.metadata == {"developer": "Dev", "category": "Tools"}
    assert "Rating:" not in body
    assert note.warnings == []


def test_graph_and_string_author(tmp_path):
    data = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebSite", "name": "Google Play"},
        {"@type": "MobileApplication", "name": "Graph App", "description": "From graph.",
         "applicationCategory": "Games", "author": "Graph Developer",
         "aggregateRating": {"ratingValue": "3.95"}},
    ]}
    note, body = run(tmp_path, page(data))
    assert note.title == "Graph App"
    assert note.metadata == {"developer": "Graph Developer", "category": "Games", "rating": "4.0"}
    assert "From graph." in body


def test_description_is_rendered_as_literal_text(tmp_path):
    data = {
        "@type": "SoftwareApplication", "name": "Sample App",
        "description": "<b>test</b> [link](javascript:alert(1))",
        "applicationCategory": "Tools", "author": {"name": "Dev"},
    }
    note, body = run(tmp_path, page(data))
    assert "<b>" not in body
    assert "&lt;b&gt;" in body
    assert "[link](javascript:" not in body
    assert note.warnings == []
