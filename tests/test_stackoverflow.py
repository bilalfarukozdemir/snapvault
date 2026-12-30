import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, stackoverflow
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://stackoverflow.com/questions/123/sample-question"
FIXTURE = Path(__file__).parent / "fixtures" / "stackoverflow.json"
ANSWER_FIXTURE = Path(__file__).parent / "fixtures" / "stackoverflow_answer.json"
ANSWER_URL = "https://api.stackexchange.com/2.3/answers/456"
ANSWER_CALL = (ANSWER_URL, {"site": "stackoverflow", "filter": "withbody"})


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


def run(tmp_path, result, url=URL, site="stackoverflow", question=123):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "stackoverflow"
    assert http.calls == [(f"https://api.stackexchange.com/2.3/questions/{question}",
                           {"site": site, "filter": "withbody"})]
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
    "https://pt.stackoverflow.com/questions/123/a", "https://stackexchange.com/questions/123/a",
    "https://superuser.com/questions/tagged/python", "https://superuser.com.evil.org/questions/123/a",
    "https://notstackexchange.com/questions/123/a",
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


class AnswerHTTP(HTTP):
    """Fake client: serves the question, and an accepted answer or an error."""

    def __init__(self, question, answer):
        super().__init__(question)
        self.answer = answer

    def get(self, url, **kwargs):
        if url != ANSWER_URL:
            return super().get(url, **kwargs)
        self.calls.append((url, kwargs.get("params")))
        if isinstance(self.answer, Exception):
            raise self.answer
        return Response(self.answer)


def run_answer(tmp_path, question, answer, url=URL):
    http = AnswerHTTP(question, answer)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "stackoverflow"
    return note, render_blocks(note.blocks), http.calls


def test_accepted_answer(tmp_path):
    question = json.loads(FIXTURE.read_text())
    question["items"][0]["accepted_answer_id"] = 456
    note, body, calls = run_answer(tmp_path, json.dumps(question), ANSWER_FIXTURE.read_text())
    assert calls == [
        ("https://api.stackexchange.com/2.3/questions/123",
         {"site": "stackoverflow", "filter": "withbody"}),
        ANSWER_CALL,
    ]
    assert note.title == 'Why is "a < b" false?'
    assert note.metadata == {"tags": ["python", "c++"]}
    assert note.warnings == []
    assert body == (
        "Some *sample* text:\n\n```\na < b\n```\n\nTags: python, c++\n\n"
        "## [Accepted answer](<https://stackoverflow.com/a/456>)\n\n"
        "Use `a < b` like this:\n\n```\nif (a < b) {}\n```"
    )


@pytest.mark.parametrize("url, site_name, host", [
    ("https://superuser.com/questions/123/a", "superuser", "superuser.com"),
    ("https://askubuntu.com/questions/123/a", "askubuntu", "askubuntu.com"),
    ("https://tex.stackexchange.com/questions/123/a", "tex", "tex.stackexchange.com"),
])
def test_accepted_answer_uses_question_site(tmp_path, url, site_name, host):
    question = json.loads(FIXTURE.read_text())
    question["items"][0]["accepted_answer_id"] = 456
    _, body, calls = run_answer(tmp_path, json.dumps(question), ANSWER_FIXTURE.read_text(), url)
    assert calls == [
        ("https://api.stackexchange.com/2.3/questions/123",
         {"site": site_name, "filter": "withbody"}),
        (ANSWER_URL, {"site": site_name, "filter": "withbody"}),
    ]
    assert body == (
        "Some *sample* text:\n\n```\na < b\n```\n\nTags: python, c++\n\n"
        f"## [Accepted answer](<https://{host}/a/456>)\n\n"
        "Use `a < b` like this:\n\n```\nif (a < b) {}\n```"
    )


@pytest.mark.parametrize("answer_id", [None, "456", True, 0, -1, 456.0, [456]])
def test_no_valid_accepted_answer_id(tmp_path, answer_id):
    data = json.loads(FIXTURE.read_text())
    data["items"][0]["accepted_answer_id"] = answer_id
    http = AnswerHTTP(json.dumps(data), ANSWER_FIXTURE.read_text())
    note, source = extract({"kind": "url", "url": URL}, Context(tmp_path, http))
    assert source == "stackoverflow"
    assert http.calls == [
        ("https://api.stackexchange.com/2.3/questions/123",
         {"site": "stackoverflow", "filter": "withbody"}),
    ]
    assert render_blocks(note.blocks) == "Some *sample* text:\n\n```\na < b\n```\n\nTags: python, c++"


@pytest.mark.parametrize("answer", [
    OSError("offline"),
    "not json",
    '{"items": []}',
    '{"items": [{"body": null}]}',
    '{"items": [{"body": 42}]}',
    '{"message": "throttled"}',
])
def test_accepted_answer_failure_keeps_question(tmp_path, answer):
    question = json.loads(FIXTURE.read_text())
    question["items"][0]["accepted_answer_id"] = 456
    note, body, calls = run_answer(tmp_path, json.dumps(question), answer)
    assert calls == [
        ("https://api.stackexchange.com/2.3/questions/123",
         {"site": "stackoverflow", "filter": "withbody"}),
        ANSWER_CALL,
    ]
    assert note.title == 'Why is "a < b" false?'
    assert body == "Some *sample* text:\n\n```\na < b\n```\n\nTags: python, c++"
    assert note.warnings == []
