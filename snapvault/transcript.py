"""Fetch the transcript of a YouTube video with the optional youtube-transcript-api package."""

import re
from urllib.parse import parse_qs, urlsplit

import requests

from snapvault.models import TOTAL_TIMEOUT, bounded

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
PARAGRAPH_SECONDS = 60
# Sound tracks have ids such as "tr.4"; 4 marks the original and other numbers mark dubs.
ORIGINAL_AUDIO = re.compile(r'"audioTrackId":"([A-Za-z-]+)\.4"')


def video_id(url):
    parts = urlsplit(url)
    segments = [segment for segment in parts.path.split("/") if segment]
    if parts.hostname == "youtu.be":
        found = segments[0] if segments else ""
    elif len(segments) > 1 and segments[0] in {"shorts", "live", "embed"}:
        found = segments[1]
    else:
        found = parse_qs(parts.query).get("v", [""])[0]
    return found if VIDEO_ID.fullmatch(found) else None


def base(language):
    return language.split("-")[0]


def original_language(video, ctx):
    """Return the language of the original sound of a dubbed video, if its page tells."""
    try:
        page = ctx.get("https://www.youtube.com/watch", params={"v": video}).text
    except (OSError, ValueError):
        return None
    match = ORIGINAL_AUDIO.search(page)
    return match[1] if match else None


def choose(tracks, original=lambda: None):
    """Prefer the spoken language and, in that language, text by a person.

    YouTube generates text in the spoken language, and in every language of a dubbed video.
    """
    tracks = list(tracks)
    people = [track for track in tracks if not track.is_generated]
    generated = [track for track in tracks if track.is_generated]
    if not generated:
        return people[0]
    languages = {base(track.language_code) for track in generated}
    spoken = original() if len(languages) > 1 else None
    if spoken is None:
        shared = [track for track in people if base(track.language_code) in languages]
        spoken = (shared or generated)[0].language_code
    for track in people + generated:
        if base(track.language_code) == base(spoken):
            return track
    return generated[0]


def paragraphs(snippets):
    """Join short snippets into (start in seconds, text) pairs of about a minute."""
    result = []
    for snippet in snippets:
        text = " ".join(snippet.text.split())
        if not text:
            continue
        if not result or snippet.start - result[-1][0] >= PARAGRAPH_SECONDS:
            result.append((int(snippet.start), [text]))
        else:
            result[-1][1].append(text)
    return [(start, " ".join(texts)) for start, texts in result]


def fetch_transcript(url, ctx):
    """Return (language, paragraphs), or None when there is no transcript to be had.

    YouTube refuses most cloud addresses, such as those of GitHub Actions, so a failure is normal.
    """
    video = video_id(url)
    if video is None or not isinstance(ctx.http, requests.Session):
        return None
    try:
        from youtube_transcript_api import YouTubeTranscriptApi, YouTubeTranscriptApiException
    except ModuleNotFoundError:
        return None

    def work():
        session = requests.Session()
        session.trust_env = False
        track = choose(YouTubeTranscriptApi(http_client=session).list(video),
                       lambda: original_language(video, ctx))
        label = track.language_code + (" (automatic)" if track.is_generated else "")
        return label, paragraphs(track.fetch())

    try:
        language, found = bounded(work, TOTAL_TIMEOUT)
    except (YouTubeTranscriptApiException, OSError, ValueError, LookupError):
        return None
    return (language, found) if found else None
