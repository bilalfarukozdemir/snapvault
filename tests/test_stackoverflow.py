import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, stackoverflow
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://stackoverflow.com/questions/123/sample-question"
FIXTURE = Path(__file__).parent / "fixtures" / "stackoverflow.json"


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
    assert source == "stackoverflow"
    assert http.calls == [("https://api.stackexchange.com/2.3/questions/123",
                           {"site": "stackoverflow", "filter": "withbody"})]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, "https://stackoverflow.com/questions/123", "https://stackoverflow.com/questions/123/",
    "https://www.stackoverflow.com/questions/123/sample-question/456?r=1#456",
])
def test_question(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == 'Why is "a < b" false?'
    assert body == "Some *sample* text:\n\n```\na < b\n```\n\nTags: python, c++"
    assert note.metadata == {"tags": ["python", "c++"]}
    assert note.warnings == []


def test_question_without_tags(tmp_path):
    data = json.loads(FIXTURE.read_text())
    data["items"][0] |= {"body": "<p>Text</p>", "tags": None}
    note, body = run(tmp_path, json.dumps(data))
    assert (body, note.metadata) == ("Text", {})


@pytest.mark.parametrize("url", [
    "https://stackoverflow.com/", "https://stackoverflow.com/questions",
    "https://stackoverflow.com/questions/tagged/python", "https://stackoverflow.com/users/123/a",
    "https://superuser.com/questions/123/a", "https://pt.stackoverflow.com/questions/123/a",
])
def test_other_pages_do_not_match(url):
    assert not stackoverflow.matches({"kind": "url", "url": url})
    assert not stackoverflow.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize(("result", "warning"), [
    (OSError("offline"), "fetch failed: network error"),
    ("not json", "parse failed: invalid question metadata"),
    ('{"items": []}', "parse failed: invalid question metadata"),
    ('{"items": [{"title": "a"}]}', "parse failed: invalid question metadata"),
    ('{"items": [{"title": "a", "body": null}]}', "parse failed: invalid question metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert (note.title, body) == (fallback_title(URL), f"[Open question](<{URL}>)")
    assert note.warnings == [warning]
