from urllib.parse import parse_qs, urlsplit

from snapvault.extractors.article import ArticleParser, blocks
from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Heading, Link, Paragraph, Text

PRIORITY = 10
MAX_COMMENTS = 10
COMMENTS_URL = "https://hn.algolia.com/api/v1/items/{}"


def item_id(url):
    parts = urlsplit(url)
    if parts.hostname != "news.ycombinator.com" or parts.path != "/item":
        return None
    value = parse_qs(parts.query).get("id", [""])[0]
    return value if value.isascii() and value.isdigit() else None


def matches(capture):
    return capture["kind"] == "url" and item_id(capture["url"]) is not None


def top_comments(item, url, ctx):
    """Return (blocks, warning) for the first ten top-level comments of an item."""
    kids = item.get("kids")
    ids = [kid for kid in kids
           if isinstance(kid, int) and not isinstance(kid, bool)] if isinstance(kids, list) else []
    if not ids:
        return [], None
    try:
        fetched = ctx.get(COMMENTS_URL.format(item_id(url)))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return [], fetch_warning(exc)
    try:
        # The tree holds every comment at any depth. The firebase kids list puts top-level ones in rank order.
        data = fetched.json()
        children = data["children"]
        if not isinstance(children, list):
            raise TypeError("unexpected children")
        by_id = {child["id"]: child for child in children
                 if isinstance(child, dict) and isinstance(child.get("id"), int)
                 and not isinstance(child.get("id"), bool)}
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return [], "parse failed: invalid comments"
    result = []
    for kid in ids:
        if len(result) >= MAX_COMMENTS:
            break
        comment = by_id.get(kid)
        if not isinstance(comment, dict):
            continue
        author, text = comment.get("author"), comment.get("text")
        # Deleted comments have no author, no text or both.
        if not isinstance(author, str) or not author.strip():
            continue
        if not isinstance(text, str) or not text.strip():
            continue
        parser = ArticleParser()
        parser.feed(text)
        parser.close()
        content = blocks(parser.root.children, url)
        if content:
            result.append((author, content))
    if not result:
        return [], None
    body = [Heading(2, [Text("Comments")])]
    for author, content in result:
        body.append(Heading(3, [Text(author)]))
        body.extend(content)
    return body, None


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open item", url)])])
    try:
        fetched = ctx.get(f"https://hacker-news.firebaseio.com/v0/item/{item_id(url)}.json")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        # Unknown items are a JSON null; deleted ones have no author.
        data = fetched.json()
        author = data["by"]
        title = f"Comment by {author}" if data.get("type") == "comment" else data["title"]
        if not all(isinstance(value, str) and value.strip() for value in (author, title)):
            raise ValueError("Invalid item")
        body = [Paragraph([Text(f"Posted by {author}")])]
        link, text = data.get("url"), data.get("text")
        if isinstance(link, str) and link.strip():
            body.append(Paragraph([Link(link, link)]))
        if isinstance(text, str):
            # Ask HN posts and comments carry their content as HTML.
            parser = ArticleParser()
            parser.feed(text)
            parser.close()
            body.extend(blocks(parser.root.children, url))
        note = Note(title, body, {"author": author})
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid item metadata")
        return fallback
    try:
        extra, warning = top_comments(data, url, ctx)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        extra, warning = [], "parse failed: invalid comments"
    note.blocks.extend(extra)
    if warning:
        note.warnings.append(warning)
    return note
