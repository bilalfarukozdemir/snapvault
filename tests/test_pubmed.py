from pathlib import Path

import pytest

from snapvault.extractors import extract, pubmed
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://pubmed.ncbi.nlm.nih.gov/26017442/"
FIXTURE = Path(__file__).parent / "fixtures" / "pubmed.xml"
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
PARAMS = {"db": "pubmed", "id": "26017442", "rettype": "abstract", "retmode": "xml"}


class Response:
    def __init__(self, text):
        self.text = text
        self.content = text.encode("utf-8")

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


def run(tmp_path, result, url=URL):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "pubmed"
    assert http.calls == [(EFETCH, PARAMS)]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, "https://pubmed.ncbi.nlm.nih.gov/26017442",
    "https://www.pubmed.ncbi.nlm.nih.gov/26017442/?format=pubmed",
])
def test_article(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "A sample paper about & things"
    assert note.metadata == {
        "authors": ["Jane Doe", "Richard Roe", "Sample Consortium"],
        "journal": "Nature",
        "year": "2015",
    }
    assert note.warnings == []
    assert body == (
        "Authors: Jane Doe, Richard Roe, Sample Consortium\n\n"
        "Journal: Nature\n\n"
        "Year: 2015\n\n"
        "BACKGROUND: Why this was studied.\n\n"
        "RESULTS: What was found, with 2 notes."
    )


@pytest.mark.parametrize("url", [
    "https://pubmed.ncbi.nlm.nih.gov/", "https://pubmed.ncbi.nlm.nih.gov/abc",
    "https://pubmed.ncbi.nlm.nih.gov/123/extra", "https://pubmed.ncbi.nlm.nih.gov/1234567890",
    "https://example.org/26017442", "https://pubmed.ncbi.nlm.nih.gov/?term=123",
])
def test_other_pages_do_not_match(url):
    assert not pubmed.matches({"kind": "url", "url": url})
    assert not pubmed.matches({"kind": "text", "text": URL})


def test_no_labels_and_missing_fields(tmp_path):
    xml = (
        "<PubmedArticleSet><PubmedArticle><MedlineCitation><Article>"
        "<ArticleTitle>Only title</ArticleTitle>"
        "<Abstract><AbstractText>Plain abstract.</AbstractText></Abstract>"
        "</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"
    )
    note, body = run(tmp_path, xml)
    assert (note.title, body, note.metadata, note.warnings) == (
        "Only title", "Plain abstract.", {}, [],
    )


def test_medline_date_and_abbreviation_journal(tmp_path):
    xml = (
        "<PubmedArticleSet><PubmedArticle><MedlineCitation><Article>"
        "<Journal><ISOAbbreviation>Nat Rev</ISOAbbreviation><JournalIssue>"
        "<PubDate><MedlineDate>2015 Jun 12</MedlineDate></PubDate>"
        "</JournalIssue></Journal>"
        "<ArticleTitle>Second title</ArticleTitle>"
        "</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"
    )
    note, body = run(tmp_path, xml)
    assert note.metadata == {"journal": "Nat Rev", "year": "2015"}
    assert body == "Journal: Nat Rev\n\nYear: 2015"


@pytest.mark.parametrize(("result", "warning"), [
    (OSError("offline"), "fetch failed: network error"),
    ("", "parse failed: invalid article metadata"),
    ("not xml", "parse failed: invalid article metadata"),
    ("[]", "parse failed: invalid article metadata"),
    ("<PubmedArticleSet></PubmedArticleSet>", "parse failed: invalid article metadata"),
    (('<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
      "<PubmedArticleSet><PubmedArticle><Article><ArticleTitle>&xxe;</ArticleTitle>"
      "</Article></PubmedArticle></PubmedArticleSet>"),
     "parse failed: invalid article metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert (note.title, body) == (fallback_title(URL), f"[Open on PubMed](<{URL}>)")
    assert note.warnings == [warning]
