import re
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 20
ADDON = re.compile(r"(?:/([A-Za-z]{2,3}(?:-[A-Za-z]{2})?))?/firefox/addon/([A-Za-z0-9][A-Za-z0-9._-]*)/?")
HOSTS = {"addons.mozilla.org", "www.addons.mozilla.org"}


def addon(url):
    """Return (language, slug) for a Firefox add-on page URL, or None."""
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
    match = ADDON.fullmatch(parts.path)
    if not match or not any(char.isalpha() for char in match[2]):
        return None
    return (match[1], match[2])


def matches(capture):
    return capture["kind"] == "url" and addon(capture["url"]) is not None


def localized(value, language, default_locale):
    """Pick the text for the link language, falling back to the add-on default."""
    if not isinstance(value, dict):
        return ""
    keys = {str(key).lower(): key for key in value if isinstance(value.get(key), str)}
    candidates = []
    if isinstance(language, str) and language:
        lowered = language.lower()
        candidates.append(lowered)
        primary = lowered.split("-", 1)[0]
        candidates.extend(
            key for key in keys if key == lowered or key.split("-", 1)[0] == primary
        )
    if isinstance(default_locale, str) and default_locale:
        candidates.append(default_locale.lower())
    for key in candidates:
        original = keys.get(key)
        if original is not None and value[original].strip():
            return value[original].strip()
    return ""


def extract(capture, ctx):
    url = capture["url"]
    language, slug = addon(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on Firefox Add-ons", url)])])
    try:
        fetched = ctx.get(f"https://addons.mozilla.org/api/v5/addons/addon/{slug}/")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        if not isinstance(data, dict):
            raise TypeError("Invalid add-on payload")
        default_locale = data.get("default_locale")
        name = localized(data.get("name"), language, default_locale)
        summary = localized(data.get("summary"), language, default_locale)
        version_info = data.get("current_version")
        version = version_info.get("version") if isinstance(version_info, dict) else ""
        license_info = version_info.get("license") if isinstance(version_info, dict) else None
        license_name = license_info.get("name") if isinstance(license_info, dict) else None
        license_text = localized(license_name, language, default_locale)
        users = data.get("average_daily_users")
        version = version.strip() if isinstance(version, str) else ""
        if (
            not name
            or not summary
            or not version
            or type(users) is not int
            or users < 0
        ):
            raise ValueError("Missing add-on metadata")

        details = [f"Version: {version}"]
        if license_text:
            details.append(f"License: {license_text}")
        details.append(f"Daily users: {users:,}")
        body = [
            Paragraph([Text(summary)]),
            Paragraph([Text("\n".join(details))]),
            Paragraph([Link("Open on Firefox Add-ons", url)]),
        ]
        metadata = {"version": version, "daily_users": users}
        if license_text:
            metadata["license"] = license_text
        return Note(name, body, metadata)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid add-on metadata")
        return fallback
