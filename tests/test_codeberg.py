import json
from pathlib import Path

import pytest

from snapvault.extractors import codeberg, extract
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://codeberg.org/example/tools"
FIXTURE = Path(__file__).parent / "fixtures" / "codeberg.json"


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


def run(tmp_path, result, url=URL):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "codeberg"
    return note, render_blocks(note.blocks), http.calls


@pytest.mark.parametrize(
    "url,path",
    [
        (URL, "example/tools"),
        (URL + "/", "example/tools"),
        (URL + ".git", "example/tools"),
        (URL + "?tab=readme", "example/tools"),
        ("https://www.codeberg.org/example/tools", "example/tools"),
    ],
)
def test_repository(tmp_path, url, path):
    note, body, calls = run(tmp_path, FIXTURE.read_text(), url)
    assert calls == [(f"https://codeberg.org/api/v1/repos/{path}", None)]
    assert note.title == "example/tools"
    assert body == r"Sample \*repository\* description"
    assert note.warnings == []


def test_repository_without_description(tmp_path):
    data = json.loads(FIXTURE.read_text()) | {"description": None}
    assert run(tmp_path, json.dumps(data))[1] == "No description."


@pytest.mark.parametrize(
    "url",
    [
        "https://codeberg.org/",
        "https://codeberg.org/example",
        "https://codeberg.org/explore/repos",
        "https://codeberg.org/user/login",
        "https://codeberg.org/example/tools/issues",
        "https://codeberg.org/example/tools/src/branch/main",
        "https://codeberg.org/example/tools/pulls",
        "https://codeberg.org/api/v1/repos/example/tools",
        "https://codeberg.example.org/example/tools",
    ],
)
def test_other_pages_do_not_match(url):
    assert not codeberg.matches({"kind": "url", "url": url})
    assert not codeberg.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize(
    "result,warning",
    [
        (OSError("offline"), "fetch failed: network error"),
        ("not json", "parse failed: invalid repository metadata"),
        ("[]", "parse failed: invalid repository metadata"),
        ('{"message": "Repository not found"}', "parse failed: invalid repository metadata"),
        (
            '{"full_name": "example/tools", "description": 1}',
            "parse failed: invalid repository metadata",
        ),
        ('{"full_name": " ", "description": "x"}', "parse failed: invalid repository metadata"),
    ],
)
def test_fallback(tmp_path, result, warning):
    note, body, _ = run(tmp_path, result)
    assert (note.title, body) == (fallback_title(URL), f"[Open repository](<{URL}>)")
    assert note.warnings == [warning]
