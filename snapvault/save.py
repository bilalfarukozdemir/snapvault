"""Save one link as a Markdown note, without a repository, a phone or a GitHub token."""

import secrets
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from snapvault.capture import client_info
from snapvault.extractors import extract
from snapvault.models import Context
from snapvault.processor import URL_PATTERN, log_text, make_slug, render

TEMPLATE = """---
title: {{title_yaml}}
url: {{url_yaml}}
created_at: {{created_at_yaml}}
source_type: {{source_type_yaml}}
metadata: {{metadata_yaml}}
warnings: {{warnings_yaml}}
---

# {{title}}

{{body}}
"""


def make_note(url, now=None, http=None, title=None, transcript_language=None):
    """Fetch url and return (file name stem, Markdown, warnings).

    A given title replaces the page title in the note and its file name.
    """
    if title is not None:
        title = " ".join(title.split())
        if not title:
            raise ValueError("--title must not be empty")
    scheme, separator, rest = url.partition("://")
    url = scheme.lower() + separator + rest
    if not URL_PATTERN.fullmatch(url) or not urlsplit(url).hostname:
        raise ValueError("Expected an http:// or https:// link")
    now = now or datetime.now(UTC)
    capture = {
        "id": secrets.token_hex(4),
        "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "client": client_info(),
        "kind": "url",
        "url": url,
        "files": [],
    }
    with tempfile.TemporaryDirectory(prefix="snapvault-") as folder:
        context = (Context(Path(folder), http) if transcript_language is None
                   else Context(Path(folder), http, transcript_language=transcript_language))
        note, source = extract(capture, context)
    if title is not None:
        note.title = title
    markdown = render(TEMPLATE, capture, note, source, [])
    slug = make_slug(note.title) or capture["id"]
    return f"{capture['created_at'][:10]}-{slug}", markdown, note.warnings


def write_new(folder, stem, content):
    """Write content to the first free name in folder. Existing files are never changed."""
    number = 1
    while True:
        path = folder / (f"{stem}.md" if number == 1 else f"{stem}-{number}.md")
        try:
            stream = open(path, "x", encoding="utf-8", newline="\n")  # noqa: SIM115 - closed below
        except FileExistsError:
            number += 1
            continue
        try:
            with stream:
                stream.write(content)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path


def save(url, folder=Path("."), to_stdout=False, now=None, http=None, title=None,
         transcript_language=None):
    folder = Path(folder).expanduser()
    if not to_stdout and not folder.is_dir():
        raise ValueError(f"Folder does not exist: {folder}")
    stem, markdown, warnings = make_note(url, now, http, title, transcript_language)
    for warning in warnings:
        print(f"Warning: {log_text(warning)}", file=sys.stderr)
    # Redirected output on Windows uses a legacy code page that cannot hold every note.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(markdown if to_stdout else write_new(folder, stem, markdown),
          end="" if to_stdout else "\n")
    return 0
