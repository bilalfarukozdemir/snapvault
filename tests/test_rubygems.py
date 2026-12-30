import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, rubygems
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://rubygems.org/gems/rails"
FIXTURE = Path(__file__).parent / "fixtures" / "rubygems.json"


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
    assert source == "rubygems"
    assert http.calls == ["https://rubygems.org/api/v1/gems/rails.json"]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, URL + "/", "https://www.rubygems.org/gems/rails?tab=x",
])
def test_gem(tmp_path, url):
    note, body = run(tmp_path, FIXTURE.read_text(), url)
    assert note.title == "rails"
    assert note.metadata == {"package": "rails", "version": "8.1.4.1", "license": "MIT"}
    assert body == (
        "Ruby on Rails is a full-stack web framework optimized for programmer happiness and "
        "sustainable productivity. It encourages beautiful code by favoring convention over "
        "configuration.\n\n"
        "Latest version: 8.1.4.1 \\| License: MIT\n\n"
        "[Home page](<https://rubyonrails.org>)\n\n"
        f"[View on RubyGems](<{url}>)"
    )
    assert note.warnings == []


def test_missing_optional_fields(tmp_path):
    payload = json.loads(FIXTURE.read_text()) | {"homepage_uri": None, "licenses": [], "info": ""}
    _, body = run(tmp_path, json.dumps(payload))
    assert body == f"Latest version: 8.1.4.1\n\n[View on RubyGems](<{URL}>)"


def test_summary_used_when_info_missing(tmp_path):
    payload = json.loads(FIXTURE.read_text()) | {"info": None, "summary": "Web framework"}
    note, body = run(tmp_path, json.dumps(payload))
    assert body.startswith("Web framework\n\n")
    assert note.metadata["package"] == "rails"


def test_long_info_is_kept(tmp_path):
    text = "A" * 250
    payload = json.loads(FIXTURE.read_text()) | {"info": text}
    note, body = run(tmp_path, json.dumps(payload))
    assert body.startswith(text + "\n\n")
    assert note.metadata["version"] == "8.1.4.1"


def test_multiline_info_is_kept(tmp_path):
    payload = json.loads(FIXTURE.read_text()) | {"info": "First line.\n\nSecond line."}
    _, body = run(tmp_path, json.dumps(payload))
    assert body.startswith("First line. Second line.\n\n")


def test_multiple_licenses(tmp_path):
    payload = json.loads(FIXTURE.read_text()) | {"licenses": ["MIT", "Ruby"]}
    _, body = run(tmp_path, json.dumps(payload))
    assert "Latest version: 8.1.4.1 \\| License: MIT, Ruby" in body


@pytest.mark.parametrize("url", [
    "https://rubygems.org/",
    "https://rubygems.org/gems",
    "https://rubygems.org/gems/rails/voyager",
    "https://rubygems.org/search?query=rails",
    "https://rubygems.org/profiles/someone",
    "https://example.org/gems/rails",
    "https://rubygems.org:1234/gems/rails",
    "https://user@rubygems.org/gems/rails",
    "ftp://rubygems.org/gems/rails",
])
def test_other_pages_do_not_match(url):
    assert not rubygems.matches({"kind": "url", "url": url})
    assert not rubygems.matches({"kind": "text", "text": URL})


@pytest.mark.parametrize("result,warning", [
    (OSError("offline"), "fetch failed: network error"),
    ("not json", "parse failed: invalid gem metadata"),
    ("[]", "parse failed: invalid gem metadata"),
    ("{}", "parse failed: invalid gem metadata"),
    ('{"name": "rails"}', "parse failed: invalid gem metadata"),
    ('{"name": "rails", "version": 8}', "parse failed: invalid gem metadata"),
    ('{"name": "", "version": "8.0.2"}', "parse failed: invalid gem metadata"),
    ("This rubygem could not be found.", "parse failed: invalid gem metadata"),
])
def test_fallback(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open on RubyGems](<{URL}>)"
    assert note.warnings == [warning]
