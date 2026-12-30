import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, lobsters
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://lobste.rs/s/abc123"
FIXTURE = Path(__file__).parent / "fixtures" / "lobsters.json"
API_URL = "https://lobste.rs/s/abc123.json"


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


def run(tmp_path, result, url=URL):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "lobsters"
    assert http.calls == [(API_URL, None)]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, URL + "/", URL + "/sample-lobster-story", URL + "/sample-title/?ref=1#c1",
    "https://www.lobste.rs/s/abc123/sample-title",
])
def test_story(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "Example library bug"
    assert note.metadata == {"author": "alice", "tags": ["linux", "security"]}
    assert note.warnings == []
    assert "Submitted by alice" in body
    assert "[Open on Lobsters]" not in body
    assert "(<https://example.org/articles/example-bug>)" in body
    assert "Tags: linux, security" in body
    assert body.startswith("Submitted by alice\n\n")
    assert "## Comments\n\n### bob\n\nFirst top-level comment.\n\nSecond paragraph." in body
    assert "\n\n### carol\n\nAnother top-level comment." in body
    assert body.endswith("\n\n### erin\n\nLast top-level comment, with a link to https://example.org/other.")
    assert "### dave" not in body
    assert "A reply that is not shown" not in body
    assert "[deleted]" not in body


@pytest.mark.parametrize("url", [
    "https://lobste.rs/", "https://lobste.rs/s/", "https://lobste.rs/s/abc123/extra/more",
    "https://lobste.rs/stories", "https://lobste.rs/u/example", "https://example.org/s/abc123",
    "https://lobste.rs/s/abc123-two",
])
def test_other_pages_do_not_match(url):
    assert not lobsters.matches({"kind": "url", "url": url})
    assert not lobsters.matches({"kind": "text", "text": URL})


def test_deleted_comments_are_skipped_and_ten_are_kept(tmp_path):
    comments = []
    for index in range(1, 15):
        comments.append({
            "commenting_user": f"user{index}",
            "comment_plain": f"Comment {index}",
            "is_deleted": index in {2, 6},
            "parent_comment": None,
            "depth": 0,
        })
        comments.append({
            "commenting_user": "nested",
            "comment_plain": "Nested reply",
            "is_deleted": False,
            "parent_comment": "parent",
            "depth": 1,
        })
    comments.insert(4, {"commenting_user": None, "comment_plain": None, "is_deleted": True})
    data = {"title": "Many comments", "url": "https://example.org/story", "submitter_user": "alice", "comments": comments}
    note, body = run(tmp_path, json.dumps(data))
    expected = [1, 3, 4, 5, 7, 8, 9, 10, 11, 12]
    assert [line for line in body.splitlines() if line.startswith("### ")] == [
        f"### user{index}" for index in expected
    ]
    assert [line for line in body.splitlines() if line.startswith("Comment ")] == [
        f"Comment {index}" for index in expected
    ]
    assert "user13" not in body and "user14" not in body and "nested" not in body
    assert note.metadata == {"author": "alice"}
    expected_body = "Submitted by alice\n\n[https://example.org/story](<https://example.org/story>)\n\n## Comments"
    expected_body += "".join(f"\n\n### user{index}\n\nComment {index}" for index in expected)
    assert body == expected_body


def test_text_post_without_url_or_tags_links_story_page(tmp_path):
    data = {"title": "Ask Lobsters", "url": "", "submitter_user": "alice", "comments": []}
    note, body = run(tmp_path, json.dumps(data))
    assert note.title == "Ask Lobsters"
    assert note.metadata == {"author": "alice"}
    assert note.warnings == []
    assert body == "Submitted by alice\n\n[https://lobste.rs/s/abc123](<https://lobste.rs/s/abc123>)"
    assert "## Comments" not in body


@pytest.mark.parametrize(("result", "warning"), [
    (OSError("offline"), "fetch failed: network error"),
    ("", "parse failed: invalid story metadata"),
    ("not json", "parse failed: invalid story metadata"),
    ("[]", "parse failed: invalid story metadata"),
    ("{}", "parse failed: invalid story metadata"),
    ('{"title": 42}', "parse failed: invalid story metadata"),
    ('{"title": "   "}', "parse failed: invalid story metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert (note.title, body) == (fallback_title(URL), f"[Open on Lobsters](<{URL}>)")
    assert note.warnings == [warning]
