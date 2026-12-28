import json
from pathlib import Path

import pytest

from snapvault.extractors import crates, extract
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://crates.io/crates/sample-crate"
FIXTURE = Path(__file__).parent / "fixtures" / "crates.json"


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
    assert source == "crates"
    assert http.calls == ["https://crates.io/api/v1/crates/sample-crate"]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [URL, URL + "/", URL + "/1.0.0", URL + "?tab=x"])
def test_crate(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "sample-crate"
    assert body == (
        "A \\*sample\\* crate.\n\nLatest version: 1.4.0\n\n"
        f"[Repository](<https://example.org/source>)\n\n[View on crates.io](<{url}>)"
    )
    assert note.metadata == {"package": "sample-crate", "version": "1.4.0"}
    assert note.warnings == []


def test_missing_details_are_left_out(tmp_path):
    crate = json.loads(FIXTURE.read_text())["crate"] | {
        "description": None, "repository": None, "max_stable_version": None}
    _, body = run(tmp_path, json.dumps({"crate": crate}))
    assert body == f"Latest version: 2.0.0-beta.1\n\n[View on crates.io](<{URL}>)"


@pytest.mark.parametrize("url", [
    "https://crates.io/", "https://crates.io/crates", "https://crates.io/categories/science",
    URL + "/1.0.0/dependencies", "https://example.org/crates/sample-crate",
])
def test_other_pages_do_not_match(url):
    assert not crates.matches({"kind": "url", "url": url})
    assert not crates.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize(("result", "warning"), [
    (OSError("offline"), "fetch failed: network error"),
    ("not json", "parse failed: invalid crate metadata"),
    ("[]", "parse failed: invalid crate metadata"),
    ('{"crate": null}', "parse failed: invalid crate metadata"),
    ('{"crate": {"name": "a", "max_version": 1}}', "parse failed: invalid crate metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert (note.title, body) == (fallback_title(URL), f"[Open crate](<{URL}>)")
    assert note.warnings == [warning]
