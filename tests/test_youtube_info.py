import pytest

from snapvault.extractors import youtube
from snapvault.models import Context
from snapvault.render import render_blocks

ID = "jNQXAC9IVRw"
URL = f"https://www.youtube.com/watch?v={ID}"
OEMBED = '{"title": "Sample video", "author_name": "Sample channel"}'
PLAYER = ('<html><head><meta itemprop="datePublished" content="2024-05-01T10:00:00Z"></head>'
          '<script>var ytInitialPlayerResponse = {"videoDetails": {"shortDescription": "First line\\n\\nChapters: 0:00 Intro", '
          '"lengthSeconds": "125"}};</script></html>')


class Response:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class HTTP:
    def __init__(self, page=PLAYER, page_error=None):
        self.page = page
        self.page_error = page_error
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs.get("params")))
        if url == "https://www.youtube.com/oembed":
            return Response(OEMBED)
        if self.page_error is not None:
            raise self.page_error
        return Response(self.page)


def run(tmp_path, monkeypatch, page=PLAYER, page_error=None, transcript=None):
    monkeypatch.setattr(youtube, "fetch_transcript", lambda url, ctx: transcript)
    http = HTTP(page, page_error)
    note = youtube.extract({"kind": "url", "url": URL}, Context(tmp_path, http))
    assert http.calls[0] == ("https://www.youtube.com/oembed", {"url": URL, "format": "json"})
    assert http.calls[1] == ("https://www.youtube.com/watch", {"v": ID})
    return note, render_blocks(note.blocks)


def test_description_length_and_date(tmp_path, monkeypatch):
    note, body = run(tmp_path, monkeypatch)
    assert note.metadata == {"channel": "Sample channel", "length": 125, "published": "2024-05-01T10:00:00Z"}
    assert "First line" in body and "Chapters: 0:00 Intro" in body
    assert "Transcript unavailable." in body
    assert note.warnings == []


def test_description_comes_before_the_transcript(tmp_path, monkeypatch):
    note, body = run(tmp_path, monkeypatch, transcript=("en", [(0, "Hello")]))
    assert note.metadata == {"channel": "Sample channel", "length": 125,
                             "published": "2024-05-01T10:00:00Z", "transcript": "en"}
    assert body.index("Chapters: 0:00 Intro") < body.index("## Transcript") < body.index("[0:00]")


def test_date_with_content_before_itemprop(tmp_path, monkeypatch):
    page = '<meta content="2023-01-02" itemprop="datePublished">'
    note, _ = run(tmp_path, monkeypatch, page=page)
    assert note.metadata == {"channel": "Sample channel", "published": "2023-01-02"}


@pytest.mark.parametrize("page", [
    "", "<html>no player</html>", "var ytInitialPlayerResponse = {broken</script>",
    'var ytInitialPlayerResponse = {"videoDetails": null};',
    'var ytInitialPlayerResponse = {"videoDetails": {"shortDescription": 42, "lengthSeconds": "abc"}};',
    'var ytInitialPlayerResponse = {"videoDetails": {"shortDescription": "   ", "lengthSeconds": "-1"}};',
    '<meta itemprop="datePublished" content="  "><meta content="" itemprop="datePublished">',
])
def test_unusable_page_adds_nothing(tmp_path, monkeypatch, page):
    note, body = run(tmp_path, monkeypatch, page=page)
    assert note.metadata == {"channel": "Sample channel"}
    assert note.warnings == []
    assert "Channel: Sample channel" in body


def test_unreadable_page_keeps_the_note_and_adds_no_warning(tmp_path, monkeypatch):
    note, body = run(tmp_path, monkeypatch, page_error=OSError("blocked"))
    assert note.metadata == {"channel": "Sample channel"}
    assert note.warnings == []
    assert "Channel: Sample channel" in body and "Transcript unavailable." in body


def test_integer_length_seconds_and_no_description(tmp_path, monkeypatch):
    page = '<script>ytInitialPlayerResponse = {"videoDetails": {"lengthSeconds": 0}};</script>'
    note, body = run(tmp_path, monkeypatch, page=page)
    assert note.metadata == {"channel": "Sample channel", "length": 0}
    assert "Channel: Sample channel" in body and "Transcript unavailable." in body


def test_url_without_a_video_id_skips_the_page(tmp_path, monkeypatch):
    monkeypatch.setattr(youtube, "fetch_transcript", lambda url, ctx: None)
    http = HTTP()
    note = youtube.extract({"kind": "url", "url": "https://youtu.be/example"}, Context(tmp_path, http))
    assert [call[0] for call in http.calls] == ["https://www.youtube.com/oembed"]
    assert note.metadata == {"channel": "Sample channel"}
