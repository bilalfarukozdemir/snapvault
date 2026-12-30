import json
from pathlib import Path

import pytest

from snapvault.extractors import dockerhub, extract
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://hub.docker.com/_/postgres"
FIXTURE = Path(__file__).parent / "fixtures" / "dockerhub.json"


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


def run(tmp_path, result, url=URL, api="https://hub.docker.com/v2/repositories/library/postgres/"):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "dockerhub"
    assert http.calls == [api]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url,api", [
    (URL, "https://hub.docker.com/v2/repositories/library/postgres/"),
    (URL + "/", "https://hub.docker.com/v2/repositories/library/postgres/"),
    ("https://www.hub.docker.com/_/postgres", "https://hub.docker.com/v2/repositories/library/postgres/"),
    (
        "https://hub.docker.com/r/bitnami/wordpress",
        "https://hub.docker.com/v2/repositories/bitnami/wordpress/",
    ),
    (
        "https://hub.docker.com/r/bitnami/wordpress/",
        "https://hub.docker.com/v2/repositories/bitnami/wordpress/",
    ),
])
def test_image(tmp_path, url, api):
    note, body = run(tmp_path, FIXTURE.read_text(), url, api)
    assert note.title == "postgres"
    repo = "bitnami/wordpress" if "/r/" in url else "library/postgres"
    assert note.metadata == {"repository": repo, "stars": 13000}
    assert "The PostgreSQL object-relational database system" in body
    assert "Stars: 13000" in body
    assert f"[Open on Docker Hub](<{url}>)" in body
    assert note.warnings == []


def test_custom_repository_uses_its_owner(tmp_path):
    payload = json.loads(FIXTURE.read_text()) | {"name": "wordpress", "star_count": 42}
    note, body = run(
        tmp_path, json.dumps(payload), "https://hub.docker.com/r/bitnami/wordpress",
        "https://hub.docker.com/v2/repositories/bitnami/wordpress/",
    )
    assert note.title == "wordpress"
    assert note.metadata == {"repository": "bitnami/wordpress", "stars": 42}
    assert "Stars: 42" in body


def test_empty_description_is_left_out(tmp_path):
    payload = json.loads(FIXTURE.read_text()) | {"description": ""}
    _, body = run(tmp_path, json.dumps(payload))
    assert body == f"Stars: 13000\n\n[Open on Docker Hub](<{URL}>)"


@pytest.mark.parametrize("url", [
    "https://hub.docker.com/",
    "https://hub.docker.com/_/postgres/tags",
    "https://hub.docker.com/r/bitnami/wordpress/tags",
    "https://hub.docker.com/u/bitnami",
    "https://hub.docker.com/search?q=postgres",
    "https://example.org/_/postgres",
    "https://hub.docker.com:1234/_/postgres",
    "https://user@hub.docker.com/_/postgres",
    "ftp://hub.docker.com/_/postgres",
])
def test_other_pages_do_not_match(url):
    assert not dockerhub.matches({"kind": "url", "url": url})
    assert not dockerhub.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("key,value", [
    ("name", ""),
    ("name", 42),
    ("description", ["text"]),
    ("star_count", "13000"),
    ("star_count", -1),
    ("star_count", True),
])
def test_invalid_metadata_falls_back(tmp_path, key, value):
    payload = json.loads(FIXTURE.read_text())
    payload[key] = value
    note, body = run(tmp_path, json.dumps(payload))
    assert note.title == fallback_title(URL)
    assert body == f"[Open on Docker Hub](<{URL}>)"
    assert note.warnings == ["parse failed: invalid image metadata"]


@pytest.mark.parametrize("result,warning", [
    (OSError("offline"), "fetch failed: network error"),
    ("not json", "parse failed: invalid image metadata"),
    ("[]", "parse failed: invalid image metadata"),
    ("{}", "parse failed: invalid image metadata"),
    ('{"name": "postgres", "star_count": 1}', "parse failed: invalid image metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open on Docker Hub](<{URL}>)"
    assert note.warnings == [warning]
