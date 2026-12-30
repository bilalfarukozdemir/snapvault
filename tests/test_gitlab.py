import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, gitlab
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://gitlab.com/example/tools/sample"
FIXTURE = Path(__file__).parent / "fixtures" / "gitlab.json"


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
    assert source == "gitlab"
    return note, render_blocks(note.blocks), http.calls


@pytest.mark.parametrize(("url", "path"), [
    (URL, "example%2Ftools%2Fsample"), (URL + "/", "example%2Ftools%2Fsample"),
    (URL + ".git", "example%2Ftools%2Fsample"),
    (URL + "?ref_type=heads", "example%2Ftools%2Fsample"),
    ("https://gitlab.com/example/issues", "example%2Fissues"),
])
def test_project(tmp_path, url, path):
    note, body, calls = run(tmp_path, FIXTURE.read_text(), url)
    assert calls == [(f"https://gitlab.com/api/v4/projects/{path}", None)]
    assert note.title == "example/tools/sample"
    assert body == r"Sample \*project\* description"
    assert note.metadata == {"stars": 42, "topics": ["tools", "cli"]}
    assert note.warnings == []


def test_project_without_description(tmp_path):
    data = json.loads(FIXTURE.read_text()) | {"description": None}
    assert run(tmp_path, json.dumps(data))[1] == "No description."


@pytest.mark.parametrize("url", [
    "https://gitlab.com/", "https://gitlab.com/example", "https://gitlab.com/explore/projects",
    URL + "/-/issues/1", URL + "/-/blob/main/README.md", URL + "/issues/1",
    "https://gitlab.example.org/example/sample",
])
def test_other_pages_do_not_match(url):
    assert not gitlab.matches({"kind": "url", "url": url})
    assert not gitlab.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize(("result", "warning"), [
    (OSError("offline"), "fetch failed: network error"),
    ("not json", "parse failed: invalid project metadata"),
    ("[]", "parse failed: invalid project metadata"),
    ('{"message": "404 Project Not Found"}', "parse failed: invalid project metadata"),
    ('{"path_with_namespace": "a/b", "description": 1}', "parse failed: invalid project metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body, _ = run(tmp_path, result)
    assert (note.title, body) == (fallback_title(URL), f"[Open project](<{URL}>)")
    assert note.warnings == [warning]


@pytest.mark.parametrize(("changes", "expected"), [
    ({"star_count": 12, "topics": ["python", "packaging"]},
     {"stars": 12, "topics": ["python", "packaging"]}),
    ({"star_count": 0, "topics": []}, {"stars": 0}),
    ({"star_count": "many", "topics": None}, {}),
    ({"star_count": True, "topics": "python"}, {}),
    ({"topics": ["python", 1, None]}, {"topics": ["python"]}),
    ({}, {}),
])
def test_metadata(tmp_path, changes, expected):
    data = {"path_with_namespace": "a/b", "description": "Text"} | changes
    note, body, _ = run(tmp_path, json.dumps(data))
    assert note.metadata == expected
    assert (body, note.warnings) == ("Text", [])
