import re
from urllib.parse import urlsplit

from snapvault.extractors.article import ArticleParser, without_permalinks
from snapvault.extractors.article import blocks as html_blocks
from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Heading, Link, Paragraph, Text, render_blocks

PRIORITY = 10
REPOSITORY = re.compile(r"/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?")
README_LIMIT = 10_000
# First path segments that belong to github.com itself, not to an account.
RESERVED = {
    "about", "apps", "collections", "contact", "customer-stories", "enterprise", "events",
    "explore", "features", "login", "marketplace", "notifications", "orgs", "organizations",
    "readme", "resources", "search", "security", "settings", "site", "solutions", "sponsors",
    "stars", "topics", "trending", "users",
}


def repository(url):
    """Return "owner/repo" for a repository home page, otherwise None."""
    parts = urlsplit(url)
    if parts.hostname not in {"github.com", "www.github.com"}:
        return None
    match = REPOSITORY.fullmatch(parts.path)
    if not match or match[1].lower() in RESERVED or match[2] in {".", ".."}:
        return None
    return f"{match[1]}/{match[2]}"


def details(data):
    """Return what GitHub reports about the repository, without missing or unexpected values."""
    stars, language, topics = (data.get(key) for key in ("stargazers_count", "language", "topics"))
    license = data.get("license")
    license = license.get("spdx_id") if isinstance(license, dict) else None
    found = {
        "stars": stars if isinstance(stars, int) else None,
        "language": language if isinstance(language, str) else None,
        # GitHub's name for a license file that it does not recognize.
        "license": license if isinstance(license, str) and license != "NOASSERTION" else None,
        "topics": [topic for topic in topics if isinstance(topic, str)]
        if isinstance(topics, list) else None,
    }
    return {key: value for key, value in found.items() if value or value == 0}


def readme_blocks(html, base, repo_url):
    """Parse rendered README HTML into blocks, capped at a block boundary."""
    parser = ArticleParser()
    parser.feed(html)
    parser.close()
    root = parser.main or parser.root
    nodes = without_permalinks(root, base).children
    chosen, size, truncated = [], 0, False
    for block in html_blocks(nodes, base):
        block_size = len(render_blocks([block])) + 2
        if size + block_size > README_LIMIT and chosen:
            truncated = True
            break
        chosen.append(block)
        size += block_size
    if not chosen:
        return [], False
    if truncated:
        chosen.append(Paragraph([
            Text("The README is longer than this note shows. "),
            Link("Read the full README on GitHub", repo_url),
        ]))
    return chosen, True


def matches(capture):
    return capture["kind"] == "url" and repository(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open repository", url)])])
    try:
        fetched = ctx.get(f"https://api.github.com/repos/{repository(url)}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        # The API sends null when a repository has no description.
        name, description = data["full_name"], data["description"] or "No description."
        if not isinstance(name, str) or not isinstance(description, str) or not name.strip():
            raise TypeError("unexpected field types")
        note = Note(name, [Paragraph([Text(description)])], details(data))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid repository metadata")
        return fallback
    if not getattr(ctx, "readme", False):
        return note
    branch = data.get("default_branch")
    branch = branch if isinstance(branch, str) and branch.strip() else "HEAD"
    base = f"https://github.com/{name}/blob/{branch}/"
    try:
        fetched = ctx.get(f"https://api.github.com/repos/{name}/readme",
                          headers={"Accept": "application/vnd.github.html"})
        body, found = readme_blocks(fetched.text, base, f"https://github.com/{name}")
        if not found:
            note.warnings.append("parse failed: no readme content")
            return note
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        note.warnings.append(fetch_warning(exc))
        return note
    note.blocks = [*note.blocks, Heading(2, [Text("README")]), *body]
    return note
