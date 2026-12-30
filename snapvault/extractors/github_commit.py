import re
from urllib.parse import urlsplit

from snapvault.extractors.github import RESERVED
from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, ListBlock, Paragraph, Text

PRIORITY = 10
COMMIT = re.compile(r"/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/commit/([0-9a-fA-F]{7,40})/?")


def commit_api(url):
    """Return the API address of a commit page, otherwise None."""
    parts = urlsplit(url)
    if parts.hostname not in {"github.com", "www.github.com"}:
        return None
    match = COMMIT.fullmatch(parts.path)
    if not match or match[1].lower() in RESERVED or match[2] in {".", ".."}:
        return None
    return f"https://api.github.com/repos/{match[1]}/{match[2]}/commits/{match[3]}"


def matches(capture):
    return capture["kind"] == "url" and commit_api(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open commit on GitHub", url)])])
    try:
        fetched = ctx.get(commit_api(url))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        commit = data["commit"]
        message = commit["message"]
        if not isinstance(message, str):
            raise TypeError("unexpected field types")
        lines = message.replace("\r\n", "\n").split("\n")
        title = lines[0].strip()
        if not title:
            raise ValueError("Missing commit message")
        rest = "\n".join(lines[1:]).strip()
        author_data = commit.get("author")
        if not isinstance(author_data, dict):
            author_data = {}
        author = author_data.get("name") or author_data.get("email") or ""
        account = data.get("author")
        if not author and isinstance(account, dict):
            author = account.get("login") or ""
        date = author_data.get("date") or ""
        if not isinstance(author, str) or not isinstance(date, str):
            raise TypeError("unexpected field types")
        files = data.get("files") or []
        if not isinstance(files, list):
            raise TypeError("unexpected field types")
        entries = []
        for item in files:
            if not isinstance(item, dict):
                raise TypeError("unexpected field types")
            filename = item["filename"]
            additions, deletions = item["additions"], item["deletions"]
            if not isinstance(filename, str) or not filename.strip():
                raise TypeError("unexpected field types")
            if type(additions) is not int or type(deletions) is not int:
                raise TypeError("unexpected field types")
            entries.append([Paragraph([Text(f"{filename} (+{additions}, -{deletions})")])])
        if author and date:
            summary = f"Commit by {author} on {date}"
        elif author:
            summary = f"Commit by {author}"
        elif date:
            summary = f"Commit on {date}"
        else:
            summary = "Commit"
        blocks = [Paragraph([Text(summary)])]
        paragraphs = re.split(r"\n\s*\n", rest)
        blocks.extend(Paragraph([Text(part)]) for part in paragraphs if part.strip())
        if entries:
            blocks.append(Paragraph([Text("Changed files:")]))
            blocks.append(ListBlock(entries))
        else:
            blocks.append(Paragraph([Text("No files changed.")]))
        metadata = {key: value for key, value in (("author", author), ("date", date)) if value}
        return Note(title, blocks, metadata)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid commit metadata")
        return fallback
