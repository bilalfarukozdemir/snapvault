import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
HOSTS = {"pubmed.ncbi.nlm.nih.gov", "www.pubmed.ncbi.nlm.nih.gov"}
ARTICLE = re.compile(r"/([0-9]{1,9})/?")
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
ENTITY_DOCTYPE = re.compile(r"<!DOCTYPE[^>]*\[", re.IGNORECASE)


def article_id(url):
    parts = urlsplit(url)
    match = ARTICLE.fullmatch(parts.path) if parts.hostname in HOSTS else None
    return match[1] if match else None


class PubMedParser(HTMLParser):
    """Build a small tree from PubMed XML. XML names are lowercased by HTMLParser."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = {"tag": "root", "attrs": {}, "children": []}
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "attrs": dict(attrs), "children": []}
        self.stack[-1]["children"].append(node)
        self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        node = {"tag": tag, "attrs": dict(attrs), "children": []}
        self.stack[-1]["children"].append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index]["tag"] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.stack[-1]["children"].append(data)


def node_text(node):
    if isinstance(node, str):
        return node
    return "".join(node_text(child) for child in node["children"])


def text_of(node):
    return " ".join(node_text(node).split())


def first(node, tag):
    """The first descendant with the tag, in document order."""
    for child in node["children"]:
        if isinstance(child, str):
            continue
        if child["tag"] == tag:
            return child
        found = first(child, tag)
        if found is not None:
            return found
    return None


def all_nodes(node, tag):
    found = []
    for child in node["children"]:
        if isinstance(child, str):
            continue
        if child["tag"] == tag:
            found.append(child)
        found.extend(all_nodes(child, tag))
    return found


def child(node, tag):
    """The first direct child with the tag."""
    for candidate in node["children"]:
        if isinstance(candidate, dict) and candidate["tag"] == tag:
            return candidate
    return None


def authors_of(root):
    names = []
    for author in all_nodes(root, "author"):
        name = text_of(child(author, "collectivename") or {"children": []})
        if not name:
            last = text_of(child(author, "lastname") or {"children": []})
            fore = text_of(child(author, "forename") or {"children": []})
            name = " ".join(part for part in (fore, last) if part)
        if name:
            names.append(name)
    return names


def journal_of(root):
    journal = first(root, "journal")
    if journal is not None:
        title = child(journal, "title")
        if title is not None and text_of(title):
            return text_of(title)
        abbreviation = child(journal, "isoabbreviation")
        if abbreviation is not None and text_of(abbreviation):
            return text_of(abbreviation)
    medline = first(root, "medlineta")
    return text_of(medline) if medline is not None else ""


def year_of(root):
    for date_tag in ("pubdate", "articledate"):
        for date in all_nodes(root, date_tag):
            year = child(date, "year")
            if year is not None and text_of(year):
                return text_of(year)
            medline = child(date, "medlinedate")
            if medline is not None:
                match = re.search(r"\b([0-9]{4})\b", text_of(medline))
                if match:
                    return match[1]
    return ""


def abstract_of(root):
    abstract = first(root, "abstract")
    if abstract is None:
        return []
    parts = []
    for part in all_nodes(abstract, "abstracttext"):
        text = text_of(part)
        if not text:
            continue
        label = (part["attrs"].get("label") or "").strip()
        parts.append((label, text))
    return parts


def matches(capture):
    return capture["kind"] == "url" and article_id(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on PubMed", url)])])
    try:
        fetched = ctx.get(EFETCH, params={
            "db": "pubmed", "id": article_id(url), "rettype": "abstract", "retmode": "xml",
        })
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        text = fetched.text
        # Never accept a doctype that declares entities; its text could expand to anything.
        if ENTITY_DOCTYPE.search(text):
            raise ValueError("unsupported doctype")
        parser = PubMedParser()
        parser.feed(text)
        parser.close()
        root = parser.root
        title_node = first(root, "articletitle")
        title = text_of(title_node) if title_node is not None else ""
        if not title:
            raise ValueError("Missing title")
        authors, journal, year, abstract = authors_of(root), journal_of(root), year_of(root), abstract_of(root)
        body = []
        if authors:
            body.append(Paragraph([Text(f"Authors: {', '.join(authors)}")]))
        if journal:
            body.append(Paragraph([Text(f"Journal: {journal}")]))
        if year:
            body.append(Paragraph([Text(f"Year: {year}")]))
        for label, part in abstract:
            body.append(Paragraph([Text(f"{label}: {part}" if label else part)]))
        metadata = {key: value for key, value in (
            ("authors", authors), ("journal", journal), ("year", year),
        ) if value}
        return Note(title, body, metadata)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid article metadata")
        return fallback
