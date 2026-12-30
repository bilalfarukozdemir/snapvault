import re
from urllib.parse import quote, urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
NAME = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
REPOSITORY = re.compile(rf"/({NAME})/({NAME})/?")
# First path segments that belong to codeberg.org itself, not to an owner.
RESERVED = {
    "admin",
    "api",
    "assets",
    "explore",
    "issues",
    "login",
    "milestones",
    "notifications",
    "org",
    "pulls",
    "repo",
    "search",
    "swagger",
    "user",
}


def repository(url):
    """Return "owner/repo" for a Codeberg repository home page, otherwise None."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.hostname not in {"codeberg.org", "www.codeberg.org"}:
        return None
    match = REPOSITORY.fullmatch(parts.path)
    if not match:
        return None
    owner, repo = match[1], match[2].removesuffix(".git")
    if not repo or owner.lower() in RESERVED:
        return None
    return f"{owner}/{repo}"


def matches(capture):
    return capture["kind"] == "url" and repository(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    path = repository(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open repository", url)])])
    encoded = "/".join(quote(part, safe="") for part in path.split("/"))
    try:
        fetched = ctx.get(f"https://codeberg.org/api/v1/repos/{encoded}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        if not isinstance(data, dict):
            raise TypeError("unexpected repository payload")
        name = data["full_name"]
        description = data.get("description") or "No description."
        if not isinstance(name, str) or not isinstance(description, str) or not name.strip():
            raise TypeError("unexpected field types")
        return Note(name.strip(), [Paragraph([Text(description.strip())])])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid repository metadata")
        return fallback
