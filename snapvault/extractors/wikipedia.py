import re
from urllib.parse import unquote, urlsplit

from snapvault.extractors import article
from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
# Language codes such as "tr", "arz" and "zh-min-nan"; Simple English is the one full word.
HOST = re.compile(r"(?!www\.)(simple|[a-z]{2,3}(?:-[a-z]+)*)(?:\.m)?\.wikipedia\.org")
# Every edition accepts these English names; translated ones are caught by the API's ns field.
NAMESPACES = {
    "category", "draft", "file", "help", "image", "mediawiki", "module", "portal", "special",
    "talk", "template", "timedtext", "user", "wikipedia", "wp", "wt",
}


def api_url(url):
    """Return the API address of the language edition a URL belongs to, or None."""
    match = HOST.fullmatch(urlsplit(url).hostname or "")
    return f"https://{match[1]}.wikipedia.org/w/api.php" if match else None


def article_title(url):
    """Return the title of a Wikipedia article URL, or None for other pages."""
    if api_url(url) is None:
        return None
    parts = urlsplit(url)
    if not parts.path.startswith("/wiki/"):
        return None
    title = unquote(parts.path.removeprefix("/wiki/")).replace("_", " ").strip()
    # Article titles may contain a colon too, so only known namespaces are excluded.
    prefix, colon, _ = title.partition(":")
    prefix = prefix.strip().lower()
    if not title or colon and prefix.removesuffix(" talk") in NAMESPACES:
        return None
    # The API reads "|" as a separator between several titles.
    return None if "|" in title else title


def matches(capture):
    return capture["kind"] == "url" and article_title(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open article", url)])])
    try:
        fetched = ctx.get(api_url(url), params={
            "action": "query", "prop": "extracts", "exintro": "1", "explaintext": "1",
            "redirects": "1", "format": "json", "formatversion": "2",
            "titles": article_title(url),
        })
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        page = fetched.json()["query"]["pages"][0]
        if page.get("ns", 0) != 0:
            # Categories, files and other non-article pages have no introduction.
            return article.extract(capture, ctx)
        if page.get("missing"):
            fallback.warnings.append("parse failed: article not found")
            return fallback
        title, introduction = page["title"], page["extract"]
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Missing title")
        paragraphs = [Paragraph([Text(line)]) for line in introduction.split("\n") if line.strip()]
        if not paragraphs:
            raise ValueError("Missing introduction")
        return Note(title, paragraphs)
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid article metadata")
        return fallback
