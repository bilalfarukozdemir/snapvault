import re
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
# The lookup service answers in English for these storefronts unless asked otherwise.
LANGUAGES = {"tr": "tr_tr"}
APP = re.compile(r"(?:/([a-zA-Z]{2}))?/app/(?:[^/]+/)?id([1-9][0-9]*)/?")


def app_id(url):
    """Return the storefront and app ID for an App Store app URL, or None."""
    try:
        parts = urlsplit(url)
        if (
            parts.scheme not in {"http", "https"}
            or parts.hostname != "apps.apple.com"
            or parts.username is not None
            or parts.password is not None
            or parts.port not in {None, 443 if parts.scheme == "https" else 80}
        ):
            return None
    except ValueError:
        return None
    match = APP.fullmatch(parts.path)
    # Apple redirects links without a country to a storefront; use the US one.
    return ((match[1] or "us").lower(), match[2]) if match else None


def matches(capture):
    return capture["kind"] == "url" and app_id(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    country, aid = app_id(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open in App Store", url)])])
    params = {"id": aid, "country": country}
    if country in LANGUAGES:
        params["lang"] = LANGUAGES[country]
    try:
        fetched = ctx.get("https://itunes.apple.com/lookup", params=params)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        payload = fetched.json()
        if not isinstance(payload, dict):
            raise TypeError("Invalid app payload")
        count = payload.get("resultCount")
        results = payload.get("results")
        if type(count) is not int or count != 1 or not isinstance(results, list) or len(results) != 1:
            raise ValueError("App not found")
        app = results[0]
        if not isinstance(app, dict):
            raise TypeError("Invalid app entry")
        if app.get("trackId") is not None and str(app["trackId"]) != aid:
            raise ValueError("Unexpected app ID")

        fields = [app.get(key) for key in ("trackName", "artistName", "primaryGenreName", "description")]
        if any(not isinstance(value, str) or not value.strip() for value in fields):
            raise ValueError("Missing app metadata")
        name, developer, genre, description = (value.strip() for value in fields)

        body = [
            Paragraph([Text(description)]),
            Paragraph([Text(f"Developer: {developer}\nGenre: {genre}")]),
            Paragraph([Link("Open in App Store", url)]),
        ]
        return Note(name, body, {"developer": developer, "genre": genre})
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid app metadata")
        return fallback
