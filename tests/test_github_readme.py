import json
import sys

from snapvault import __main__ as cli
from snapvault.extractors import extract
from snapvault.models import Context
from snapvault.render import render_blocks
from snapvault.save import make_note

URL = "https://github.com/example/sample"
README_URL = "https://api.github.com/repos/example/sample/readme"
REPO = {"full_name": "example/sample", "description": "Sample repo", "default_branch": "main"}
README = (
    '<h1>Sample</h1><a id="sample" class="anchor" href="#sample" aria-hidden="true"><svg></svg></a>'
    '<p>See <a href="docs/guide.md">the guide</a> and <a href="https://example.org">site</a>.</p>'
    '<h2 id="install">Install</h2><ul><li><code>pip install sample</code></li></ul>'
)


class Response:
    def __init__(self, text):
        self.text = text
        self.content_type = "text/html"

    def raise_for_status(self):
        pass


class HTTP:
    def __init__(self, readme=README, repo=None):
        self.readme = readme
        self.repo = REPO if repo is None else repo
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs.get("headers", {}).get("Accept")))
        if url == README_URL:
            if isinstance(self.readme, Exception):
                raise self.readme
            return Response(self.readme)
        return Response(json.dumps(self.repo))


def run(tmp_path, http, readme=True):
    return extract({"kind": "url", "url": URL}, Context(tmp_path, http, readme=readme))


def test_readme_is_off_by_default_and_makes_no_second_request(tmp_path):
    http = HTTP()
    note, source = run(tmp_path, http, readme=False)
    assert source == "github"
    assert http.calls == [("https://api.github.com/repos/example/sample", None)]
    assert render_blocks(note.blocks) == "Sample repo"
    assert note.warnings == []


def test_readme_follows_description_under_heading_with_github_links(tmp_path):
    http = HTTP()
    note, _ = run(tmp_path, http)
    assert http.calls == [
        ("https://api.github.com/repos/example/sample", None),
        (README_URL, "application/vnd.github.html"),
    ]
    body = render_blocks(note.blocks)
    assert body == (
        "Sample repo\n\n## README\n\n# Sample\n\n"
        "See [the guide](<https://github.com/example/sample/blob/main/docs/guide.md>) "
        "and [site](<https://example.org>).\n\n"
        "## Install\n\n- `pip install sample`"
    )
    assert note.metadata == {}
    assert note.warnings == []


def test_anchor_next_to_heading_is_not_a_link(tmp_path):
    readme = '<h2>Install<a href="#install" aria-hidden="true"><svg></svg></a></h2><p>Text.</p>'
    note, _ = run(tmp_path, HTTP(readme=readme))
    assert "[#" not in render_blocks(note.blocks)


def test_long_readme_stops_at_a_block_and_links_to_repository(tmp_path):
    paragraphs = "".join(f"<p>Paragraph {index} {'word ' * 40}.</p>" for index in range(80))
    note, _ = run(tmp_path, HTTP(readme=paragraphs))
    body = render_blocks(note.blocks)
    assert "Paragraph 0 " in body
    assert "Paragraph 79 " not in body
    assert ("The README is longer than this note shows. "
            "[Read the full README on GitHub](<https://github.com/example/sample>)") in body
    kept = body.count("Paragraph ")
    assert kept < 80
    assert f"Paragraph {kept - 1} " in body
    assert f"Paragraph {kept} " not in body


def test_readme_fetch_failure_keeps_repository_note_with_warning(tmp_path):
    import requests

    response = requests.Response()
    response.status_code = 404
    note, _ = run(tmp_path, HTTP(readme=requests.HTTPError(response=response)))
    assert render_blocks(note.blocks) == "Sample repo"
    assert note.warnings == ["fetch failed: HTTP 404"]

    note, _ = run(tmp_path, HTTP(readme=OSError("offline")))
    assert render_blocks(note.blocks) == "Sample repo"
    assert note.warnings == ["fetch failed: network error"]


def test_empty_readme_html_warns_and_adds_nothing(tmp_path):
    note, _ = run(tmp_path, HTTP(readme="   "))
    assert render_blocks(note.blocks) == "Sample repo"
    assert note.warnings == ["parse failed: no readme content"]


def test_missing_default_branch_still_links_relative_files(tmp_path):
    note, _ = run(tmp_path, HTTP(repo={"full_name": "example/sample", "description": "Sample"}))
    body = render_blocks(note.blocks)
    assert "[the guide](<https://github.com/example/sample/blob/HEAD/docs/guide.md>)" in body


def test_make_note_passes_readme_flag(tmp_path):
    http = HTTP()
    _, markdown, warnings = make_note(URL, http=http, readme=True)
    assert http.calls[-1] == (README_URL, "application/vnd.github.html")
    assert "## README" in markdown and "pip install sample" in markdown
    assert warnings == []


def test_cli_readme_flag_reaches_save(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(cli, "save", lambda url, to, out, title=None, readme=False:
                        calls.append((url, title, readme)) or 0)
    monkeypatch.setattr(sys, "argv", ["snapvault", URL, "--readme"])
    assert cli.main() == 0
    assert calls == [(URL, None, True)]
    assert capsys.readouterr().out == ""
