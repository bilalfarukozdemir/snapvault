import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, hackernews
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

FIXTURE = Path(__file__).parent / "fixtures" / "hackernews.json"
COMMENTS_FIXTURE = Path(__file__).parent / "fixtures" / "hackernews_comments.json"
URL = "https://news.ycombinator.com/item?id=123"
CAPTURE = {"kind": "url", "url": URL}
ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/123.json"
COMMENTS_URL = "https://hn.algolia.com/api/v1/items/123"


class Response:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        pass


class HTTP:
    def __init__(self, text=None, status_code=200, comments=None, comments_error=None):
        self.text = text
        self.status_code = status_code
        self.comments = comments
        self.comments_error = comments_error
        self.urls = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        if url.startswith("https://hn.algolia.com/"):
            if self.comments_error is not None:
                raise self.comments_error
            if self.comments is None:
                raise OSError("offline")
            return Response(self.comments)
        if self.text is None:
            raise OSError("offline")
        return Response(self.text, self.status_code)


@pytest.mark.parametrize("url,expected", [
    (URL, True),
    ("https://news.ycombinator.com/item?id=123&p=2#124", True),
    ("https://news.ycombinator.com/item", False),
    ("https://news.ycombinator.com/item?id=", False),
    ("https://news.ycombinator.com/item?id=../user/x", False),
    ("https://news.ycombinator.com/item?id=%C2%B2", False),
    ("https://news.ycombinator.com/user?id=123", False),
    ("https://news.ycombinator.com/", False),
    ("https://example.org/item?id=123", False),
])
def test_matches(url, expected):
    assert hackernews.matches({"kind": "url", "url": url}) is expected


def test_does_not_match_text():
    assert not hackernews.matches({"kind": "text", "text": URL})


def test_story(tmp_path):
    http = HTTP(FIXTURE.read_text(), comments=COMMENTS_FIXTURE.read_text())
    note, source = extract(CAPTURE, Context(tmp_path, http))
    assert source == "hackernews"
    assert http.urls == [ITEM_URL, COMMENTS_URL]
    assert note.title == "Sample story"
    assert note.metadata == {"author": "example_user"}
    assert note.warnings == []
    body = render_blocks(note.blocks)
    assert "Posted by example_user" in body
    assert "(<https://example.org/story>)" in body
    assert body.endswith(
        "## Comments\n\n"
        "### alice\n\nFirst by rank with [a link](<https://example.org/a>)\n\n"
        "### bob\n\nSecond by rank"
    )


def test_story_without_kids_makes_no_second_request(tmp_path):
    item = {"by": "example_user", "type": "story", "title": "Sample story"}
    for kids in (None, [], "124", [True]):
        if kids is not None:
            item["kids"] = kids
        http = HTTP(json.dumps(item))
        note = hackernews.extract(CAPTURE, Context(tmp_path, http))
        assert http.urls == [ITEM_URL]
        assert note.warnings == []
        assert "## Comments" not in render_blocks(note.blocks)


def test_first_ten_top_level_comments_in_rank_order(tmp_path):
    kids = list(range(10, 24))
    children = []
    for kid in reversed(kids):
        if kid in {11, 13, 15}:
            continue
        children.append({"id": kid, "author": f"user{kid}", "text": f"<p>Comment {kid}</p>"})
    children.extend([
        {"id": 11, "author": None, "text": None},
        {"id": 15, "author": "user15", "text": ""},
        {"id": 124, "author": "nested", "text": "<p>Not top level</p>"},
    ])
    item = {"by": "example_user", "type": "story", "title": "Sample story", "kids": kids}
    http = HTTP(json.dumps(item), comments=json.dumps({"id": 123, "children": children}))
    note = hackernews.extract(CAPTURE, Context(tmp_path, http))
    assert http.urls == [ITEM_URL, COMMENTS_URL]
    assert note.warnings == []
    body = render_blocks(note.blocks)
    included = [kid for kid in kids if kid not in {11, 13, 15}][:10]
    assert [line for line in body.splitlines() if line.startswith("### ")] == [
        f"### user{kid}" for kid in included
    ]
    assert [line for line in body.splitlines() if line.startswith("Comment ")] == [
        f"Comment {kid}" for kid in included
    ]
    assert "user23" not in body
    assert "nested" not in body
    assert body.count("## Comments") == 1


