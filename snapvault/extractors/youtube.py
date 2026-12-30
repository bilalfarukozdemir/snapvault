from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Heading, Link, Paragraph, Text
from snapvault.transcript import fetch_transcript, video_id

PRIORITY = 10


def matches(capture):
    return capture["kind"] == "url" and urlsplit(capture["url"]).hostname in {
        "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"
    }


def timestamp(seconds):
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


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
    transcript = fetch_transcript(url, ctx)
    if getattr(ctx, "transcript_warning", None):
        warnings.append(ctx.transcript_warning)
    if transcript is None:
        body = f"Channel: {channel}\n\nTranscript unavailable." if channel else "Transcript unavailable."
        return Note(title, [Paragraph([Text(body)])], {"channel": channel}, warnings=warnings)
    language, parts = transcript
    blocks = [Paragraph([Text(f"Channel: {channel}")])] if channel else []
    blocks.append(Heading(2, [Text("Transcript")]))
    for start, text in parts:
        link = Link(timestamp(start), f"https://www.youtube.com/watch?v={video_id(url)}&t={start}s")
        blocks.append(Paragraph([link, Text(f" {text}")]))
    return Note(title, blocks, {"channel": channel, "transcript": language}, warnings=warnings)
