import json
from pathlib import Path

import pytest
import requests

from snapvault.extractors import extract, github_gist
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://gist.github.com/octocat/6cad326836d38bd3a7ae"
FIXTURE = Path(__file__).parent / "fixtures" / "github_gist.json"
RAW = "https://gist.githubusercontent.com/octocat/6cad326836d38bd3a7ae/raw/large.txt"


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


def http_error(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(response=response)


def run(tmp_path, result, url=URL, api=None):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "github_gist"
    assert http.calls == [
        (api or "https://api.github.com/gists/6cad326836d38bd3a7ae", None)
    ]
    return note, render_blocks(note.blocks)


def fixture(**changes):
    return json.dumps(json.loads(FIXTURE.read_text()) | changes)


@pytest.mark.parametrize("url,api", [
    (URL, None),
    (URL + "/", None),
    (URL + "?file=hello.py", None),
    ("https://gist.github.com/6cad326836d38bd3a7ae", None),
    ("https://www.gist.github.com/octocat/6cad326836d38bd3a7ae", None),
    (URL + "/0f1e2d3c4b5a69788796", "https://api.github.com/gists/6cad326836d38bd3a7ae/0f1e2d3c4b5a69788796"),
])
def test_gist(tmp_path, url, api):
    note, body = run(tmp_path, FIXTURE.read_text(), url, api)
    assert note.title == "Sample gist for notes"
    assert note.metadata == {"id": "6cad326836d38bd3a7ae", "files": 3, "owner": "octocat"}
    assert body == (
        "## hello.py\n\n```python\nprint(\"hello world\")\n```\n\n"
        "## notes.md\n\n```markdown\n# Notes\n\nA list.\n```\n\n"
        f"## large.txt\n\n[Open file](<{RAW}>)"
    )
    assert note.warnings == []


@pytest.mark.parametrize("url", [
    "https://gist.github.com/",
    "https://gist.github.com/discover",
    "https://gist.github.com/octocat",
    "https://gist.github.com/octocat/6cad326836d38bd3a7ae/raw",
    "https://gist.github.com/octocat/6cad326836d38bd3a7ae/0f1e",
    "https://gist.github.com/octocat/6cad326836d38bd3a7ae/a/b",
    "https://gist.github.com/octo_cat/6cad326836d38bd3a7ae",
    "https://gist.github.com/../6cad326836d38bd3a7ae",
    "https://example.org/octocat/6cad326836d38bd3a7ae",
    "https://gist.github.com.example.org/octocat/6cad326836d38bd3a7ae",
    "https://example.org@gist.github.com/octocat/6cad326836d38bd3a7ae",
    "https://gist.github.com:1234/octocat/6cad326836d38bd3a7ae",
    "ftp://gist.github.com/octocat/6cad326836d38bd3a7ae",
])
def test_other_pages_do_not_match(url):
    assert not github_gist.matches({"kind": "url", "url": url})
    assert not github_gist.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("result,warning", [
    (http_error(403), "fetch failed: HTTP 403"),
    (http_error(404), "fetch failed: HTTP 404"),
    (OSError("offline"), "fetch failed: network error"),
    ("[]", "parse failed: invalid gist metadata"),
    ("not json", "parse failed: invalid gist metadata"),
    ("{}", "parse failed: invalid gist metadata"),
    ('{"files": {}}', "parse failed: invalid gist metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open on GitHub Gist](<{URL}>)"
    assert note.warnings == [warning]


def test_missing_description_uses_fallback_title(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    payload["description"] = None
    payload["owner"] = None
    del payload["files"]["large.txt"]
    note, body = run(tmp_path, json.dumps(payload))
    assert note.title == fallback_title(URL)
    assert note.metadata == {"id": "6cad326836d38bd3a7ae", "files": 2}
    assert "## large.txt" not in body
    assert note.warnings == []


@pytest.mark.parametrize("changes", [
    {"files": {"a.txt": 42}},
    {"files": {"a.txt": {"filename": "", "content": "x"}}},
    {"files": {"a.txt": {"filename": "a.txt"}}},
    {"files": {"a.txt": {"filename": "a.txt", "content": 5}}},
])
def test_invalid_gist_metadata(tmp_path, changes):
    note, body = run(tmp_path, fixture(**changes))
    assert note.title == fallback_title(URL)
    assert body == f"[Open on GitHub Gist](<{URL}>)"
    assert note.warnings == ["parse failed: invalid gist metadata"]


def test_truncated_file_without_raw_url_links_to_page(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    payload["files"] = {
        "large.txt": {"filename": "large.txt", "truncated": True, "raw_url": 42}
    }
    note, body = run(tmp_path, json.dumps(payload))
    assert body == f"## large.txt\n\n[Open file](<{URL}>)"
    assert note.metadata["files"] == 1


def test_unknown_file_extension_has_no_language(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    payload["files"] = {
        "Makefile": {"filename": "Makefile", "content": "all:\n\techo hi\n"}
    }
    _note, body = run(tmp_path, json.dumps(payload))
    assert body == "## Makefile\n\n```\nall:\n    echo hi\n```"


def test_file_name_heading_is_escaped(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    payload["files"] = {
        "odd.txt": {"filename": "<b>*odd*</b>.txt", "content": "x"}
    }
    _note, body = run(tmp_path, json.dumps(payload))
    assert "<b>" not in body
    assert "&lt;b&gt;" in body
    assert "\\*odd\\*" in body
