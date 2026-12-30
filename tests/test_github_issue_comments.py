import json
from pathlib import Path

from snapvault.extractors import extract
from snapvault.models import Context
from snapvault.render import render_blocks

URL = "https://github.com/example/sample/issues/7"
FIXTURE = Path(__file__).parent / "fixtures" / "github_issue.json"
COMMENTS_URL = "https://api.github.com/repos/example/sample/issues/7/comments?per_page=30"


class Response:
    def __init__(self, data):
        self.text = data if isinstance(data, str) else json.dumps(data)

    def raise_for_status(self):
        pass


class HTTP:
    def __init__(self, issue, comments=None):
        self.issue = issue
        self.comments = comments
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        if url == COMMENTS_URL:
            if isinstance(self.comments, Exception):
                raise self.comments
            return Response(self.comments)
        return Response(self.issue)


def issue(**changes):
    return json.loads(FIXTURE.read_text()) | changes


def run(tmp_path, issue_data, comments=None):
    http = HTTP(issue_data, comments)
    note, source = extract({"kind": "url", "url": URL}, Context(tmp_path, http))
    assert source == "github_issue"
    return note, render_blocks(note.blocks), http


def test_comments_follow_first_post_under_author_headings(tmp_path):
    comments = [
        {"user": {"login": "alice"}, "body": "First comment.\r\n\r\nSecond paragraph."},
        {"user": {"login": "bob"}, "body": "Thanks!"},
        {"user": None, "body": "No author."},
    ]
    note, body, http = run(tmp_path, issue(comments=3), comments)
    assert http.calls == [
        "https://api.github.com/repos/example/sample/issues/7",
        COMMENTS_URL,
    ]
    assert note.warnings == []
    assert body.endswith(
        "Issue by example-user (open)\n\n"
        "First \\*line\\*  \nSecond line\n\nLast paragraph.\n\n"
        "## alice\n\nFirst comment.\n\nSecond paragraph.\n\n"
        "## bob\n\nThanks!\n\n"
        "## Comment\n\nNo author."
    )


def test_more_than_thirty_comments_links_to_github(tmp_path):
    comments = [{"user": {"login": f"user{i}"}, "body": f"Comment {i}."} for i in range(30)]
    note, body, http = run(tmp_path, issue(comments=35), comments)
    assert http.calls[-1] == COMMENTS_URL
    assert len([line for line in body.splitlines() if line.startswith("## ")]) == 30
    assert ("5 more comments on GitHub: "
            "[read all comments](<https://github.com/example/sample/issues/7#comments>)") in body
    assert note.warnings == []


def test_one_more_comment_uses_singular(tmp_path):
    comments = [{"user": {"login": "alice"}, "body": "Hi."}]
    _, body, _ = run(tmp_path, issue(comments=2), comments)
    assert "1 more comment on GitHub:" in body


def test_issue_without_comments_makes_no_second_request(tmp_path):
    _, body, http = run(tmp_path, issue(comments=0))
    assert http.calls == ["https://api.github.com/repos/example/sample/issues/7"]
    assert "## " not in body


def test_comment_request_failure_keeps_first_post_with_warning(tmp_path):
    note, body, http = run(tmp_path, issue(comments=2), OSError("offline"))
    assert http.calls[-1] == COMMENTS_URL
    assert body == ("Issue by example-user (open)\n\n"
                    "First \\*line\\*  \nSecond line\n\nLast paragraph.")
    assert note.warnings == ["fetch failed: network error"]


def test_invalid_comment_response_keeps_first_post_with_warning(tmp_path):
    for result in ({}, [1], '{"message": "moved"}', "not json"):
        note, body, _ = run(tmp_path, issue(comments=2), result)
        assert note.warnings == ["parse failed: invalid comment metadata"]
        assert body.startswith("Issue by example-user (open)\n\n")
