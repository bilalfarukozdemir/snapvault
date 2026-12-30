import json
from pathlib import Path

import pytest
import requests

from snapvault.extractors import extract, github_commit
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://github.com/example/sample/commit/7fff56f5172c48b6f3aedf17ee14ef5c2533dfd1"
SHORT = "https://github.com/example/sample/commit/7fff56f"
API = "https://api.github.com/repos/example/sample/commits/7fff56f5172c48b6f3aedf17ee14ef5c2533dfd1"
FIXTURE = Path(__file__).parent / "fixtures" / "github_commit.json"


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
        self.calls.append(url)
        if isinstance(self.result, Exception):
            raise self.result
        return Response(self.result)


def http_error(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(response=response)


def fixture(**changes):
    data = json.loads(FIXTURE.read_text())
    if "commit" in changes:
        data["commit"] = data["commit"] | changes.pop("commit")
    return json.dumps(data | changes)


def run(tmp_path, result, url=URL, expected_api=API):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "github_commit"
    assert http.calls == [expected_api]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, URL + "/", URL + "?diff=split#diff-1", "https://www.github.com/example/sample/commit/"
    + URL.rsplit("/", 1)[-1],
])
def test_commit_note(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "Fix session cookie handling"
    assert note.metadata == {"author": "Jane Doe", "date": "2026-01-02T03:04:05Z"}
    assert note.warnings == []
    assert body == (
        "Commit by Jane Doe on 2026-01-02T03:04:05Z\n\n"
        "Keep the cookie flags when refreshing.\n\n"
        "Closes \\#4494.\n\n"
        "Changed files:\n\n"
        "- src/flask/sessions.py (+12, -3)\n"
        "- tests/test_sessions.py (+24, -0)"
    )


def test_short_sha_uses_the_given_sha(tmp_path):
    note, _ = run(tmp_path, FIXTURE.read_text(), SHORT, expected_api=API.replace(
        "7fff56f5172c48b6f3aedf17ee14ef5c2533dfd1", "7fff56f"))
    assert note.title == "Fix session cookie handling"


def test_missing_author_uses_account_login_and_message_only_title(tmp_path):
    result = fixture(commit={"author": None, "message": "Single line"})
    note, body = run(tmp_path, result)
    assert note.title == "Single line"
    assert note.metadata == {"author": "janedoe"}
    assert body == ("Commit by janedoe\n\n"
                    "Changed files:\n\n"
                    "- src/flask/sessions.py (+12, -3)\n"
                    "- tests/test_sessions.py (+24, -0)")


def test_no_files(tmp_path):
    _, body = run(tmp_path, fixture(files=[]))
    assert "Changed files:" not in body
    assert "No files changed." in body


@pytest.mark.parametrize("path", [
    "/example/sample", "/example/sample/commits", "/example/sample/commit",
    "/example/sample/commit/xyz", "/example/sample/commit/123456", "/orgs/example/commit/abcdef0",
    "/example/../commit/abcdef0",
])
def test_other_pages_do_not_match(path):
    assert not github_commit.matches({"kind": "url", "url": "https://github.com" + path})
    assert not github_commit.matches(
        {"kind": "url", "url": "https://example.org/example/sample/commit/abcdef0"})
    assert not github_commit.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("result,warning", [
    (http_error(404), "fetch failed: HTTP 404"),
    (http_error(403), "fetch failed: HTTP 403"),
    (OSError("offline"), "fetch failed: network error"),
    ('{"message": "No commit found"}', "parse failed: invalid commit metadata"),
    (fixture(commit={"message": 42}), "parse failed: invalid commit metadata"),
    (fixture(commit={"message": "   "}), "parse failed: invalid commit metadata"),
    (fixture(files="nope"), "parse failed: invalid commit metadata"),
    (fixture(files=[{"filename": "a.py", "additions": "1", "deletions": 0}]),
     "parse failed: invalid commit metadata"),
    ("not json", "parse failed: invalid commit metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open commit on GitHub](<{URL}>)"
    assert note.warnings == [warning]
