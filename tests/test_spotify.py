from pathlib import Path

import pytest
import requests

from snapvault.extractors import extract, spotify
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://open.spotify.com/track/abc123"
FIXTURE = Path(__file__).parent / "fixtures" / "spotify.json"


class Response:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class HTTP:
    """Fake client: serves one body, or raises when given an exception."""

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


def run(tmp_path, result, url=URL, canonical=URL):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "spotify"
    assert http.calls == [("https://open.spotify.com/oembed", {"url": canonical})]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, URL + "/", URL + "?si=tracking", "https://open.spotify.com/intl-tr/track/abc123?si=x",
])
def test_track(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "Sample track"
    assert body == f"[Sample track](<{URL}>)"
    assert note.warnings == []


@pytest.mark.parametrize("url", [
    "https://open.spotify.com/artist/abc123", "https://open.spotify.com/user/abc123",
    "https://open.spotify.com/album/", "https://open.spotify.com/playlist/abc/extra",
    "https://open.spotify.com/track/", "https://open.spotify.com/track/abc/extra",
    "https://example.org/track/abc123",
])
def test_other_pages_do_not_match(url):
    assert not spotify.matches({"kind": "url", "url": url})
    assert not spotify.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("result,warning", [
    (http_error(429), "fetch failed: HTTP 429"),
    (http_error(404), "fetch failed: HTTP 404"),
    (OSError("offline"), "fetch failed: network error"),
    ('{"title": 42}', "parse failed: invalid track metadata"),
    ('{"title": ""}', "parse failed: invalid track metadata"),
    ("[]", "parse failed: invalid track metadata"),
    ("not json", "parse failed: invalid track metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open track](<{URL}>)"
    assert note.warnings == [warning]


@pytest.mark.parametrize("kind", ["album", "episode", "playlist"])
def test_other_kinds(tmp_path, kind):
    canonical = f"https://open.spotify.com/{kind}/abc123"
    url = f"https://open.spotify.com/intl-tr/{kind}/abc123?si=tracking"
    note, body = run(tmp_path, '{"title": "Sample title"}', url, canonical)
    assert (note.title, body) == ("Sample title", f"[Sample title](<{canonical}>)")
    assert note.warnings == []

    note, body = run(tmp_path, "{}", url, canonical)
    assert body == f"[Open {kind}](<{canonical}>)"
    assert note.warnings == [f"parse failed: invalid {kind} metadata"]


SHOW = "https://open.spotify.com/show/abc123"


def run_show(tmp_path, result):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": SHOW + "?si=tracking"}, Context(tmp_path, http))
    assert source == "spotify"
    assert http.calls == [(SHOW, None)]  # oEmbed would give the title of the latest episode.
    return note, render_blocks(note.blocks)


def test_show_has_its_own_title(tmp_path):
    page = '<head><title>x</title><meta property="og:title" content="Tea &amp; Talk"></head><p>Episode 7</p>'
    note, body = run_show(tmp_path, page)
    assert (note.title, body) == ("Tea & Talk", f"[Tea &amp; Talk](<{SHOW}>)")
    assert note.warnings == []


@pytest.mark.parametrize("result,warning", [
    (http_error(404), "fetch failed: HTTP 404"),
    ("<title>Spotify</title><p>Loading</p>", "parse failed: invalid show metadata"),
])
def test_show_fallback(tmp_path, result, warning):
    note, body = run_show(tmp_path, result)
    assert (note.title, body) == (fallback_title(SHOW), f"[Open show](<{SHOW}>)")
    assert note.warnings == [warning]
