import re
from urllib.parse import quote, urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
WORK = re.compile(r"/works/([A-Za-z0-9]+)(?:/([^/]*))?/?")
# Pages under a work that are actions, not the title slug of the work page.
ACTIONS = {"edit", "history", "delete", "merge", "details"}


def work_id(url):
    """Return the Open Library work ID for a work page, or None."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.hostname not in {"openlibrary.org", "www.openlibrary.org"}:
        return None
    match = WORK.fullmatch(parts.path)
    if not match or (match[2] or "").lower() in ACTIONS:
        return None
    return match[1]


def matches(capture):
    return capture["kind"] == "url" and work_id(capture["url"]) is not None


def _description(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        text = value.get("value")
        if isinstance(text, str):
            return text.strip()
    return ""


def extract(capture, ctx):
    url = capture["url"]
    wid = work_id(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on Open Library", url)])])
    try:
        fetched = ctx.get(f"https://openlibrary.org/works/{quote(wid, safe='')}.json")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        if not isinstance(data, dict):
            raise TypeError("unexpected work payload")
        title = data["title"]
        if not isinstance(title, str) or not title.strip():
            raise ValueError("missing title")
        title = title.strip()
        description = _description(data.get("description"))

        entries = data.get("authors")
        if entries is not None and not isinstance(entries, list):
            raise TypeError("unexpected authors field")
        keys = []
        for entry in entries or []:
            if not isinstance(entry, dict):
                continue
            source = entry.get("author")
            key = source.get("key") if isinstance(source, dict) else entry.get("key")
            if (
                isinstance(key, str)
                and key.startswith("/authors/")
                and ".." not in key
                and key not in keys
            ):
                keys.append(key)
        names = []
        for key in keys:
            try:
                author = ctx.get(f"https://openlibrary.org{key}.json").json()
                name = author.get("name") if isinstance(author, dict) else None
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
            if isinstance(name, str) and name.strip():
                names.append(name.strip())

        body = []
        if names:
            body.append(Paragraph([Text(f"Authors: {', '.join(names)}")]))
        if description:
            for line in description.split("\n"):
                if line.strip():
                    body.append(Paragraph([Text(line.strip())]))
        if not body:
            body.append(Paragraph([Link("Open on Open Library", url)]))

        metadata = {}
        if names:
            metadata["authors"] = names
        return Note(title, body, metadata)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid work metadata")
        return fallback
