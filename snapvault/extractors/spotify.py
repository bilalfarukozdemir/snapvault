import re
from urllib.parse import urlsplit

from snapvault.extractors.article import ArticleParser
from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph

PRIORITY = 10
# Links shared from the app can carry a locale prefix such as /intl-tr/.
ITEM = re.compile(
    r"(?:/intl-[A-Za-z-]+)?/(track|album|episode|show|playlist)/([A-Za-z0-9]+)/?")


def item(url):
    """Return the kind and the URL without locale and tracking parameters, or None."""
    parts = urlsplit(url)
    match = ITEM.fullmatch(parts.path) if parts.hostname == "open.spotify.com" else None
    return (match[1], f"https://open.spotify.com/{match[1]}/{match[2]}") if match else None


def show_title(html):
    parser = ArticleParser()
    parser.feed(html)
    parser.close()
    return parser.meta.get("og:title")


def matches(capture):
    return capture["kind"] == "url" and item(capture["url"]) is not None


def extract(capture, ctx):
    kind, url = item(capture["url"])
    fallback = Note(fallback_title(url), [Paragraph([Link(f"Open {kind}", url)])])
    try:
        # For a show, oEmbed answers with the title of its latest episode.
        fetched = (ctx.get(url, text_only=True) if kind == "show"
                   else ctx.get("https://open.spotify.com/oembed", params={"url": url}))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        title = show_title(fetched.text) if kind == "show" else fetched.json()["title"]
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Missing title")
        return Note(title, [Paragraph([Link(title, url)])])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append(f"parse failed: invalid {kind} metadata")
        return fallback
