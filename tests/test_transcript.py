from types import SimpleNamespace

import pytest
import requests

from snapvault.extractors import youtube
from snapvault.models import Context
from snapvault.render import render_blocks
from snapvault.transcript import (
    choose,
    fetch_transcript,
    original_language,
    paragraphs,
    video_id,
)

ID = "jNQXAC9IVRw"
URL = f"https://www.youtube.com/watch?v={ID}"


def track(language, generated=False, snippets=()):
    return SimpleNamespace(language_code=language, is_generated=generated,
                           fetch=lambda: list(snippets))


def snippet(start, text):
    return SimpleNamespace(start=start, text=text)


@pytest.mark.parametrize(("url", "expected"), [
    (URL, ID), (f"https://youtu.be/{ID}?t=5", ID), (f"https://m.youtube.com/shorts/{ID}", ID),
    (f"https://www.youtube.com/live/{ID}", ID), ("https://www.youtube.com/@channel", None),
    ("https://www.youtube.com/watch?v=../../etc", None), ("https://youtu.be/", None),
])
def test_video_id(url, expected):
    assert video_id(url) == expected


def test_prefers_a_human_transcript_in_the_spoken_language():
    arabic, english, automatic = track("ar"), track("en-US"), track("en", generated=True)
    assert choose([arabic, english, automatic]) is english
    assert choose([arabic, automatic]) is automatic
    assert choose([arabic, english]) is arabic


def test_dubbed_video_uses_the_original_sound():
    human, dub, automatic = track("tr"), track("en", generated=True), track("tr", generated=True)
    assert choose([human, dub, automatic], lambda: "tr") is human
    assert choose([human, dub, automatic]) is human
    assert choose([dub, automatic], lambda: "tr-TR") is automatic
    assert choose([dub, automatic]) is dub
    assert choose([dub, automatic], lambda: "de") is dub


def test_original_language_comes_from_the_page(tmp_path):
    class Page:
        text = '{"audioTrackId":"en-US.10"},{"audioTrackId":"tr.4"}'

        def get(self, url, **kwargs):
            return SimpleNamespace(text=self.text, raise_for_status=lambda: None)

    assert original_language(ID, Context(tmp_path, Page())) == "tr"
    Page.text = "no sound tracks"
    assert original_language(ID, Context(tmp_path, Page())) is None


def test_joins_snippets_into_minutes():
    assert paragraphs([snippet(1.5, "one\ntwo"), snippet(30, " "), snippet(59, "three"),
                       snippet(62, "four")]) == [(1, "one two three"), (62, "four")]


class HTTP:
    def get(self, url, **kwargs):
        return SimpleNamespace(text='{"title": "Zoo", "author_name": "jawed"}',
                               raise_for_status=lambda: None)


def test_note_links_each_part_to_the_video(tmp_path, monkeypatch):
    monkeypatch.setattr(youtube, "fetch_transcript",
                        lambda url, ctx: ("en", [(0, "Hello *there*"), (3725, "Bye")]))
    note = youtube.extract({"kind": "url", "url": URL}, Context(tmp_path, HTTP()))
    text = render_blocks(note.blocks)
    assert note.metadata == {"channel": "jawed", "transcript": "en"}
    assert "Channel: jawed" in text and "## Transcript" in text and "Hello \\*there\\*" in text
    assert "[1:02:05]" in text and f"watch?v={ID}&t=3725s" in text


def test_no_request_without_a_real_connection(tmp_path):
    assert fetch_transcript(URL, Context(tmp_path, HTTP())) is None


def test_package_answers_and_failures(tmp_path, monkeypatch):
    package = pytest.importorskip("youtube_transcript_api", reason="needs the youtube extra")
    ctx = Context(tmp_path, requests.Session(), resolver=lambda *args, **kwargs: [])
    tracks = [track("ar"), track("en", True, [snippet(0, "Hi")])]

    def refuse(self, video):
        raise package.YouTubeTranscriptApiException("blocked")

    monkeypatch.setattr(package.YouTubeTranscriptApi, "list", lambda self, video: tracks)
    assert fetch_transcript(URL, ctx) == ("en (automatic)", [(0, "Hi")])
    tracks[:] = []
    assert fetch_transcript(URL, ctx) is None
    monkeypatch.setattr(package.YouTubeTranscriptApi, "list", refuse)
    assert fetch_transcript(URL, ctx) is None
