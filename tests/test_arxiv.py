from pathlib import Path

import pytest

from snapvault.extractors import arxiv, extract
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://arxiv.org/abs/1706.03762"
FIXTURE = Path(__file__).parent / "fixtures" / "arxiv.xml"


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
    assert source == "arxiv"
    return note, render_blocks(note.blocks), http.calls


@pytest.mark.parametrize(
    "url,identifier",
    [
        (URL, "1706.03762"),
        (URL + "v7", "1706.03762v7"),
        ("https://arxiv.org/pdf/1706.03762", "1706.03762"),
        ("https://arxiv.org/pdf/1706.03762v7.pdf", "1706.03762v7"),
        (URL + "/", "1706.03762"),
        ("https://www.arxiv.org/abs/1706.03762", "1706.03762"),
        ("https://arxiv.org/abs/hep-th/9901001", "hep-th/9901001"),
    ],
)
def test_paper(tmp_path, url, identifier):
    note, body, calls = run(tmp_path, FIXTURE.read_text(), url)
    assert calls == [("https://export.arxiv.org/api/query", {"id_list": identifier})]
    assert note.title == "Sample Paper Title"
    assert note.warnings == []
    assert (
        body
        == "Authors: Example Author, Second Author\n\nThis is a sample abstract with two lines."
    )
    assert note.metadata == {"authors": ["Example Author", "Second Author"]}


def test_paper_without_authors(tmp_path):
    xml = (
        '<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
        "<title>T</title><summary>S</summary></entry></feed>"
    )
    note, body, _ = run(tmp_path, xml)
    assert note.title == "T"
    assert body == "S"
    assert note.metadata == {}


@pytest.mark.parametrize(
    "url",
    [
        "https://arxiv.org/",
        "https://arxiv.org/list/cs.AI/recent",
        "https://arxiv.org/abs/",
        "https://arxiv.org/html/1706.03762",
        "https://example.org/abs/1706.03762",
    ],
)
def test_other_pages_do_not_match(url):
    assert not arxiv.matches({"kind": "url", "url": url})
    assert not arxiv.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize(
    "result,warning",
    [
        (OSError("offline"), "fetch failed: network error"),
        ("not xml", "parse failed: invalid paper metadata"),
        (
            '<feed xmlns="http://www.w3.org/2005/Atom"></feed>',
            "parse failed: invalid paper metadata",
        ),
        (
            '<feed xmlns="http://www.w3.org/2005/Atom"><entry><title> </title></entry></feed>',
            "parse failed: invalid paper metadata",
        ),
    ],
)
def test_fallback(tmp_path, result, warning):
    note, body, _ = run(tmp_path, result)
    assert (note.title, body) == (fallback_title(URL), f"[Open on arXiv](<{URL}>)")
    assert note.warnings == [warning]
