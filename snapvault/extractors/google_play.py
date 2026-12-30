import json
import math
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 20
HOSTS = {"play.google.com", "www.play.google.com"}


class _JsonLd(HTMLParser):
    """Collect the text of every application/ld+json script element."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            kind = ""
            for name, value in attrs:
                if name.lower() == "type" and value:
                    kind = value.lower()
            if "application/ld+json" in kind:
                self.current = []

    def handle_endtag(self, tag):
        if tag == "script" and self.current is not None:
            self.blocks.append("".join(self.current))
            self.current = None

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)


def app_url(url):
    """Return the Google Play URL for an app page, or None."""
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
    if parts.path.rstrip("/") != "/store/apps/details":
        return None
    ids = parse_qs(parts.query).get("id")
    if not ids or not ids[0].strip():
        return None
    return url


def matches(capture):
    return capture["kind"] == "url" and app_url(capture["url"]) is not None


def line(value):
    return value.strip() if isinstance(value, str) else ""


def applications(value):
    """Walk parsed JSON-LD for SoftwareApplication-like objects."""
    if isinstance(value, list):
        for item in value:
            yield from applications(item)
    elif isinstance(value, dict):
        kind = value.get("@type")
        kinds = kind if isinstance(kind, list) else [kind]
        if any(isinstance(item, str) and item in {
            "SoftwareApplication", "MobileApplication", "WebApplication"
        } for item in kinds):
            yield value
        graph = value.get("@graph")
        if graph is not None:
            yield from applications(graph)


def parse(page):
    parser = _JsonLd()
    parser.feed(page)
    parser.close()
    for block in parser.blocks:
        try:
            payload = json.loads(block)
        except (ValueError, TypeError):
            continue
        for app in applications(payload):
            name = line(app.get("name"))
            author = app.get("author")
            if isinstance(author, list):
                author = author[0] if author else None
            developer = line(author.get("name")) if isinstance(author, dict) else line(author)
            category = line(app.get("applicationCategory"))
            description = line(app.get("description"))
            if not (name and developer and category and description):
                continue
            rating = None
            aggregate = app.get("aggregateRating")
            if isinstance(aggregate, dict):
                value = aggregate.get("ratingValue")
                if isinstance(value, str):
                    try:
                        value = float(value)
                    except ValueError:
                        value = None
                if (
                    isinstance(value, (int, float)) and not isinstance(value, bool)
                    and math.isfinite(value) and 0 <= value <= 5
                ):
                    rating = f"{value:.1f}"
            return name, developer, category, description, rating
    return None


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on Google Play", url)])])
    try:
        fetched = ctx.get(url)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        found = parse(fetched.text)
        if found is None:
            raise ValueError("Missing app metadata")
        name, developer, category, description, rating = found
        details = f"Developer: {developer}\nCategory: {category}"
        if rating:
            details += f"\nRating: {rating}"
        body = [
            Paragraph([Text(description)]),
            Paragraph([Text(details)]),
            Paragraph([Link("Open on Google Play", url)]),
        ]
        metadata = {"developer": developer, "category": category}
        if rating:
            metadata["rating"] = rating
        return Note(name, body, metadata)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid app metadata")
        return fallback
