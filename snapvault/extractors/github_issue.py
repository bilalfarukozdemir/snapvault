import re
from urllib.parse import urlsplit

from snapvault.extractors.article import ArticleParser
from snapvault.extractors.article import blocks as html_blocks
from snapvault.extractors.github import RESERVED
from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
ISSUE = re.compile(r"/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/(?:issues|pull)/([1-9][0-9]*)/?")


def api_url(url):
    """Return the API address of an issue or pull request page, otherwise None."""
    parts = urlsplit(url)
    if parts.hostname not in {"github.com", "www.github.com"}:
        return None
    match = ISSUE.fullmatch(parts.path)
    if not match or match[1].lower() in RESERVED or match[2] in {".", ".."}:
        return None
    # The issues endpoint serves pull requests too.
    return f"https://api.github.com/repos/{match[1]}/{match[2]}/issues/{match[3]}"


def matches(capture):
    return capture["kind"] == "url" and api_url(capture["url"]) is not None


def rendered_body(html, url):
    """Turn GitHub's rendered body HTML into note blocks, or None when it has no content."""
    parser = ArticleParser()
    parser.feed(html)
    parser.close()
    return html_blocks((parser.main or parser.root).children, url) or None


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on GitHub", url)])])
    try:
        fetched = ctx.get(api_url(url), headers={"Accept": "application/vnd.github.full+json"})
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        # The API sends null for an empty description and for a missing account.
        title, state, description = data["title"], data["state"], data["body"] or ""
        author = (data["user"] or {}).get("login", "")
        if not all(isinstance(value, str) for value in (title, state, description, author)):
            raise TypeError("unexpected field types")
        if not title.strip() or not state.strip():
            raise ValueError("Missing title or state")
        pull = data.get("pull_request")
        if pull and pull.get("merged_at"):
            state = "merged"
        kind = "Pull request" if pull else "Issue"
        summary = f"{kind} by {author} ({state})" if author else f"{kind} ({state})"
        body_html = data.get("body_html")
        rendered = None
        if isinstance(body_html, str) and body_html.strip():
            try:
                rendered = rendered_body(body_html, url)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                rendered = None
        if rendered:
            body = [Paragraph([Text(summary)]), *rendered]
        else:
            paragraphs = re.split(r"\n\s*\n", description.replace("\r\n", "\n").strip())
            body = [Paragraph([Text(part)]) for part in (summary, *paragraphs) if part.strip()]
        metadata = {"author": author, "state": state} if author else {"state": state}
        return Note(title.strip(), body, metadata)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid issue metadata")
        return fallback
