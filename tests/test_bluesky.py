import json
from pathlib import Path

import pytest

from snapvault.extractors import bluesky, extract
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://bsky.app/profile/sample.example.org/post/3abc"
FIXTURE = Path(__file__).parent / "fixtures" / "bluesky.json"


class Response:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class HTTP:
    """Fake client: serves one body, or raises when given an exception."""

    def __init__(self, result):
        self.result = result
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs.get("params")))
        if isinstance(self.result, Exception):
            raise self.result
        return Response(self.result)


def run(tmp_path, result, url=URL, profile="sample.example.org"):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "bluesky"
    assert http.calls == [("https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread", {
        "uri": f"at://{profile}/app.bsky.feed.post/3abc", "depth": 0, "parentHeight": 0})]
    return note, render_blocks(note.blocks)


def changed(author=None, text="Sample *post* text", embed=None):
    data = json.loads(FIXTURE.read_text())
    data["thread"]["post"]["author"].update(author or {})
    data["thread"]["post"]["record"]["text"] = text
    if embed is not None:
        data["thread"]["post"]["embed"] = embed
    return json.dumps(data)


@pytest.mark.parametrize(("url", "profile"), [
    (URL, "sample.example.org"), (URL + "/?ref=share", "sample.example.org"),
    ("https://bsky.app/profile/did:plc:abc123/post/3abc", "did:plc:abc123"),
    ("https://bsky.app/profile/did%3Aplc%3Aabc123/post/3abc", "did:plc:abc123"),
])
def test_post(tmp_path, url, profile):
    note, body = run(tmp_path, FIXTURE.read_text(), url, profile)
    assert (note.title, body) == ("Post by Sample Author", r"Sample \*post\* text")
    assert note.metadata == {"author": "sample.example.org"}
    assert note.warnings == []


def test_post_without_name_or_text(tmp_path):
    note, body = run(tmp_path, changed({"displayName": ""}, ""))
    assert (note.title, body) == ("Post by sample.example.org", f"[Open post](<{URL}>)")
    assert note.warnings == []


@pytest.mark.parametrize("url", [
    "https://bsky.app/", "https://bsky.app/profile/sample.example.org",
    URL + "/liked-by", "https://example.org/profile/sample.example.org/post/3abc",
])
def test_other_pages_do_not_match(url):
    assert not bluesky.matches({"kind": "url", "url": url})
    assert not bluesky.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize(("result", "warning"), [
    (OSError("offline"), "fetch failed: network error"),
    ("not json", "parse failed: invalid post metadata"),
    ("[]", "parse failed: invalid post metadata"),
    ('{"thread": {"notFound": true}}', "parse failed: invalid post metadata"),
    (changed(text=1), "parse failed: invalid post metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert (note.title, body) == (fallback_title(URL), f"[Open post](<{URL}>)")
    assert note.warnings == [warning]


PHOTOS = {"images": [
    {"fullsize": "https://cdn.example.org/1.jpg", "alt": "A cat"},
    {"fullsize": "https://cdn.example.org/2.jpg", "alt": ""},
]}


def test_photos_follow_the_text(tmp_path):
    note, body = run(tmp_path, changed(embed=PHOTOS))
    assert body == (r"Sample \*post\* text" "\n\n"
                    "[Image: A cat](<https://cdn.example.org/1.jpg>)\n\n"
                    "[Image: Photo](<https://cdn.example.org/2.jpg>)")
    assert note.metadata == {"author": "sample.example.org"}
    assert note.warnings == []


def test_post_with_only_photos(tmp_path):
    note, body = run(tmp_path, changed(text="", embed={"images": [
        {"fullsize": "https://cdn.example.org/1.jpg", "alt": "A cat"}]}))
    assert (note.title, body) == ("Post by Sample Author",
                                  "[Image: A cat](<https://cdn.example.org/1.jpg>)")
    assert note.warnings == []


@pytest.mark.parametrize("embed", [
    None, [], {}, {"images": None},
    {"images": ["x", {}, {"fullsize": 42, "alt": "Bad"}, {"fullsize": ""}]},
    {"video": {"playlist": "https://cdn.example.org/video.m3u8"}},
])
def test_post_without_valid_photos_is_unchanged(tmp_path, embed):
    note, body = run(tmp_path, changed(embed=embed))
    assert body == r"Sample \*post\* text"
    assert note.warnings == []
