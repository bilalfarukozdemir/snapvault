import re
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 20
APP = re.compile(r"(?:/[a-zA-Z]{2}(?:[-_][a-zA-Z]{2})?)?/apps/([A-Za-z0-9][A-Za-z0-9._-]*)/?")
HOSTS = {"flathub.org", "www.flathub.org"}


def app_id(url):
    """Return the Flathub app ID for an app page URL, or None."""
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
    match = APP.fullmatch(parts.path)
    return match[1] if match else None


def matches(capture):
    return capture["kind"] == "url" and app_id(capture["url"]) is not None


def line(value):
    return value.strip() if isinstance(value, str) else ""


def home_page(data):
    links = data.get("urls")
    page = ""
    if isinstance(links, dict):
        page = line(links.get("homepage"))
    if not page:
        page = line(data.get("homepage")) or line(data.get("url"))
    return page if page.lower().startswith(("https://", "http://")) else ""


def extract(capture, ctx):
    url = capture["url"]
    aid = app_id(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on Flathub", url)])])
    try:
        fetched = ctx.get(f"https://flathub.org/api/v2/appstream/{aid}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        if not isinstance(data, dict):
            raise TypeError("Invalid app payload")
        name = line(data.get("name"))
        summary = line(data.get("summary"))
        developer = line(data.get("developer_name")) or line(data.get("developer"))
        license_text = line(data.get("project_license")) or line(data.get("license"))
        if not name or not summary:
            raise ValueError("Missing app metadata")
        home = home_page(data)

        details = []
        if developer:
            details.append(f"Developer: {developer}")
        if license_text:
            details.append(f"License: {license_text}")
        body = [Paragraph([Text(summary)])]
        if details:
            body.append(Paragraph([Text("\n".join(details))]))
        if home:
            body.append(Paragraph([Link("Home page", home)]))
        body.append(Paragraph([Link("Open on Flathub", url)]))
        metadata = {}
        if developer:
            metadata["developer"] = developer
        if license_text:
            metadata["license"] = license_text
        if home:
            metadata["homepage"] = home
        return Note(name, body, metadata)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid app metadata")
        return fallback
