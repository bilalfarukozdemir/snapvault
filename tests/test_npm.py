from pathlib import Path

from snapvault.extractors import extract, npm
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks


class Response:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class HTTP:
    def __init__(self, text=None):
        self.text = text
        self.requested_urls = []

    def get(self, url, **kwargs):
        self.requested_urls.append(url)
        if self.text is None:
            raise OSError("offline")
        return Response(self.text)


def test_npm_extractor_and_scoped_package(tmp_path):
    url = "https://www.npmjs.com/package/@types/node"
    capture = {"kind": "url", "url": url}
    fixture = Path(__file__).parent / "fixtures" / "npm.json"
    http = HTTP(fixture.read_text())

    assert npm.matches(capture)
    assert npm.matches({"kind": "url", "url": "https://npmjs.com/package/react"})
    assert not npm.matches({"kind": "text", "text": "hello"})
    assert not npm.matches({"kind": "url", "url": "https://www.npmjs.com/settings"})

    note, source = extract(capture, Context(tmp_path, http))
    assert source == "npm"
    assert http.requested_urls == ["https://registry.npmjs.org/%40types%2Fnode/latest"]
    assert note.title == "@types/node"
    rendered = render_blocks(note.blocks)
    assert "TypeScript definitions for Node.js." in rendered
    assert "22.10.0" in rendered
    assert "MIT" in rendered

    for response in (None, '{"name": 42, "version": "1.0.0"}'):
        fallback = npm.extract(capture, Context(tmp_path, HTTP(response)))
        assert fallback.title == fallback_title(url)
        assert url in render_blocks(fallback.blocks)
        assert fallback.warnings


def test_npm_extractor_encoded_scoped_names_and_version_links(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "npm.json"
    payload = fixture.read_text()

    for url, expected_api in [
        (
            "https://www.npmjs.com/package/%40types/node",
            "https://registry.npmjs.org/%40types%2Fnode/latest",
        ),
        (
            "https://www.npmjs.com/package/@babel%2Fcore",
            "https://registry.npmjs.org/%40babel%2Fcore/latest",
        ),
        (
            "https://www.npmjs.com/package/react/v/17.0.2",
            "https://registry.npmjs.org/react/latest",
        ),
    ]:
        capture = {"kind": "url", "url": url}
        http = HTTP(payload)
        assert npm.matches(capture)
        note, source = extract(capture, Context(tmp_path, http))
        assert source == "npm"
        assert http.requested_urls == [expected_api]
        assert note.title == "@types/node"
        assert "22.10.0" in render_blocks(note.blocks)
