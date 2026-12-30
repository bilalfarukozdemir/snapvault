import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, packagist
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://packagist.org/packages/laravel/framework"
FIXTURE = Path(__file__).parent / "fixtures" / "packagist.json"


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


def run(tmp_path, result, url=URL):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "packagist"
    assert http.calls == ["https://repo.packagist.org/p2/laravel/framework.json"]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, URL + "/", "https://www.packagist.org/packages/laravel/framework/?utm=x",
])
def test_package(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "laravel/framework"
    assert note.metadata == {"package": "laravel/framework", "version": "v11.44.0", "license": "MIT"}
    assert body == (
        "The Laravel Framework.\n\n"
        "Latest version: v11.44.0 \\| License: MIT\n\n"
        "[Home page](<https://laravel.com>)\n\n"
        f"[View on Packagist](<{url}>)"
    )
    assert note.warnings == []


def test_multiple_licenses_and_missing_fields(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    latest = payload["packages"]["laravel/framework"][0]
    latest.update({"license": ["MIT", "Apache-2.0"], "homepage": "", "description": None})
    _, body = run(tmp_path, json.dumps(payload))
    assert body == (
        "Latest version: v11.44.0 \\| License: MIT, Apache-2.0\n\n"
        f"[View on Packagist](<{URL}>)"
    )


def test_first_version_is_the_latest(tmp_path):
    payload = json.loads(FIXTURE.read_text())
    payload["packages"]["laravel/framework"][0]["version"] = "v12.0.0"
    note, body = run(tmp_path, json.dumps(payload))
    assert note.metadata["version"] == "v12.0.0"
    assert "Latest version: v12.0.0" in body


@pytest.mark.parametrize("url", [
    "https://packagist.org/",
    "https://packagist.org/packages/laravel",
    "https://packagist.org/packages/laravel/framework/stats",
    "https://packagist.org/search/?q=laravel",
    "https://example.org/packages/laravel/framework",
    "https://packagist.org:1234/packages/laravel/framework",
    "https://user@packagist.org/packages/laravel/framework",
    "ftp://packagist.org/packages/laravel/framework",
])
def test_other_pages_do_not_match(url):
    assert not packagist.matches({"kind": "url", "url": url})
    assert not packagist.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("result,warning", [
    (OSError("offline"), "fetch failed: network error"),
    ("not json", "parse failed: invalid package metadata"),
    ("[]", "parse failed: invalid package metadata"),
    ("{}", "parse failed: invalid package metadata"),
    ('{"packages": {}}', "parse failed: invalid package metadata"),
    ('{"packages": {"laravel/framework": []}}', "parse failed: invalid package metadata"),
    ('{"packages": {"laravel/framework": [42]}}', "parse failed: invalid package metadata"),
    (
        '{"packages": {"laravel/framework": [{"name": "laravel/framework", "version": 11}]}}',
        "parse failed: invalid package metadata",
    ),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open on Packagist](<{URL}>)"
    assert note.warnings == [warning]
