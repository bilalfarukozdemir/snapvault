from types import SimpleNamespace
from typing import ClassVar

import pytest
import requests

from snapvault import __main__ as cli
from snapvault import save as save_module
from snapvault.extractors import youtube
from snapvault.models import Context
from snapvault.render import render_blocks
from snapvault.transcript import choose, fetch_transcript

ID = "jNQXAC9IVRw"
URL = f"https://www.youtube.com/watch?v={ID}"


def track(language, generated=False, snippets=()):
    return SimpleNamespace(language_code=language, is_generated=generated,
                           fetch=lambda: list(snippets))


def snippet(start, text):
    return SimpleNamespace(start=start, text=text)


def test_choose_prefers_a_person_in_the_requested_language():
    english, turkish_auto, turkish_human = (track("en-US"), track("tr", True), track("tr"))
    assert choose([english, turkish_auto, turkish_human], language="tr") is turkish_human
    assert choose([english, turkish_auto], language="tr") is turkish_auto
    assert choose([english, track("tr-TR")], language="tr") is not None
    assert choose([english, turkish_human], language="TR") is turkish_human


def test_choose_requested_language_missing_returns_none():
    assert choose([track("en"), track("de", True)], language="tr") is None
    assert choose([], language="tr") is None


def test_choose_without_language_is_unchanged():
    arabic, english, automatic = track("ar"), track("en-US"), track("en", True)
    assert choose([arabic, english, automatic]) is english
    assert choose([arabic, automatic]) is automatic


class FakeApi:
    tracks: ClassVar[list] = []

    def __init__(self, http_client):
        self.session = http_client

    def list(self, video):
        return list(self.tracks)


@pytest.fixture
def api(monkeypatch):
    package = pytest.importorskip("youtube_transcript_api", reason="needs the youtube extra")
    monkeypatch.setattr(package, "YouTubeTranscriptApi", FakeApi)
    return FakeApi


def test_fetch_transcript_uses_requested_language(tmp_path, api):
    ctx = Context(tmp_path, requests.Session(), resolver=lambda *a, **k: [],
                  transcript_language="tr")
    api.tracks = [track("en", snippets=[snippet(0, "Hello")]),
                  track("tr", snippets=[snippet(0, "Merhaba")]),
                  track("tr", True, snippets=[snippet(0, "Auto")])]
    assert fetch_transcript(URL, ctx) == ("tr", [(0, "Merhaba")])
    assert ctx.transcript_warning is None


def test_fetch_transcript_falls_back_with_available_languages(tmp_path, api):
    ctx = Context(tmp_path, requests.Session(), resolver=lambda *a, **k: [],
                  transcript_language="fr")
    api.tracks = [track("en", snippets=[snippet(0, "Hello")]),
                  track("tr", True, snippets=[snippet(0, "Merhaba")]),
                  track("tr", snippets=[snippet(0, "Dublaj")])]
    assert fetch_transcript(URL, ctx) == ("tr", [(0, "Dublaj")])
    assert ctx.transcript_warning == (
        "transcript language fr not available; available languages: en, tr")


def test_fetch_transcript_without_tracks_has_no_warning(tmp_path, api):
    ctx = Context(tmp_path, requests.Session(), resolver=lambda *a, **k: [],
                  transcript_language="fr")
    api.tracks = []
    assert fetch_transcript(URL, ctx) is None
    assert ctx.transcript_warning is None


def test_requested_language_is_passed_to_context(tmp_path, monkeypatch):
    seen = {}

    def fake_extract(capture, ctx):
        seen["language"] = ctx.transcript_language
        from snapvault.models import Note
        return Note("Title", [], warnings=[]), "article"

    monkeypatch.setattr(save_module, "extract", fake_extract)
    _, _, warnings = save_module.make_note("https://example.com/a", transcript_language="tr")
    assert (seen["language"], warnings) == ("tr", [])
    save_module.make_note("https://example.com/a")
    assert seen["language"] is None


def test_save_forwards_the_language_option(tmp_path, monkeypatch):
    seen = {}

    def fake_make_note(url, now=None, http=None, title=None, transcript_language=None):
        seen["language"] = transcript_language
        return "stem", "markdown", []

    monkeypatch.setattr(save_module, "make_note", fake_make_note)
    assert save_module.save("https://example.com/a", tmp_path, transcript_language="tr") == 0
    assert seen["language"] == "tr"


def test_cli_parses_and_forwards_transcript_language(tmp_path, monkeypatch, capsys):
    seen = {}

    def fake_save(url, folder, to_stdout, title=None, transcript_language=None):
        seen.update(url=url, title=title, transcript_language=transcript_language)
        return 0

    monkeypatch.setattr(cli, "save", fake_save)
    monkeypatch.setattr("sys.argv", ["snapvault", "save", "https://example.com/a",
                                     "--print", "--transcript-language", "tr"])
    assert cli.main() == 0
    assert seen["transcript_language"] == "tr"
    monkeypatch.setattr("sys.argv", ["snapvault", "https://example.com/a", "--print"])
    assert cli.main() == 0
    assert seen["transcript_language"] is None


def test_note_carries_the_transcript_warning(tmp_path, monkeypatch):
    class HTTP:
        def get(self, url, **kwargs):
            return SimpleNamespace(text='{"title": "Video", "author_name": "Channel"}',
                                   raise_for_status=lambda: None)

    def fake_transcript(url, ctx):
        ctx.transcript_warning = "transcript language fr not available; available languages: en"
        return "en", [(0, "Hello")]

    monkeypatch.setattr(youtube, "fetch_transcript", fake_transcript)
    note = youtube.extract({"kind": "url", "url": URL}, Context(tmp_path, HTTP()))
    assert note.warnings == ["transcript language fr not available; available languages: en"]
    assert note.metadata["transcript"] == "en"
    assert "Hello" in render_blocks(note.blocks)
