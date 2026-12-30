import re
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Heading, Link, Paragraph, Text

PRIORITY = 10
MAX_COMMENTS = 10
HOSTS = {"lobste.rs", "www.lobste.rs"}
STORY = re.compile(r"/s/([A-Za-z0-9]+)(?:/[^/]+)?/?")


def story_id(url):
    parts = urlsplit(url)
    match = STORY.fullmatch(parts.path) if parts.hostname in HOSTS else None
    return match[1] if match else None


def matches(capture):
    return capture["kind"] == "url" and story_id(capture["url"]) is not None


def paragraphs(text):
    return [Paragraph([Text(part)]) for part in re.split(r"\n\s*\n", text.strip()) if part.strip()]


def comments_blocks(comments, url):
    """Return blocks for the first ten readable top-level comments, or []."""
    if not isinstance(comments, list):
        return []
    result = []
    for comment in comments:
        if len(result) >= MAX_COMMENTS:
            break
        if not isinstance(comment, dict):
            continue
        # The API returns a flat list that also holds replies.
        if comment.get("parent_comment") or (comment.get("depth") or 0) > 0:
            continue
        author, text = comment.get("commenting_user"), comment.get("comment_plain")
        # Deleted and moderated comments have no readable text, and their user may be gone.
        if comment.get("is_deleted") or not isinstance(author, str) or not author.strip():
            continue
        if not isinstance(text, str) or not text.strip():
            continue
        result.append((author, paragraphs(text)))
    if not result:
        return []
    body = [Heading(2, [Text("Comments")])]
    for author, content in result:
        body.append(Heading(3, [Text(author)]))
        body.extend(content)
    return body


def extract(capture, ctx):
    url = capture["url"]
    sid = story_id(url)
    page = f"https://lobste.rs/s/{sid}"
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on Lobsters", url)])])
    try:
        fetched = ctx.get(f"{page}.json")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        title = data["title"]
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Missing title")
        author = data.get("submitter_user")
        author = author.strip() if isinstance(author, str) else ""
        link = data.get("url")
        link = link.strip() if isinstance(link, str) else ""
        tags = data.get("tags")
        tags = [tag for tag in tags if isinstance(tag, str) and tag.strip()] if isinstance(tags, list) else []
        body = []
        if author:
            body.append(Paragraph([Text(f"Submitted by {author}")]))
        body.append(Paragraph([Link(link or page, link or page)]))
        if tags:
            body.append(Paragraph([Text(f"Tags: {', '.join(tags)}")]))
        body.extend(comments_blocks(data.get("comments"), page))
        metadata = {key: value for key, value in (
            ("author", author), ("tags", tags if tags else None),
        ) if value}
        return Note(title.strip(), body, metadata)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid story metadata")
        return fallback
