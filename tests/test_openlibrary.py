import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, openlibrary
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://openlibrary.org/works/OL45804W/Sample_Work"
FIXTURE = Path(__file__).parent / "fixtures" / "openlibrary.json"


class Response:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class HTTP:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        result = self.routes.get(url, result_missing)
        if isinstance(result, Exception):
            raise result
        return Response(result)


def result_missing(url):
    raise AssertionError(f"unexpected URL {url}")


def routes(work, authors=None, wid="OL45804W"):
    table = {f"https://openlibrary.org/works/{wid}.json": work}
    for key, value in (authors or {}).items():
        table[f"https://openlibrary.org{key}.json"] = value
    return table


def run(tmp_path, work, authors=None, url=URL, wid="OL45804W"):
    http = HTTP(routes(work, authors, wid))
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "openlibrary"
    return note, render_blocks(note.blocks), http.calls


def test_work(tmp_path):
    note, body, calls = run(
        tmp_path,
        FIXTURE.read_text(),
        {"/authors/OL1A": '{"name": "First Author"}', "/authors/OL2A": '{"name": "Second Author"}'},
    )
    assert calls == [
        "https://openlibrary.org/works/OL45804W.json",
        "https://openlibrary.org/authors/OL1A.json",
        "https://openlibrary.org/authors/OL2A.json",
    ]
    assert note.title == "Sample Work"
    assert body == "Authors: First Author, Second Author\n\nA short description of the work."
    assert note.metadata == {"authors": ["First Author", "Second Author"]}
    assert note.warnings == []


def test_work_without_slug_and_description_string(tmp_path):
    work = {"title": "Plain Work", "description": "Line one.\nLine two."}
    note, body, calls = run(
        tmp_path, json.dumps(work), url="https://openlibrary.org/works/OL1W", wid="OL1W"
    )
    assert calls == ["https://openlibrary.org/works/OL1W.json"]
    assert note.title == "Plain Work"
    assert body == "Line one.\n\nLine two."
    assert note.metadata == {}


def test_failed_author_keeps_rest(tmp_path):
    note, body, _ = run(
        tmp_path,
        FIXTURE.read_text(),
        {"/authors/OL1A": OSError("offline"), "/authors/OL2A": '{"name": "Second Author"}'},
    )
    assert note.title == "Sample Work"
    assert body == "Authors: Second Author\n\nA short description of the work."
    assert note.metadata == {"authors": ["Second Author"]}
    assert note.warnings == []


@pytest.mark.parametrize(
    "url",
    [
        "https://openlibrary.org/",
        "https://openlibrary.org/works/",
        "https://openlibrary.org/books/OL7353617M",
        "https://openlibrary.org/authors/OL1A",
        "https://openlibrary.org/works/OL45804W/edit",
        "https://example.org/works/OL1W",
    ],
)
def test_other_pages_do_not_match(url):
    assert not openlibrary.matches({"kind": "url", "url": url})
    assert not openlibrary.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize(
    "work,warning",
    [
        ("not json", "parse failed: invalid work metadata"),
        ("[]", "parse failed: invalid work metadata"),
        ('{"error": "notfound"}', "parse failed: invalid work metadata"),
        ('{"title": " "}', "parse failed: invalid work metadata"),
        ('{"title": "Sample", "authors": "x"}', "parse failed: invalid work metadata"),
    ],
)
def test_fallback(tmp_path, work, warning):
    note, body, _ = run(tmp_path, work)
    assert (note.title, body) == (fallback_title(URL), f"[Open on Open Library](<{URL}>)")
    assert note.warnings == [warning]


def test_network_fallback(tmp_path):
    http = HTTP({"https://openlibrary.org/works/OL45804W.json": OSError("offline")})
    note, _ = extract({"kind": "url", "url": URL}, Context(tmp_path, http))
    assert note.title == fallback_title(URL)
    assert note.warnings == ["fetch failed: network error"]
