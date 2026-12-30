import json
from pathlib import Path

import pytest
import requests

from snapvault.extractors import extract, github, github_issue
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://github.com/example/sample/issues/7"
PULL = "https://github.com/example/sample/pull/7"
FIXTURE = Path(__file__).parent / "fixtures" / "github_issue.json"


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


def http_error(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(response=response)


def run(tmp_path, result, url=URL):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "github_issue"
    assert http.calls == [("https://api.github.com/repos/example/sample/issues/7", None)]
    return note, render_blocks(note.blocks)


def fixture(**changes):
    return json.dumps(json.loads(FIXTURE.read_text()) | changes)


@pytest.mark.parametrize("url", [
    URL, URL + "/", URL + "?q=1#issuecomment-1", "https://www.github.com/example/sample/issues/7",
])
def test_issue(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "Sample issue"
    assert note.metadata == {"author": "example-user", "state": "open"}
    assert body == ("Issue by example-user (open)\n\n"
                    "First \\*line\\*  \nSecond line\n\nLast paragraph.")
    assert note.warnings == []


@pytest.mark.parametrize("state,merged_at,expected", [
    ("open", None, "open"), ("closed", None, "closed"),
    ("closed", "2026-01-01T00:00:00Z", "merged"),
])
def test_pull_request(tmp_path, state, merged_at, expected):
    result = fixture(state=state, pull_request={"merged_at": merged_at})
    note, body = run(tmp_path, result, PULL)
    assert body.startswith(f"Pull request by example-user ({expected})\n\n")
    assert note.metadata["state"] == expected


def test_missing_author_and_description(tmp_path):
    note, body = run(tmp_path, fixture(user=None, body=None))
    assert (note.title, body, note.warnings) == ("Sample issue", "Issue (open)", [])
    assert note.metadata == {"state": "open"}


@pytest.mark.parametrize("path", [
    "/example/sample", "/example/sample/issues", "/example/sample/issues/new",
    "/example/sample/issues/0", "/example/sample/pulls", "/example/sample/pull/7/files",
    "/example/sample/discussions/7", "/orgs/example/issues/7", "/example/../issues/7",
])
def test_other_pages_do_not_match(path):
    assert not github_issue.matches({"kind": "url", "url": "https://github.com" + path})
    assert not github_issue.matches({"kind": "url", "url": "https://example.org/a/b/issues/7"})
    assert not github_issue.matches({"kind": "text", "text": URL})


def test_repository_extractor_ignores_issues():
    assert not github.matches({"kind": "url", "url": URL})
    assert not github.matches({"kind": "url", "url": PULL})


@pytest.mark.parametrize("result,warning", [
    (http_error(403), "fetch failed: HTTP 403"),
    (http_error(404), "fetch failed: HTTP 404"),
    (OSError("offline"), "fetch failed: network error"),
    (fixture(title=42), "parse failed: invalid issue metadata"),
    (fixture(title=" "), "parse failed: invalid issue metadata"),
    (fixture(state=None), "parse failed: invalid issue metadata"),
    (fixture(body=["x"]), "parse failed: invalid issue metadata"),
    (fixture(user="x"), "parse failed: invalid issue metadata"),
    ('{"message": "moved"}', "parse failed: invalid issue metadata"),
    ("[]", "parse failed: invalid issue metadata"),
    ("not json", "parse failed: invalid issue metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open on GitHub](<{URL}>)"
    assert note.warnings == [warning]


HTML_BODY = (
    '<p><strong>This issue tracker is a tool</strong> for '
    '<a href="https://example.org/guide">the guide</a>.</p>'
    '<ul><li>First item</li><li>Second <code>value</code></li></ul>'
    '<div class="highlight highlight-source-python"><pre>print("hi")</pre></div>'
)


def test_issue_body_html_becomes_markdown(tmp_path):
    note, body = run(tmp_path, fixture(body_html=HTML_BODY))
    assert note.title == "Sample issue"
    assert note.warnings == []
    assert body == (
        "Issue by example-user (open)\n\n"
        "**This issue tracker is a tool** for [the guide](<https://example.org/guide>).\n\n"
        "- First item\n- Second `value`\n\n"
        "```python\nprint(\"hi\")\n```"
    )


def test_issue_body_html_empty_or_broken_falls_back_to_plain_text(tmp_path):
    note, body = run(tmp_path, FIXTURE.read_text())
    assert r"First \*line\*" in body
    note, body = run(tmp_path, fixture(body_html="  "))
    assert r"First \*line\*" in body
    assert note.warnings == []
