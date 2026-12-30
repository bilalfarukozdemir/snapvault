import pytest
import requests

from snapvault.extractors import extract, github_blob
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

URL = "https://github.com/example/sample/blob/main/README.md"
RAW = "https://raw.githubusercontent.com/example/sample/main/README.md"
TEXT = "# Sample\n\nHello *world*.\n"


class Response:
    def __init__(self, text, content_type=None):
        self.text = text
        self.headers = {"Content-Type": content_type} if content_type else {}

    def raise_for_status(self):
        pass


class HTTP:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs.get("text_only")))
        if isinstance(self.result, Exception):
            raise self.result
        return Response(self.result) if isinstance(self.result, str) else self.result


def http_error(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(response=response)


def run(tmp_path, result, url=URL, expected_raw=RAW):
    http = HTTP(result)
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, http))
    assert source == "github_blob"
    assert http.calls == [(expected_raw, None)]
    return note, render_blocks(note.blocks)


@pytest.mark.parametrize("url", [
    URL, URL + "?plain=1", URL + "#L1-L3", "https://www.github.com/example/sample/blob/main/README.md",
])
def test_blob_file_is_one_code_block(tmp_path, url):
    note, body = run(tmp_path, TEXT, url)
    assert note.title == "README.md"
    assert note.metadata == {}
    assert note.warnings == []
    assert body == "```\n# Sample\n\nHello *world*.\n```"


def test_nested_path_keeps_full_path_as_title(tmp_path):
    url = "https://github.com/example/sample/blob/main/docs/guide.md"
    raw = "https://raw.githubusercontent.com/example/sample/main/docs/guide.md"
    note, body = run(tmp_path, "Guide\n", url, raw)
    assert note.title == "docs/guide.md"
    assert body == "```\nGuide\n```"


def test_spaces_and_bom_are_handled(tmp_path):
    url = "https://github.com/example/sample/blob/main/my%20file.txt"
    raw = "https://raw.githubusercontent.com/example/sample/main/my%20file.txt"
    note, body = run(tmp_path, "\ufeffhello\r\n", url, raw)
    assert note.title == "my file.txt"
    assert body == "```\nhello\n```"


def test_binary_content_type_is_refused(tmp_path):
    result = Response(TEXT, "application/pdf")
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open file on GitHub](<{URL}>)"
    assert note.warnings == ["fetch failed: unsupported content type"]


def test_nul_bytes_are_treated_as_binary(tmp_path):
    note, body = run(tmp_path, "ELF\x00binary")
    assert note.title == fallback_title(URL)
    assert body == f"[Open file on GitHub](<{URL}>)"
    assert note.warnings == ["parse failed: binary file"]


@pytest.mark.parametrize("result,warning", [
    (http_error(404), "fetch failed: HTTP 404"),
    (http_error(403), "fetch failed: HTTP 403"),
    (OSError("offline"), "fetch failed: network error"),
])
def test_failed_fetch_keeps_link_and_warns(tmp_path, result, warning):
    note, body = run(tmp_path, result)
    assert note.title == fallback_title(URL)
    assert body == f"[Open file on GitHub](<{URL}>)"
    assert note.warnings == [warning]


@pytest.mark.parametrize("path", [
    "/example/sample", "/example/sample/tree/main/docs", "/example/sample/blob/main",
    "/example/sample/blob//README.md", "/example/../blob/main/README.md",
    "/orgs/example/blob/main/README.md", "/example/sample/raw/main/README.md",
])
def test_other_pages_do_not_match(path):
    assert not github_blob.matches({"kind": "url", "url": "https://github.com" + path})
    assert not github_blob.matches(
        {"kind": "url", "url": "https://example.org/example/sample/blob/main/README.md"})
    assert not github_blob.matches({"kind": "text", "text": URL})
