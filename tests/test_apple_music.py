import json
from pathlib import Path

import pytest

from snapvault.extractors import apple_music, extract
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://music.apple.com/us/album/1989-taylors-version/1708308989"
FIXTURE = Path(__file__).parent / "fixtures" / "apple_music.json"


class Response:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class HTTP:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs.get("params")))
        if isinstance(self.result, Exception):
            raise self.result
        return Response(self.result)


def run(tmp_path, result, url=URL, country="us"):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "apple_music"
    assert http.calls == [
        ("https://itunes.apple.com/lookup", {"id": "1708308989", "country": country})
    ]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url,country", [
    (URL, "us"),
    (URL + "/", "us"),
    ("https://music.apple.com/gb/album/1989-taylors-version/1708308989?l=en", "gb"),
    ("https://music.apple.com/JP/album/some-album/1708308989", "jp"),
])
def test_album(tmp_path, url, country):
    note, body = run(tmp_path, FIXTURE.read_text(), url, country)
    assert note.title == "1989 (Taylor's Version)"
    assert note.metadata == {
        "artist": "Taylor Swift", "genre": "Pop", "released": "2023-10-27", "tracks": 22,
    }
    assert "Artist: Taylor Swift" in body
    assert "Genre: Pop" in body
    assert "Released: 2023-10-27" in body
    assert "Tracks: 22" in body
    assert f"[Open in Apple Music](<{url}>)" in body
    assert note.warnings == []


@pytest.mark.parametrize("url", [
    "https://music.apple.com/us/song/blank-space/1708309999",
    "https://music.apple.com/us/album/1989-taylors-version/1708308989?i=1708309999",
    "https://music.apple.com/us/album/1989-taylors-version/",
    "https://music.apple.com/usa/album/some-album/1708308989",
    "https://music.apple.com/us/album/some-album/abc",
    "https://music.apple.com/us/album/some-album/1708308989/tracks",
    "https://example.org/us/album/some-album/1708308989",
    "https://music.apple.com:1234/us/album/some-album/1708308989",
    "https://example.org@music.apple.com/us/album/some-album/1708308989",
    "ftp://music.apple.com/us/album/some-album/1708308989",
])
def test_other_pages_do_not_match(url):
    assert not apple_music.matches({"kind": "url", "url": url})
    assert not apple_music.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("key,value", [
    ("collectionName", ""),
    ("artistName", None),
    ("primaryGenreName", []),
    ("releaseDate", "2023"),
    ("releaseDate", 20231027),
    ("trackCount", "22"),
    ("trackCount", 0),
    ("collectionName", 42),
])
def test_invalid_metadata_falls_back(tmp_path, key, value):
    payload = json.loads(FIXTURE.read_text())
    payload["results"][0][key] = value
    note, body = run(tmp_path, json.dumps(payload))
    assert note.title == fallback_title(URL)
    assert body == f"[Open in Apple Music](<{URL}>)"
    assert note.warnings == ["parse failed: invalid album metadata"]


@pytest.mark.parametrize("result,warning", [
    (OSError("offline"), "fetch failed: network error"),
    ("not json", "parse failed: invalid album metadata"),
    ("[]", "parse failed: invalid album metadata"),
    ('{"resultCount": 0, "results": []}', "parse failed: invalid album metadata"),
    ('{"resultCount": true, "results": [{}]}', "parse failed: invalid album metadata"),
    ('{"resultCount": 1, "results": []}', "parse failed: invalid album metadata"),
    ('{"resultCount": 1, "results": [42]}', "parse failed: invalid album metadata"),
    ('{"resultCount": 1, "results": [{"trackId": 999}]}', "parse failed: invalid album metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open in Apple Music](<{URL}>)"
    assert note.warnings == [warning]
