import json
from pathlib import Path

import pytest
import requests

from snapvault.extractors import extract, github_release
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://github.com/pallets/flask/releases/tag/3.0.0"
FIXTURE = Path(__file__).parent / "fixtures" / "github_release.json"
API = "https://api.github.com/repos/pallets/flask/releases/tags/3.0.0"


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


def run(tmp_path, result, url=URL, api=API):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "github_release"
    assert http.calls == [(api, None)]
    return note, render_blocks(note.blocks)


def fixture(**changes):
    return json.dumps(json.loads(FIXTURE.read_text()) | changes)


@pytest.mark.parametrize("url", [
    URL,
    URL + "/",
    URL + "?tab=readme",
    "https://www.github.com/pallets/flask/releases/tag/3.0.0",
])
def test_release(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "Flask 3.0.0"
    assert note.metadata == {"repository": "pallets/flask", "tag": "3.0.0", "date": "2023-09-30"}
    assert "Repository: pallets/flask" in body
    assert "Date: 2023-09-30" in body
    assert "Drop Python 3.7." in body
    assert "Use \\*click\\* for commands." in body
    assert "Thanks to all contributors." in body
    assert f"[Open release on GitHub](<{url}>)" in body
    assert note.warnings == []


def test_tag_with_slash_is_encoded_for_the_api(tmp_path):
    url = "https://github.com/example/sample/releases/tag/release%2F1.0"
    note, body = run(
        tmp_path, fixture(name="Release 1.0", tag_name="release/1.0"), url,
        "https://api.github.com/repos/example/sample/releases/tags/release%2F1.0",
    )
    assert note.metadata == {"repository": "example/sample", "tag": "release/1.0", "date": "2023-09-30"}
    assert f"[Open release on GitHub](<{url}>)" in body


def test_name_falls_back_to_tag(tmp_path):
    note, _body = run(tmp_path, fixture(name=None, tag_name="v2.1.0"))
    assert note.title == "v2.1.0"
    note, _body = run(tmp_path, fixture(name="   ", tag_name="v2.1.0"))
    assert note.title == "v2.1.0"


def test_missing_body_and_created_at_fallback(tmp_path):
    note, body = run(tmp_path, fixture(body=None, published_at=None))
    assert note.metadata["date"] == "2023-09-30"
    assert body == (
        "Repository: pallets/flask  \nDate: 2023-09-30\n\n"
        f"[Open release on GitHub](<{URL}>)"
    )


@pytest.mark.parametrize("url", [
    "https://github.com/pallets/flask/releases",
    "https://github.com/pallets/flask/releases/tag/",
    "https://github.com/pallets/flask/releases/tag",
    "https://github.com/orgs/flask/releases/tag/3.0.0",
    "https://github.com/../flask/releases/tag/3.0.0",
    "https://github.com/pallets/../releases/tag/3.0.0",
    "https://example.org/pallets/flask/releases/tag/3.0.0",
    "https://github.com.example.org/pallets/flask/releases/tag/3.0.0",
    "https://example.org@github.com/pallets/flask/releases/tag/3.0.0",
    "https://github.com:1234/pallets/flask/releases/tag/3.0.0",
    "ftp://github.com/pallets/flask/releases/tag/3.0.0",
])
def test_other_pages_do_not_match(url):
    assert not github_release.matches({"kind": "url", "url": url})
    assert not github_release.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("result,warning", [
    (http_error(403), "fetch failed: HTTP 403"),
    (http_error(404), "fetch failed: HTTP 404"),
    (OSError("offline"), "fetch failed: network error"),
    ("[]", "parse failed: invalid release metadata"),
    ("not json", "parse failed: invalid release metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open release on GitHub](<{URL}>)"
    assert note.warnings == [warning]


@pytest.mark.parametrize("changes", [
    {"name": None, "tag_name": None},
    {"name": 42, "tag_name": ""},
    {"published_at": None, "created_at": None},
    {"published_at": 123},
    {"published_at": "   "},
    {"body": ["not", "text"]},
])
def test_invalid_release_metadata(tmp_path, changes):
    note, body = run(tmp_path, fixture(**changes))
    assert note.title == fallback_title(URL)
    assert body == f"[Open release on GitHub](<{URL}>)"
    assert note.warnings == ["parse failed: invalid release metadata"]
