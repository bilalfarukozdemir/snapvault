import re
from urllib.parse import quote, unquote, urlsplit

from snapvault.extractors.github import RESERVED
from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import CodeBlock, Link, Paragraph

PRIORITY = 10
BLOB = re.compile(r"/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/blob/([^/]+)/(.+)")


def file_url(url):
    """Return (owner/repo, ref, path) for a GitHub blob page, otherwise None."""
    parts = urlsplit(url)
    if parts.hostname not in {"github.com", "www.github.com"}:
        return None
    match = BLOB.fullmatch(parts.path)
    if not match or match[1].lower() in RESERVED or match[2] in {".", ".."}:
        return None
    path = unquote(match[4]).rstrip("/")
    if not path:
        return None
    return f"{match[1]}/{match[2]}", match[3], path


def matches(capture):
    return capture["kind"] == "url" and file_url(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    repo, ref, path = file_url(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open file on GitHub", url)])])
    raw = (f"https://raw.githubusercontent.com/{repo}/{quote(ref, safe='')}/"
           f"{quote(path, safe='/')}")
    try:
        fetched = ctx.get(raw, text_only=True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    if b"\x00" in fetched.content:
        fallback.warnings.append("parse failed: binary file")
        return fallback
    text = fetched.text.removeprefix("\ufeff").rstrip("\r\n")
    return Note(path, [CodeBlock(text)])
