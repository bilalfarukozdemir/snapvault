import re
from urllib.parse import quote, unquote, urlsplit

from snapvault.extractors.github import RESERVED
from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
RELEASE = re.compile(r"/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/releases/tag/([^/]+(?:/[^/]+)*)/?")
HOSTS = {"github.com", "www.github.com"}


def release(url):
    """Return (owner, repo, tag) for a release page URL, or None."""
    try:
        parts = urlsplit(url)
        if (
            parts.scheme not in {"http", "https"}
            or parts.hostname not in HOSTS
            or parts.username is not None
            or parts.password is not None
            or parts.port not in {None, 443 if parts.scheme == "https" else 80}
        ):
            return None
    except ValueError:
        return None
    match = RELEASE.fullmatch(parts.path)
    if not match or match[1].lower() in RESERVED or match[2] in {".", ".."}:
        return None
    tag = unquote(match[3]).strip()
    if not tag or ".." in tag.split("/"):
        return None
    return match[1], match[2], tag


def matches(capture):
    return capture["kind"] == "url" and release(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    owner, repo, tag = release(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open release on GitHub", url)])])
    try:
        fetched = ctx.get(
            f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{quote(tag, safe='')}"
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        if not isinstance(data, dict):
            raise TypeError("Invalid release payload")
        name = data.get("name")
        title = name.strip() if isinstance(name, str) else ""
        api_tag = data.get("tag_name")
        if not title:
            title = api_tag.strip() if isinstance(api_tag, str) else ""
        if not title:
            raise ValueError("Missing release name")
        recorded_tag = api_tag.strip() if isinstance(api_tag, str) and api_tag.strip() else tag
        published = data.get("published_at") or data.get("created_at")
        if not isinstance(published, str) or not published.strip():
            raise ValueError("Missing release date")
        date = published.strip().split("T", 1)[0]
        notes = data.get("body")
        if notes is None:
            notes = ""
        if not isinstance(notes, str):
            raise TypeError("Unexpected release notes")

        blocks = [
            Paragraph([Text(f"Repository: {owner}/{repo}\nDate: {date}")]),
        ]
        paragraphs = re.split(r"\n\s*\n", notes.replace("\r\n", "\n").replace("\r", "\n").strip())
        blocks.extend(Paragraph([Text(part)]) for part in paragraphs if part.strip())
        blocks.append(Paragraph([Link("Open release on GitHub", url)]))
        metadata = {"repository": f"{owner}/{repo}", "tag": recorded_tag, "date": date}
        return Note(title, blocks, metadata)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid release metadata")
        return fallback
