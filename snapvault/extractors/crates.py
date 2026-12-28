import re
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 20
# A link to one version gives the same note, about the latest version.
CRATE = re.compile(r"/crates/([A-Za-z][A-Za-z0-9_-]*)(?:/[A-Za-z0-9.+-]+)?/?")


def crate_name(url):
    parts = urlsplit(url)
    match = CRATE.fullmatch(parts.path) if parts.hostname in {"crates.io", "www.crates.io"} else None
    return match[1] if match else None


def matches(capture):
    return capture["kind"] == "url" and crate_name(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open crate", url)])])
    try:
        fetched = ctx.get(f"https://crates.io/api/v1/crates/{crate_name(url)}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        crate = fetched.json()["crate"]
        # A crate that has only pre-releases has no stable version.
        name, version = crate["name"], crate.get("max_stable_version") or crate["max_version"]
        if not all(isinstance(item, str) and item.strip() for item in (name, version)):
            raise TypeError("unexpected field types")
        description, repository = crate.get("description"), crate.get("repository")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid crate metadata")
        return fallback

    blocks = [Paragraph([Text(f"Latest version: {version}")])]
    if isinstance(description, str) and description.strip():
        blocks.insert(0, Paragraph([Text(description.strip())]))
    if isinstance(repository, str) and repository.lower().startswith(("https://", "http://")):
        blocks.append(Paragraph([Link("Repository", repository)]))
    blocks.append(Paragraph([Link("View on crates.io", url)]))
    return Note(name, blocks, {"package": name, "version": version})
