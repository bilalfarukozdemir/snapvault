import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, internet_archive
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://archive.org/details/sample-item"
FIXTURE = Path(__file__).parent / "fixtures" / "internet_archive.json"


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


def run(tmp_path, result, url=URL):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "internet_archive"
    return note, render_blocks(note.blocks), http.calls


@pytest.mark.parametrize(
    "url,identifier",
    [
        (URL, "sample-item"),
        (URL + "/", "sample-item"),
        ("https://www.archive.org/details/sample-item", "sample-item"),
        (URL + "?foo=bar", "sample-item"),
    ],
)
def test_item(tmp_path, url, identifier):
    note, body, calls = run(tmp_path, FIXTURE.read_text(), url)
    assert calls == [(f"https://archive.org/metadata/{identifier}", None)]
    assert note.title == "Sample Story"
    assert note.warnings == []
    assert "Creator: Example Author, Second Author" in body
    assert "Date: 1925" in body
    assert "A short **description** with a [link](<https://example.org/story>)." in body
    assert note.metadata == {"creator": ["Example Author", "Second Author"], "date": ["1925"]}


def test_string_fields(tmp_path):
    item = {
        "metadata": {
            "title": "Only Title",
            "creator": "Single Author",
            "date": "1999",
            "description": "Plain description",
        }
    }
    note, body, _ = run(tmp_path, json.dumps(item))
    assert note.title == "Only Title"
    assert body == "Creator: Single Author\n\nDate: 1999\n\nPlain description"
    assert note.metadata == {"creator": ["Single Author"], "date": ["1999"]}


def test_item_with_only_title(tmp_path):
    note, body, _ = run(tmp_path, json.dumps({"metadata": {"title": ["T"]}}))
    assert note.title == "T"
    assert body == f"[Open on Internet Archive](<{URL}>)"
    assert note.metadata == {}


@pytest.mark.parametrize(
    "url",
    [
        "https://archive.org/",
        "https://archive.org/details/",
        "https://archive.org/details",
        "https://archive.org/details/sample-item/transcribe",
        "https://archive.org/search?q=x",
        "https://example.org/details/sample-item",
    ],
)
def test_other_pages_do_not_match(url):
    assert not internet_archive.matches({"kind": "url", "url": url})
    assert not internet_archive.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize(
    "result,warning",
    [
        (OSError("offline"), "fetch failed: network error"),
        ("not json", "parse failed: invalid item metadata"),
        ("[]", "parse failed: invalid item metadata"),
        ("{}", "parse failed: invalid item metadata"),
        ('{"metadata": {}}', "parse failed: invalid item metadata"),
        ('{"metadata": {"title": 42}}', "parse failed: invalid item metadata"),
        ('{"metadata": "x"}', "parse failed: invalid item metadata"),
    ],
)
def test_fallback(tmp_path, result, warning):
    note, body, _ = run(tmp_path, result)
    assert (note.title, body) == (fallback_title(URL), f"[Open on Internet Archive](<{URL}>)")
    assert note.warnings == [warning]
