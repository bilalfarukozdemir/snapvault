import re
from urllib.parse import urlsplit

from snapvault.extractors.github import RESERVED
from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Heading, Link, Paragraph, Text

PRIORITY = 10
ISSUE = re.compile(r"/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/(?:issues|pull)/([1-9][0-9]*)/?")
MAX_COMMENTS = 30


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


def comment_blocks(comment):
    body = comment.get("body") or ""
    if not isinstance(body, str):
        raise TypeError("unexpected field types")
    author = (comment.get("user") or {}).get("login", "")
    if not isinstance(author, str):
        raise TypeError("unexpected field types")
    paragraphs = re.split(r"\n\s*\n", body.replace("\r\n", "\n").strip())
    return [
        Heading(2, [Text(author or "Comment")]),
        *(Paragraph([Text(part)]) for part in paragraphs if part.strip()),
    ]


def add_comments(note, url, total, ctx):
    try:
        fetched = ctx.get(f"{api_url(url)}/comments?per_page={MAX_COMMENTS}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        note.warnings.append(fetch_warning(exc))
        return
    try:
        items = fetched.json()
        if not isinstance(items, list):
            raise TypeError("expected a list of comments")
        comments = items[:MAX_COMMENTS]
        for comment in comments:
            if not isinstance(comment, dict):
                raise TypeError("expected a comment object")
            note.blocks.extend(comment_blocks(comment))
        if total > len(comments):
            more = total - len(comments)
            note.blocks.append(Paragraph([
                Text(f"{more} more comment{'s' if more != 1 else ''} on GitHub: "),
                Link("read all comments", f"{url}#comments"),
            ]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        note.warnings.append("parse failed: invalid comment metadata")


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on GitHub", url)])])
    try:
        fetched = ctx.get(api_url(url))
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
        paragraphs = re.split(r"\n\s*\n", description.replace("\r\n", "\n").strip())
        body = [Paragraph([Text(part)]) for part in (summary, *paragraphs) if part.strip()]
        metadata = {"author": author, "state": state} if author else {"state": state}
        note = Note(title.strip(), body, metadata)
        total = data.get("comments")
        if isinstance(total, int) and total > 0:
            add_comments(note, url, total, ctx)
        return note
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid issue metadata")
        return fallback
