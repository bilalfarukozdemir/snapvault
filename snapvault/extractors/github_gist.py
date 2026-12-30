import re
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import CodeBlock, Heading, Link, Paragraph, Text

PRIORITY = 10
HOSTS = {"gist.github.com", "www.gist.github.com"}
GIST_ID = re.compile(r"[0-9a-fA-F]{7,}")
USER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
EXTENSIONS = {
    "py": "python", "js": "js", "mjs": "js", "cjs": "js", "ts": "ts", "tsx": "tsx",
    "jsx": "jsx", "json": "json", "yaml": "yaml", "yml": "yaml", "md": "markdown",
    "sh": "bash", "bash": "bash", "html": "html", "htm": "html", "css": "css",
    "sql": "sql", "rs": "rust", "go": "go", "java": "java", "c": "c", "h": "c",
    "cpp": "cpp", "cc": "cpp", "cs": "csharp", "rb": "ruby", "php": "php",
    "xml": "xml", "toml": "toml", "ini": "ini", "diff": "diff", "patch": "diff",
    "txt": "text", "lua": "lua", "r": "r", "ps1": "powershell", "dockerfile": "dockerfile",
}
LANGUAGES = {
    "python": "python", "javascript": "js", "typescript": "ts", "shell": "bash",
    "c++": "cpp", "c#": "csharp", "markdown": "markdown", "json": "json", "yaml": "yaml",
}


def gist(url):
    """Return (gist ID, optional revision) for a gist page URL, or None."""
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
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) == 1:
        user = None
        gist_id, revision = segments[0], None
    elif len(segments) in {2, 3}:
        user = segments[0]
        if not USER.fullmatch(user):
            return None
        gist_id = segments[1]
        revision = segments[2] if len(segments) == 3 else None
    else:
        return None
    if not GIST_ID.fullmatch(gist_id):
        return None
    if revision is not None and not GIST_ID.fullmatch(revision):
        return None
    return gist_id, revision


def matches(capture):
    return capture["kind"] == "url" and gist(capture["url"]) is not None


def language(filename, declared):
    if isinstance(declared, str) and declared.strip():
        lowered = declared.strip().lower()
        if lowered in LANGUAGES:
            return LANGUAGES[lowered]
        if lowered in {"tsx", "jsx", "json", "yaml", "toml", "xml", "html", "css",
                       "sql", "rust", "go", "java", "c", "cpp", "csharp", "ruby",
                       "php", "bash", "markdown", "text", "ini", "diff", "powershell",
                       "lua", "r"}:
            return lowered
    name = filename.rsplit("/", 1)[-1]
    if "." in name:
        return EXTENSIONS.get(name.rsplit(".", 1)[-1].lower(), "")
    return ""


def extract(capture, ctx):
    url = capture["url"]
    gist_id, revision = gist(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on GitHub Gist", url)])])
    api_url = f"https://api.github.com/gists/{gist_id}"
    if revision:
        api_url += f"/{revision}"
    try:
        fetched = ctx.get(api_url)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        if not isinstance(data, dict):
            raise TypeError("Invalid gist payload")
        description = data.get("description")
        description = description.strip() if isinstance(description, str) else ""
        owner = data.get("owner")
        owner = owner.get("login") if isinstance(owner, dict) else None
        owner = owner.strip() if isinstance(owner, str) else ""
        files = data.get("files")
        if not isinstance(files, dict) or not files:
            raise ValueError("Missing gist files")
        blocks = []
        count = 0
        for item in files.values():
            if not isinstance(item, dict):
                raise TypeError("Invalid gist file")
            filename = item.get("filename")
            if not isinstance(filename, str) or not filename.strip():
                raise ValueError("Missing file name")
            filename = filename.strip()
            if item.get("truncated") is True:
                target = item.get("raw_url")
                if not isinstance(target, str) or not target.lower().startswith(("https://", "http://")):
                    target = url
                blocks.extend([
                    Heading(2, [Text(filename)]),
                    Paragraph([Link("Open file", target)]),
                ])
                count += 1
                continue
            content = item.get("content")
            if not isinstance(content, str):
                raise TypeError("Missing file content")
            blocks.extend([
                Heading(2, [Text(filename)]),
                CodeBlock(content.rstrip("\n"), language(filename, item.get("language"))),
            ])
            count += 1
        title = description or fallback_title(url)
        metadata = {"id": gist_id, "files": count}
        if owner:
            metadata["owner"] = owner
        return Note(title, blocks, metadata)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid gist metadata")
        return fallback
