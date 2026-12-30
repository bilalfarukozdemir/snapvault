import re
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 20
_HOSTS = {"rubygems.org", "www.rubygems.org"}
GEM = re.compile(r"/gems/([A-Za-z0-9][A-Za-z0-9._-]*)/?")


def gem_name(url):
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
    match = GEM.fullmatch(parts.path)
    return match[1] if match else None


def matches(capture):
    return capture["kind"] == "url" and gem_name(capture["url"]) is not None


def line(value):
    """Return a one-line string, or an empty one."""
    value = value.strip() if isinstance(value, str) else ""
    return value if len(value) <= 200 and "\n" not in value else ""


def paragraph(value):
    """Return the full text with single spaces, or an empty string."""
    return " ".join(value.split()) if isinstance(value, str) else ""


def license_text(info):
    values = info.get("licenses")
    if isinstance(values, list):
        names = [line(item) for item in values]
    else:
        names = [line(values)]
    names = [name for name in names if name]
    return ", ".join(dict.fromkeys(names))[:200]


def extract(capture, ctx):
    url = capture["url"]
    name = gem_name(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on RubyGems", url)])])
    try:
        fetched = ctx.get(f"https://rubygems.org/api/v1/gems/{name}.json")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        info = fetched.json()
        if not isinstance(info, dict):
            raise TypeError("Invalid gem payload")
        full_name, version = info["name"], info["version"]
        if not isinstance(full_name, str) or not full_name.strip():
            raise ValueError("Missing gem name")
        if not isinstance(version, str) or not version.strip():
            raise ValueError("Missing latest version")
        description = paragraph(info.get("info")) or paragraph(info.get("description")) or paragraph(info.get("summary"))
        license_name = license_text(info)
        home = line(info.get("homepage_uri")) or line(info.get("homepage"))
        if not home.lower().startswith(("https://", "http://")):
            home = ""
        full_name, version = full_name.strip()[:200], version.strip()[:100]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid gem metadata")
        return fallback

    details = f"Latest version: {version}" + (f" | License: {license_name}" if license_name else "")
    blocks = [Paragraph([Text(details)])]
    if description:
        blocks.insert(0, Paragraph([Text(description)]))
    if home:
        blocks.append(Paragraph([Link("Home page", home)]))
    blocks.append(Paragraph([Link("View on RubyGems", url)]))
    metadata = {"package": full_name, "version": version}
    if license_name:
        metadata["license"] = license_name
    return Note(full_name, blocks, metadata)
