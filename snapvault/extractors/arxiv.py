import re
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_ID = r"[A-Za-z0-9.-]+(?:/[A-Za-z0-9.-]+)?(?:v[0-9]+)?"
ABS = re.compile(rf"/(?:abs|pdf)/({ARXIV_ID})(?:\.pdf)?/?")


def paper_id(url):
    """Return the arXiv identifier for an abstract or PDF page, or None."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.hostname not in {"arxiv.org", "www.arxiv.org"}:
        return None
    match = ABS.fullmatch(parts.path)
    return match[1].removesuffix(".pdf") if match else None


def matches(capture):
    return capture["kind"] == "url" and paper_id(capture["url"]) is not None


def _clean(text):
    return " ".join((text or "").split())


def extract(capture, ctx):
    url = capture["url"]
    identifier = paper_id(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on arXiv", url)])])
    try:
        fetched = ctx.get("https://export.arxiv.org/api/query", params={"id_list": identifier})
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        root = ET.fromstring(fetched.text)
        entry = root.find(f"{ATOM}entry")
        if entry is None:
            raise ValueError("missing entry")
        title = _clean(entry.findtext(f"{ATOM}title"))
        if not title:
            raise ValueError("missing title")
        authors = []
        for author in entry.findall(f"{ATOM}author"):
            name = _clean(author.findtext(f"{ATOM}name"))
            if name:
                authors.append(name)
        abstract = _clean(entry.findtext(f"{ATOM}summary"))

        body = []
        if authors:
            body.append(Paragraph([Text(f"Authors: {', '.join(authors)}")]))
        if abstract:
            body.append(Paragraph([Text(abstract)]))
        if not body:
            body.append(Paragraph([Link("Open on arXiv", url)]))
        metadata = {"authors": authors} if authors else {}
        return Note(title, body, metadata)
    except (ET.ParseError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid paper metadata")
        return fallback
