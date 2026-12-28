import re
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 20
# A link to one version gives the same note, about the latest version.
PROJECT = re.compile(r"/project/([A-Za-z0-9][A-Za-z0-9._-]*)(?:/[A-Za-z0-9.!+_-]+)?/?")


def project_name(url):
    parts = urlsplit(url)
    match = PROJECT.fullmatch(parts.path) if parts.hostname in {"pypi.org", "www.pypi.org"} else None
    return match[1] if match else None


def matches(capture):
    return capture["kind"] == "url" and project_name(capture["url"]) is not None


def line(value):
    """Return a one-line string, or an empty one. Old packages put a whole license text here."""
    value = value.strip() if isinstance(value, str) else ""
    return value if len(value) <= 200 and "\n" not in value else ""


def home_page(info):
    links = info.get("project_urls")
    links = links if isinstance(links, dict) else {}
    named = {str(name).lower().replace("-", "").replace(" ", ""): link
             for name, link in links.items()}
    page = line(info.get("home_page")) or line(named.get("homepage"))
    return page if page.lower().startswith(("https://", "http://")) else ""


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open package", url)])])
    try:
        fetched = ctx.get(f"https://pypi.org/pypi/{project_name(url)}/json")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        info = fetched.json()["info"]
        name, version = line(info["name"]), line(info["version"])
        if not name or not version:
            raise ValueError("Missing name or version")
        summary = info.get("summary")
        license_text = line(info.get("license_expression")) or line(info.get("license"))
        home = home_page(info)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid package metadata")
        return fallback

    details = f"Latest version: {version}" + (f" | License: {license_text}" if license_text else "")
    blocks = [Paragraph([Text(details)])]
    if isinstance(summary, str) and summary.strip():
        blocks.insert(0, Paragraph([Text(summary.strip())]))
    if home:
        blocks.append(Paragraph([Link("Home page", home)]))
    blocks.append(Paragraph([Link("View on PyPI", url)]))
    metadata = {"package": name, "version": version}
    if license_text:
        metadata["license"] = license_text
    return Note(name, blocks, metadata)
