"""Fetch the transcript of a YouTube video with the optional youtube-transcript-api package."""

import re
import socket
from urllib.parse import parse_qs, urlsplit

import requests

from snapvault.models import FetchError, PinnedAdapter, bounded, check_public_url

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
PARAGRAPH_SECONDS = 60
# Sound tracks have ids such as "tr.4"; 4 marks the original and other numbers mark dubs.
ORIGINAL_AUDIO = re.compile(r'"audioTrackId":"([A-Za-z0-9-]+)\.4"')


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


def choose(tracks, original=lambda: None, language=None):
    """Prefer the spoken language and, in that language, text by a person.

    YouTube generates text in the spoken language, and in every language of a dubbed video.
    When a language is asked for, return a track in that language, or None if there is none.
    """
    tracks = list(tracks)
    if language:
        wanted = language.strip().lower()
        exact = [track for track in tracks if track.language_code.lower() == wanted]
        matching = exact or [track for track in tracks
                             if base(track.language_code).lower() == base(wanted).lower()]
        people = [track for track in matching if not track.is_generated]
        return (people or matching or [None])[0]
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


class YouTubeAdapter(requests.adapters.BaseAdapter):
    """Apply the network rules of Context.get to every request and redirect of a session."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.resolver = ctx.resolver or socket.getaddrinfo
        self.deadline = ctx.clock() + ctx.total_timeout

    def send(self, request, **kwargs):
        # The options of the session are ignored: TLS is always verified and proxies are never used.
        parts = urlsplit(request.url)
        host = parts.hostname or ""
        if parts.scheme != "https" or not (host == "youtube.com" or host.endswith(".youtube.com")):
            raise FetchError("Only https addresses of YouTube are allowed")
        addresses = check_public_url(request.url, self.resolver)
        for address in addresses:
            try:
                return self.send_to(address, parts, request)
            except (requests.ConnectionError, requests.Timeout):
                if address == addresses[-1]:
                    raise

    def send_to(self, address, parts, request):
        remaining = self.deadline - self.ctx.clock()
        if remaining <= 0:
            raise FetchError("Total time limit exceeded")
        literal = f"[{address}]" if address.version == 6 else str(address)
        if parts.port is not None:
            literal += f":{parts.port}"
        pinned = request.copy()
        pinned.url = parts._replace(netloc=literal).geturl()
        pinned.headers["Host"] = parts.netloc
        adapter = PinnedAdapter(parts.hostname)
        try:
            response = adapter.send(pinned, stream=True, verify=True, proxies={},
                                    timeout=(min(5, remaining), min(10, remaining)))
            try:
                content = self.ctx._read(response, response.headers, request.url, self.deadline)
            finally:
                response.close()
        finally:
            adapter.close()
        # The session reads cookies and redirects from the response, so it needs the real address.
        response._content, response._content_consumed = content.content, True
        response.url, response.request = request.url, request
        return response

    def close(self):
        pass


def youtube_session(ctx):
    session = requests.Session()
    session.trust_env = False
    session.max_redirects = ctx.max_redirects
    adapter = YouTubeAdapter(ctx)
    session.mount("https://", adapter)
    session.mount("http://", adapter)  # it refuses these
    return session


def fetch_transcript(url, ctx):
    """Return (language, paragraphs), or None when there is no transcript to be had.

    YouTube refuses most cloud addresses, such as those of GitHub Actions, so a failure is normal.
    """
    ctx.transcript_warning = None
    video = video_id(url)
    if video is None or not isinstance(ctx.http, requests.Session):
        return None

    def work():
        from youtube_transcript_api import YouTubeTranscriptApi

        tracks = list(YouTubeTranscriptApi(http_client=youtube_session(ctx)).list(video))
        requested = ctx.transcript_language
        if requested:
            track = choose(tracks, language=requested)
            if track is None:
                if not tracks:
                    return None
                available = ", ".join(sorted({base(item.language_code) for item in tracks}))
                ctx.transcript_warning = (
                    f"transcript language {requested} not available; available languages: {available}"
                )
                track = choose(tracks, lambda: original_language(video, ctx))
        else:
            track = choose(tracks, lambda: original_language(video, ctx))
        label = track.language_code + (" (automatic)" if track.is_generated else "")
        return label, paragraphs(track.fetch())

    try:
        language, found = bounded(work, ctx.total_timeout)
    except Exception:  # noqa: BLE001 - the package is optional and may fail in any way
        return None
    return (language, found) if found else None
