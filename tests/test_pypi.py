import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, pypi
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://pypi.org/project/sample-package/"
FIXTURE = Path(__file__).parent / "fixtures" / "pypi.json"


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
        self.calls.append(url)
        if isinstance(self.result, Exception):
            raise self.result
        return Response(self.result)


def run(tmp_path, result, url=URL):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "pypi"
    assert http.calls == ["https://pypi.org/pypi/sample-package/json"]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, URL.rstrip("/"), URL + "1.0.0/", URL + "#history",
    "https://www.pypi.org/project/sample-package/",
])
def test_package(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "sample-package"
    assert body == (
        "A \\*sample\\* package.\n\nLatest version: 2.1.0 \\| License: MIT\n\n"
        f"[Home page](<https://example.org/>)\n\n[View on PyPI](<{url}>)"
    )
    assert note.metadata == {"package": "sample-package", "version": "2.1.0", "license": "MIT"}
    assert note.warnings == []


@pytest.mark.parametrize("changes", [
    {"summary": None, "license_expression": None, "project_urls": None},
    {"summary": "", "license_expression": "", "license": "Full text\nof a license",
     "project_urls": {"Homepage": "javascript:alert(1)"}},
])
def test_missing_details_are_left_out(tmp_path, changes):
    info = json.loads(FIXTURE.read_text())["info"] | changes
    note, body = run(tmp_path, json.dumps({"info": info}))
    assert body == f"Latest version: 2.1.0\n\n[View on PyPI](<{URL}>)"
    assert note.metadata == {"package": "sample-package", "version": "2.1.0"}


@pytest.mark.parametrize("url", [
    "https://pypi.org/", "https://pypi.org/project/", "https://pypi.org/user/sample/",
    "https://pypi.org/project/a/1.0/extra", "https://example.org/project/sample-package/",
])
def test_other_pages_do_not_match(url):
    assert not pypi.matches({"kind": "url", "url": url})
    assert not pypi.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize(("result", "warning"), [
    (OSError("offline"), "fetch failed: network error"),
    ("not json", "parse failed: invalid package metadata"),
    ("[]", "parse failed: invalid package metadata"),
    ('{"info": null}', "parse failed: invalid package metadata"),
    ('{"info": {"name": "a", "version": 1}}', "parse failed: invalid package metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert (note.title, body) == (fallback_title(URL), f"[Open package](<{URL}>)")
    assert note.warnings == [warning]
