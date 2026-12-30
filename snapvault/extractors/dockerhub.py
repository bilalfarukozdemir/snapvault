import re
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 20
_HOSTS = {"hub.docker.com", "www.hub.docker.com"}
NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*"
OFFICIAL = re.compile(rf"/_/({NAME})/?")
REPOSITORY = re.compile(rf"/r/({NAME})/({NAME})/?")


def repository(url):
    """Return (owner, name) for a Docker Hub image URL, or None for other pages."""
    try:
        parts = urlsplit(url)
        if (
            parts.scheme not in {"http", "https"}
            or parts.hostname not in _HOSTS
            or parts.username is not None
            or parts.password is not None
            or parts.port not in {None, 443 if parts.scheme == "https" else 80}
        ):
            return None
    except ValueError:
        return None
    official = OFFICIAL.fullmatch(parts.path)
    if official:
        return ("library", official[1])
    repo = REPOSITORY.fullmatch(parts.path)
    return (repo[1], repo[2]) if repo else None


def matches(capture):
    return capture["kind"] == "url" and repository(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    owner, name = repository(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on Docker Hub", url)])])
    try:
        fetched = ctx.get(f"https://hub.docker.com/v2/repositories/{owner}/{name}/")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        if not isinstance(data, dict):
            raise TypeError("Invalid image payload")
        full_name = data["name"]
        description = data["description"]
        stars = data["star_count"]
        if not isinstance(full_name, str) or not full_name.strip():
            raise ValueError("Missing image name")
        if not isinstance(description, str):
            raise TypeError("Unexpected description type")
        if type(stars) is not int or stars < 0:
            raise TypeError("Unexpected star count")
        full_name, description = full_name.strip(), description.strip()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid image metadata")
        return fallback

    blocks = []
    if description:
        blocks.append(Paragraph([Text(description)]))
    blocks.append(Paragraph([Text(f"Stars: {stars}")]))
    blocks.append(Paragraph([Link("Open on Docker Hub", url)]))
    metadata = {"repository": f"{owner}/{name}", "stars": stars}
    return Note(full_name, blocks, metadata)
