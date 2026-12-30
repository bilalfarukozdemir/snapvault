import re
from urllib.parse import quote, urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
# A project can be in subgroups, so a path has two or more names.
NAME = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
PROJECT = re.compile(rf"/({NAME}(?:/{NAME})+)/?")
# First path segments that belong to gitlab.com itself, not to a group.
RESERVED = {"admin", "api", "dashboard", "explore", "groups", "help", "projects", "search",
            "snippets", "users"}
# Old links to a part of a project, from before GitLab put "/-/" in front of these names.
PARTS = {"blob", "commits", "issues", "merge_requests", "raw", "tree", "wikis"}


def project(url):
    """Return "group/project" for a project home page, otherwise None."""
    parts = urlsplit(url)
    hosts = {"gitlab.com", "www.gitlab.com"}
    match = PROJECT.fullmatch(parts.path) if parts.hostname in hosts else None
    if not match:
        return None
    path = match[1].removesuffix(".git")
    names = path.split("/")
    return None if names[0].lower() in RESERVED or PARTS & set(names[2:]) else path


def details(data):
    """Return what GitLab reports about the project, without missing or unexpected values."""
    stars, topics = data.get("star_count"), data.get("topics")
    found = {
        "stars": stars if isinstance(stars, int) and not isinstance(stars, bool) else None,
        "topics": [topic for topic in topics if isinstance(topic, str)]
        if isinstance(topics, list) else None,
    }
    return {key: value for key, value in found.items() if value or value == 0}


def matches(capture):
    return capture["kind"] == "url" and project(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open project", url)])])
    path = quote(project(url), safe="")
    try:
        fetched = ctx.get(f"https://gitlab.com/api/v4/projects/{path}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        name = data["path_with_namespace"]
        description = data.get("description") or "No description."
        if not isinstance(name, str) or not isinstance(description, str) or not name.strip():
            raise TypeError("unexpected field types")
        return Note(name, [Paragraph([Text(description)])], details(data))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid project metadata")
        return fallback
