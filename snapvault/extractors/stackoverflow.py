import re
from html import unescape
from urllib.parse import urlsplit

from snapvault.extractors.article import ArticleParser, blocks
from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
QUESTION = re.compile(r"/questions/([0-9]+)(?:/.*)?")


def question_id(url):
    parts = urlsplit(url)
    hosts = {"stackoverflow.com", "www.stackoverflow.com"}
    match = QUESTION.fullmatch(parts.path) if parts.hostname in hosts else None
    return match[1] if match else None


def matches(capture):
    return capture["kind"] == "url" and question_id(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open question", url)])])
    try:
        fetched = ctx.get(f"https://api.stackexchange.com/2.3/questions/{question_id(url)}",
                          params={"site": "stackoverflow", "filter": "withbody"})
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        # An unknown or deleted question is an empty list.
        question = fetched.json()["items"][0]
        title, text, tags = unescape(question["title"]), question["body"], question.get("tags")
        if not title.strip():
            raise ValueError("Missing title")
        parser = ArticleParser()
        parser.feed(text)
        parser.close()
        body = blocks(parser.root.children, url)
        tags = [tag for tag in tags if isinstance(tag, str)] if isinstance(tags, list) else []
        if tags:
            body.append(Paragraph([Text(f"Tags: {', '.join(tags)}")]))
        return Note(title, body, {"tags": tags} if tags else {})
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid question metadata")
        return fallback
