from pathlib import Path

import pytest
import requests

from snapvault.extractors import extract, wikipedia
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://en.wikipedia.org/wiki/Sample_article"
FIXTURE = Path(__file__).parent / "fixtures" / "wikipedia_api.json"
TURKISH = Path(__file__).parent / "fixtures" / "wikipedia_api_tr.json"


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


def run(tmp_path, result, url=URL):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "wikipedia"
    (address, params), = http.calls
    assert address == "https://en.wikipedia.org/w/api.php"
    assert params["titles"] == "Sample article"
    assert params["exintro"] == params["explaintext"] == params["redirects"] == "1"
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, URL + "#History", "https://en.m.wikipedia.org/wiki/Sample%20article",
])
def test_introduction(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "Sample article"
    assert body == "First paragraph.\n\nSecond paragraph."
    assert note.warnings == []


@pytest.mark.parametrize("host,edition", [
    ("tr.wikipedia.org", "tr"), ("tr.m.wikipedia.org", "tr"), ("arz.wikipedia.org", "arz"),
    ("simple.wikipedia.org", "simple"), ("zh-min-nan.m.wikipedia.org", "zh-min-nan"),
])
def test_other_languages_use_their_own_api(tmp_path, host, edition):
    http = HTTP(TURKISH.read_text(encoding="utf-8"))
    url = f"https://{host}/wiki/%C3%96rnek_madde"
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "wikipedia"
    (address, params), = http.calls
    assert address == f"https://{edition}.wikipedia.org/w/api.php"
    assert params["titles"] == "\u00d6rnek madde"
    assert note.title == "\u00d6rnek madde"
    assert render_blocks(note.blocks) == "\u0130lk paragraf.\n\n\u0130kinci paragraf."
    assert note.warnings == []


class PageHTTP(HTTP):
    """Fake client: serves one body for the API and another for the page itself."""

    def __init__(self, result, page):
        super().__init__(result)
        self.page = page

    def get(self, url, **kwargs):
        response = super().get(url, **kwargs)
        return response if url.endswith("/w/api.php") else Response(self.page)


@pytest.mark.parametrize("page", [
    '{"ns": 14, "title": "Kategori:X", "extract": "Category introduction."}',
    '{"ns": 14, "title": "Kategori:X", "missing": true}',
    '{"ns": -1, "title": "\u00d6zel:X", "special": true}',
])
def test_translated_namespaces_use_generic_extraction(tmp_path, page):
    url = "https://tr.wikipedia.org/wiki/Kategori:X"
    html = "<head><title>Page title</title></head><body><p>Page text.</p></body>"
    http = PageHTTP(f'{{"query": {{"pages": [{page}]}}}}', html)
    note, _ = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert [address for address, _ in http.calls] == ["https://tr.wikipedia.org/w/api.php", url]
    assert note.title == "Page title"
    assert "Page text." in render_blocks(note.blocks)
    assert "Category introduction." not in render_blocks(note.blocks)


@pytest.mark.parametrize("path,title", [
    ("AC/DC", "AC/DC"), ("Caf%C3%A9", "Caf\u00e9"), ("2001:_A_Space_Odyssey", "2001: A Space Odyssey"),
])
def test_article_titles(path, title):
    assert wikipedia.article_title(f"https://en.wikipedia.org/wiki/{path}") == title


@pytest.mark.parametrize("url", [
    "https://en.wikipedia.org/", "https://en.wikipedia.org/wiki/",
    "https://en.wikipedia.org/w/index.php?title=Sample", "https://en.wikipedia.org/wiki/Special:Random",
    "https://en.wikipedia.org/wiki/File:Sample.png", "https://en.wikipedia.org/wiki/User_talk:Example",
    "https://en.wikipedia.org/wiki/A%7CB", "https://tr.wikipedia.org/wiki/Special:Random",
    "https://www.wikipedia.org/wiki/Sample", "https://m.wikipedia.org/wiki/Sample",
    "https://test.wikipedia.org/wiki/Sample", "https://wikipedia.org/wiki/Sample",
    "https://tr.x.wikipedia.org/wiki/Sample", "https://tr.wikipedia.org.example.org/wiki/Sample",
    "https://tr.wiktionary.org/wiki/Sample",
])
def test_other_pages_use_generic_extraction(url):
    assert not wikipedia.matches({"kind": "url", "url": url})
    assert not wikipedia.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("result,warning", [
    (http_error(429), "fetch failed: HTTP 429"),
    (OSError("offline"), "fetch failed: network error"),
    ('{"query": {"pages": [{"title": "x", "missing": true}]}}', "parse failed: article not found"),
    ('{"query": {"pages": []}}', "parse failed: invalid article metadata"),
    ('{"query": {"pages": [{"title": "x", "extract": ""}]}}', "parse failed: invalid article metadata"),
    ('{"query": {"pages": [{"title": "x", "extract": 42}]}}', "parse failed: invalid article metadata"),
    ('{"error": {"code": "ratelimited"}}', "parse failed: invalid article metadata"),
    ("not json", "parse failed: invalid article metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open article](<{URL}>)"
    assert note.warnings == [warning]
