import re
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 20
_HOSTS = {"packagist.org", "www.packagist.org"}
NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
PACKAGE = re.compile(rf"/packages/({NAME})/({NAME})/?")


def package_name(url):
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
    match = PACKAGE.fullmatch(parts.path)
    return f"{match[1]}/{match[2]}" if match else None


def matches(capture):
    return capture["kind"] == "url" and package_name(capture["url"]) is not None


def line(value):
    """Return a one-line string, or an empty one."""
    value = value.strip() if isinstance(value, str) else ""
    return value if len(value) <= 200 and "\n" not in value else ""


def license_text(info):
    values = info.get("license")
    names = [line(item) for item in values] if isinstance(values, list) else []
    names = [name for name in names if name]
    return ", ".join(dict.fromkeys(names))[:200]


def extract(capture, ctx):
    url = capture["url"]
    package = package_name(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on Packagist", url)])])
    try:
        fetched = ctx.get(f"https://repo.packagist.org/p2/{package}.json")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        payload = fetched.json()
        if not isinstance(payload, dict):
            raise TypeError("Invalid package payload")
        versions = payload["packages"][package]
        if not isinstance(versions, list) or not versions or not isinstance(versions[0], dict):
            raise ValueError("Missing versions")
        latest = versions[0]
        name, version = latest["name"], latest["version"]
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Missing package name")
        if not isinstance(version, str) or not version.strip():
            raise ValueError("Missing latest version")
        description = line(latest.get("description"))
        license_name = license_text(latest)
        home = line(latest.get("homepage"))
        if not home.lower().startswith(("https://", "http://")):
            home = ""
        name, version = name.strip()[:200], version.strip()[:100]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid package metadata")
        return fallback

    details = f"Latest version: {version}" + (f" | License: {license_name}" if license_name else "")
    blocks = [Paragraph([Text(details)])]
    if description:
        blocks.insert(0, Paragraph([Text(description)]))
    if home:
        blocks.append(Paragraph([Link("Home page", home)]))
    blocks.append(Paragraph([Link("View on Packagist", url)]))
    metadata = {"package": name, "version": version}
    if license_name:
        metadata["license"] = license_name
    return Note(name, blocks, metadata)
