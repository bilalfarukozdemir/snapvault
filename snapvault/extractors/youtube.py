from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Paragraph, Text

PRIORITY = 10


def matches(capture):
    return capture["kind"] == "url" and urlsplit(capture["url"]).hostname in {
        "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"
    }


def extract(capture, ctx):
    url = capture["url"]
    title, channel = fallback_title(url), ""
    warnings = []
    try:
        fetched = ctx.get("https://www.youtube.com/oembed", params={
            "url": url, "format": "json"
        })
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        warnings.append(fetch_warning(exc))
    else:
        try:
            data = fetched.json()
            if not isinstance(data, dict) or not isinstance(data.get("title"), str) or not data["title"].strip():
                raise ValueError("Missing title")
            title = data["title"]
            author = data.get("author_name", "")
            channel = author if isinstance(author, str) else ""
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            warnings.append("parse failed: invalid video metadata")
    body = f"Channel: {channel}\n\nTranscript unavailable." if channel else "Transcript unavailable."
    return Note(title, [Paragraph([Text(body)])], {"channel": channel}, warnings=warnings)
