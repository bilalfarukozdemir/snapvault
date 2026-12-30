import re
from urllib.parse import quote, urlsplit

from snapvault.extractors.article import ArticleParser, blocks
from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
ITEM = re.compile(r"/details/([A-Za-z0-9_.-]+)/?")


def item_id(url):
    """Return the archive.org identifier for an item details page, or None."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.hostname not in {"archive.org", "www.archive.org"}:
        return None
    match = ITEM.fullmatch(parts.path)
    return match[1] if match else None


def matches(capture):
    return capture["kind"] == "url" and item_id(capture["url"]) is not None


def _values(value):
    """Read a metadata field that may be a string or a list of strings."""
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, list):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def extract(capture, ctx):
    url = capture["url"]
    identifier = item_id(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on Internet Archive", url)])])
    try:
        fetched = ctx.get(f"https://archive.org/metadata/{quote(identifier, safe='')}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        payload = fetched.json()
        if not isinstance(payload, dict):
            raise TypeError("unexpected metadata payload")
        metadata = payload.get("metadata")
        if not isinstance(metadata, dict):
            raise TypeError("missing item metadata")
        titles = _values(metadata.get("title"))
        if not titles:
            raise ValueError("missing item title")
        title = titles[0]
        creators = _values(metadata.get("creator"))
        dates = _values(metadata.get("date"))
        descriptions = _values(metadata.get("description"))

        body = []
        if creators:
            body.append(Paragraph([Text(f"Creator: {', '.join(creators)}")]))
        if dates:
            body.append(Paragraph([Text(f"Date: {', '.join(dates)}")]))
        for description in descriptions:
            parser = ArticleParser()
            parser.feed(description)
            parser.close()
            body.extend(blocks(parser.root.children, url))
        if not body:
            body.append(Paragraph([Link("Open on Internet Archive", url)]))

        metadata_out = {}
        if creators:
            metadata_out["creator"] = creators
        if dates:
            metadata_out["date"] = dates
        return Note(title, body, metadata_out)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid item metadata")
        return fallback
