import json
import re
from urllib.parse import urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Heading, Link, Paragraph, Text
from snapvault.transcript import fetch_transcript, video_id

PRIORITY = 10
PLAYER = re.compile(r'ytInitialPlayerResponse["\']?\]?\s*=\s*')
PUBLISHED = re.compile(
    r'itemprop=["\']datePublished["\'][^>]*\bcontent=["\']([^"\']+)["\']'
    r'|content=["\']([^"\']+)["\'][^>]*\bitemprop=["\']datePublished["\']'
)


def matches(capture):
    return capture["kind"] == "url" and urlsplit(capture["url"]).hostname in {
        "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"
    }


def timestamp(seconds):
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def page_details(video, ctx):
    """Read the description, length and publication date from the video page, if it is readable."""
    if not video:
        return {}
    try:
        page = ctx.get("https://www.youtube.com/watch", params={"v": video}).text
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}
    if not isinstance(page, str):
        return {}
    details = {}
    match = PLAYER.search(page)
    if match:
        try:
            data, _ = json.JSONDecoder().raw_decode(page[match.end():].lstrip())
        except ValueError:
            data = None
        video_details = data.get("videoDetails") if isinstance(data, dict) else None
        if isinstance(video_details, dict):
            description = video_details.get("shortDescription")
            if isinstance(description, str) and description.strip():
                details["description"] = description.strip()
            length = video_details.get("lengthSeconds")
            if isinstance(length, str) and length.isdigit():
                details["length"] = int(length)
            elif isinstance(length, int) and not isinstance(length, bool) and length >= 0:
                details["length"] = length
    date = PUBLISHED.search(page)
    if date:
        published = (date[1] or date[2] or "").strip()
        if published:
            details["published"] = published
    return details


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
    page = page_details(video_id(url), ctx)
    description = page.pop("description", "")
    metadata = {"channel": channel, **page}
    transcript = fetch_transcript(url, ctx)
    if transcript is None:
        body = f"Channel: {channel}\n\nTranscript unavailable." if channel else "Transcript unavailable."
        blocks = [Paragraph([Text(description)])] if description else []
        blocks.append(Paragraph([Text(body)]))
        return Note(title, blocks, metadata, warnings=warnings)
    language, parts = transcript
    blocks = [Paragraph([Text(f"Channel: {channel}")])] if channel else []
    if description:
        blocks.append(Paragraph([Text(description)]))
    blocks.append(Heading(2, [Text("Transcript")]))
    for start, text in parts:
        link = Link(timestamp(start), f"https://www.youtube.com/watch?v={video_id(url)}&t={start}s")
        blocks.append(Paragraph([link, Text(f" {text}")]))
    return Note(title, blocks, {**metadata, "transcript": language}, warnings=warnings)