@pytest.mark.parametrize("kwargs, warning", [
    ({"comments_error": OSError("offline")}, "fetch failed: network error"),
    ({"comments": ""}, "parse failed: invalid comments"),
    ({"comments": "not json"}, "parse failed: invalid comments"),
    ({"comments": "[]"}, "parse failed: invalid comments"),
    ({"comments": '{"children": "x"}'}, "parse failed: invalid comments"),
])
def test_comment_failure_keeps_item_note_with_warning(tmp_path, kwargs, warning):
    http = HTTP(FIXTURE.read_text(), **kwargs)
    note, source = extract(CAPTURE, Context(tmp_path, http))
    assert source == "hackernews"
    assert http.urls == [ITEM_URL, COMMENTS_URL]
    assert note.title == "Sample story"
    assert note.metadata == {"author": "example_user"}
    assert note.warnings == [warning]
    body = render_blocks(note.blocks)
    assert body.endswith("(<https://example.org/story>)")
    assert "## Comments" not in body


def test_story_with_no_readable_comments_has_no_heading(tmp_path):
    item = {"by": "example_user", "type": "story", "title": "Sample story", "kids": [124]}
    comments = {"children": [{"id": 124, "author": None, "text": None}]}
    http = HTTP(json.dumps(item), comments=json.dumps(comments))
    note = hackernews.extract(CAPTURE, Context(tmp_path, http))
    assert http.urls == [ITEM_URL, COMMENTS_URL]
    assert note.warnings == []
    assert "## Comments" not in render_blocks(note.blocks)


def test_ask_hn_text_without_url(tmp_path):
    item = {
        "by": "example_user", "type": "story", "title": "Ask HN: Sample?",
        "text": 'First &amp; foremost<p>See <a href="https:&#x2F;&#x2F;example.org&#x2F;a">this</a>'
                '<script>hidden</script>',
    }
    note = hackernews.extract(CAPTURE, Context(tmp_path, HTTP(json.dumps(item))))
    assert note.title == "Ask HN: Sample?"
    assert render_blocks(note.blocks) == (
        "Posted by example_user\n\nFirst &amp; foremost\n\nSee [this](<https://example.org/a>)"
    )


def test_comment(tmp_path):
    item = {"by": "example_user", "type": "comment", "parent": 1, "text": "Sample reply"}
    note = hackernews.extract(CAPTURE, Context(tmp_path, HTTP(json.dumps(item))))
    assert note.title == "Comment by example_user"
    assert "Sample reply" in render_blocks(note.blocks)


@pytest.mark.parametrize("text,status_code,warning", [
    (None, 200, "fetch failed: network error"),
    ("", 503, "fetch failed: HTTP 503"),
    ("null", 200, "parse failed: invalid item metadata"),
    ("not json", 200, "parse failed: invalid item metadata"),
    ("[]", 200, "parse failed: invalid item metadata"),
    ('{"deleted": true, "id": 123, "type": "story"}', 200, "parse failed: invalid item metadata"),
    ('{"by": "example_user", "type": "story"}', 200, "parse failed: invalid item metadata"),
    ('{"by": "example_user", "title": 42}', 200, "parse failed: invalid item metadata"),
    ('{"by": " ", "title": "Sample"}', 200, "parse failed: invalid item metadata"),
])
def test_fallback(tmp_path, text, status_code, warning):
    note = hackernews.extract(CAPTURE, Context(tmp_path, HTTP(text, status_code)))
    assert note.title == fallback_title(URL)
    assert URL in render_blocks(note.blocks)
    assert note.warnings == [warning]
