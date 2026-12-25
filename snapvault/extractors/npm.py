from urllib.parse import quote, unquote, urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 20
_HOSTS = {"www.npmjs.com", "npmjs.com"}


def _package_name(url):
    parts = urlsplit(url)
    if parts.hostname not in _HOSTS:
        return None
    segments = [segment for segment in unquote(parts.path).split("/") if segment]
    if len(segments) >= 2 and segments[0] == "package":
        if segments[1].startswith("@") and len(segments) >= 3:
            return f"{segments[1]}/{segments[2]}"
        return segments[1]
    return None


def matches(capture):
    return capture["kind"] == "url" and _package_name(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    package = _package_name(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open source", url)])])
    if not package:
        fallback.warnings.append("parse failed: invalid npm package URL")
        return fallback

    encoded = quote(package, safe="")
    api_url = f"https://registry.npmjs.org/{encoded}/latest"
    try:
        response = ctx.get(api_url)
    except (OSError, ValueError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback

    try:
        data = response.json()
        if not isinstance(data, dict):
            raise TypeError("unexpected payload type")
        name = data["name"]
        version = data["version"]
        description = data.get("description") or ""
        license_info = data.get("license")
        if not isinstance(name, str) or not isinstance(version, str):
            raise TypeError("unexpected field types")
        if not isinstance(description, str):
            raise TypeError("unexpected description type")
        if isinstance(license_info, dict):
            license_text = license_info.get("type") or ""
        elif isinstance(license_info, str):
            license_text = license_info
        elif license_info is None:
            license_text = ""
        else:
            raise TypeError("unexpected license type")
    except (OSError, ValueError, KeyError, TypeError):
        fallback.warnings.append("parse failed: invalid metadata")
        return fallback

    blocks = []
    if description:
        blocks.append(Paragraph([Text(description)]))
    details = [f"Latest version: {version}"]
    if license_text:
        details.append(f"License: {license_text}")
    blocks.append(Paragraph([Text(" | ".join(details))]))
    blocks.append(Paragraph([Link("View on npm", url)]))

    metadata = {"package": name, "version": version}
    if license_text:
        metadata["license"] = license_text
    return Note(name, blocks, metadata=metadata)
