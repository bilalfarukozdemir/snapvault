import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, huggingface
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://huggingface.co/openai/whisper-large-v3"
FIXTURE = Path(__file__).parent / "fixtures" / "huggingface.json"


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


def run(tmp_path, result, url=URL, model="openai/whisper-large-v3"):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "huggingface"
    assert http.calls == [f"https://huggingface.co/api/models/{model}"]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, URL + "/", URL + "?tab=files", "https://huggingface.co/openai/whisper-large-v3#usage",
    "https://www.huggingface.co/openai/whisper-large-v3",
])
def test_model(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "openai/whisper-large-v3"
    assert note.metadata == {
        "model": "openai/whisper-large-v3",
        "task": "automatic-speech-recognition",
        "library": "transformers",
        "license": "mit",
    }
    assert body == (
        "Task: automatic-speech-recognition  \n"
        "Library: transformers  \n"
        "License: mit\n\n"
        f"[Open on Hugging Face](<{url}>)"
    )
    assert note.warnings == []


def test_optional_fields_can_be_missing(tmp_path):
    payload = json.loads(FIXTURE.read_text()) | {"pipeline_tag": None, "library_name": "", "tags": []}
    note, body = run(tmp_path, json.dumps(payload))
    assert note.metadata == {"model": "openai/whisper-large-v3"}
    assert body == f"[Open on Hugging Face](<{URL}>)"


def test_model_id_used_when_id_missing(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    del payload["id"]
    note, _ = run(tmp_path, json.dumps(payload))
    assert note.title == "openai/whisper-large-v3"


@pytest.mark.parametrize("url", [
    "https://huggingface.co/",
    "https://huggingface.co/models",
    "https://huggingface.co/datasets/openai/whisper-large-v3",
    "https://huggingface.co/spaces/openai/whisper-large-v3",
    "https://huggingface.co/docs/transformers/index",
    "https://huggingface.co/papers/2301.00001",
    "https://huggingface.co/openai/whisper-large-v3/tree/main",
    "https://huggingface.co/openai",
    "https://huggingface.co/openai/",
    "https://example.org/openai/whisper-large-v3",
    "https://huggingface.co:1234/openai/whisper-large-v3",
    "https://user@huggingface.co/openai/whisper-large-v3",
    "ftp://huggingface.co/openai/whisper-large-v3",
    "https://huggingface.co/-bad/model",
])
def test_other_pages_do_not_match(url):
    assert not huggingface.matches({"kind": "url", "url": url})
    assert not huggingface.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("key,value", [
    ("id", 42),
    ("pipeline_tag", []),
    ("library_name", {}),
    ("tags", "license:mit"),
])
def test_invalid_metadata_falls_back(tmp_path, key, value):
    payload = json.loads(FIXTURE.read_text())
    payload[key] = value
    note, body = run(tmp_path, json.dumps(payload))
    assert note.title == fallback_title(URL)
    assert body == f"[Open on Hugging Face](<{URL}>)"
    assert note.warnings == ["parse failed: invalid model metadata"]


@pytest.mark.parametrize("result,warning", [
    (OSError("offline"), "fetch failed: network error"),
    ("not json", "parse failed: invalid model metadata"),
    ("[]", "parse failed: invalid model metadata"),
    ("{}", "parse failed: invalid model metadata"),
    ('{"id": null, "modelId": null}', "parse failed: invalid model metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open on Hugging Face](<{URL}>)"
    assert note.warnings == [warning]
