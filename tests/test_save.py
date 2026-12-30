import json
import sys
from datetime import UTC, datetime

import pytest
import yaml

from snapvault import __main__ as cli
from snapvault.models import Context
from snapvault.save import make_note, save, write_new

NOW = datetime(2026, 12, 27, 9, 30, tzinfo=UTC)
PAGE = """<html><head><title>Café İstanbul</title></head><body><article>
<h1>Café İstanbul</h1><p>Hello <b>world</b> \u2615 and more text.</p></article></body></html>"""


class Response:
    text = PAGE

    def raise_for_status(self):
        pass


class HTTP:
    def get(self, url, **kwargs):
        return Response()


class Offline:
    def get(self, url, **kwargs):
        raise OSError("secret detail")


URL = "https://example.com/a"


def test_saves_a_note_with_readable_frontmatter(tmp_path, capsys):
    assert save(URL, tmp_path, now=NOW, http=HTTP()) == 0
    path = tmp_path / "2026-12-27-cafe-istanbul.md"
    captured = capsys.readouterr()
    assert captured.out == f"{path}\n" and captured.err == ""
    assert [item.name for item in tmp_path.iterdir()] == [path.name]
    content = path.read_text(encoding="utf-8")
    fields = yaml.safe_load(content.split("---\n")[1])
    assert fields["title"] == "Café İstanbul" and fields["url"] == URL
    assert fields["created_at"] == "2026-12-27T09:30:00Z"
    assert fields["source_type"] == "article"
    assert "**world** \u2615" in content


def test_never_overwrites_an_existing_note(tmp_path):
    first = write_new(tmp_path, "note", "one")
    second = write_new(tmp_path, "note", "two")
    assert (first.name, second.name) == ("note.md", "note-2.md")
    assert (first.read_text(), second.read_text()) == ("one", "two")


def test_failed_write_leaves_no_partial_file(tmp_path):
    with pytest.raises(UnicodeEncodeError):
        write_new(tmp_path, "note", "bad \ud800")
    assert list(tmp_path.iterdir()) == []


def test_print_writes_no_file(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert save(URL, to_stdout=True, now=NOW, http=HTTP()) == 0
    out = capsys.readouterr().out
    assert out.startswith("---\n") and out.endswith("\n") and "# Café İstanbul" in out
    assert list(tmp_path.iterdir()) == []


def test_failed_fetch_keeps_the_link_and_warns(tmp_path, capsys):
    assert save(URL, tmp_path, now=NOW, http=Offline()) == 0
    captured = capsys.readouterr()
    assert captured.err == "Warning: fetch failed: network error\n"
    assert URL in next(tmp_path.iterdir()).read_text(encoding="utf-8")


def test_scheme_may_be_uppercase():
    _, markdown, _ = make_note("HTTPS://example.com/a", NOW, HTTP())
    assert f"url: {URL}\n" in markdown


def test_title_without_ascii_letters_still_gets_a_name():
    class Japanese(HTTP):
        def get(self, url, **kwargs):
            response = Response()
            response.text = "<head><title>日本語</title></head><article><p>本文</p></article>"
            return response

    stem, _, _ = make_note(URL, NOW, Japanese())
    assert len(stem) == len("2026-12-27-") + 8


@pytest.mark.parametrize("args", [
    (URL, "--to", "notes"),
    ("save", URL, "--to", "notes"),
])
def test_command_accepts_a_bare_link(monkeypatch, args):
    calls = []
    monkeypatch.setattr(cli, "save", lambda url, to, out, title=None, readme=False: calls.append((url, str(to), out)) or 0)
    monkeypatch.setattr(sys, "argv", ["snapvault", *args])
    assert cli.main() == 0
    assert calls == [(URL, "notes", False)]


@pytest.mark.parametrize("args,message", [
    (("save", "ftp://example.com"), "Expected an http:// or https:// link"),
    ((URL, "--to", "missing-folder"), "Folder does not exist: missing-folder"),
])
def test_errors_are_one_line_on_stderr(tmp_path, monkeypatch, capsys, args, message):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["snapvault", *args])
    assert cli.main() == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == f"Could not save the link: {message}\n"


def test_several_links_are_saved_and_a_bad_one_does_not_stop_the_others(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("snapvault.save.Context", lambda folder, http: Context(folder, HTTP()))
    arguments = ["snapvault", URL, "ftp://example.com", URL + "b", "--to", str(tmp_path)]
    monkeypatch.setattr(sys, "argv", arguments)
    assert cli.main() == 1
    captured = capsys.readouterr()
    paths = captured.out.splitlines()
    assert len(paths) == 2 and sorted(paths) == sorted(map(str, tmp_path.iterdir()))
    assert captured.err == (
        "Could not save ftp://example.com: Expected an http:// or https:// link\n")

    monkeypatch.setattr(sys, "argv", ["snapvault", "save", URL, URL + "b", "--print"])
    assert cli.main() == 0
    assert capsys.readouterr().out.count("---\ntitle: Café İstanbul\n") == 2


def test_title_option_replaces_the_page_title_and_file_name(tmp_path, capsys):
    assert save(URL, tmp_path, now=NOW, http=HTTP(), title="  My   own title ") == 0
    path = tmp_path / "2026-12-27-my-own-title.md"
    assert capsys.readouterr().out == f"{path}\n"
    content = path.read_text(encoding="utf-8")
    fields = yaml.safe_load(content.split("---\n")[1])
    assert fields["title"] == "My own title"
    assert "# My own title" in content


def test_title_with_several_links_is_an_error_before_any_fetch(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(cli, "save", lambda *args, **kwargs: calls.append(args) or 0)
    monkeypatch.setattr(sys, "argv", ["snapvault", URL, URL + "b", "--title", "Mine"])
    assert cli.main() == 1
    assert calls == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Could not save: --title can only be used with one link\n"


def test_empty_title_is_refused():
    with pytest.raises(ValueError, match="--title must not be empty"):
        make_note(URL, NOW, HTTP(), title="   ")


def test_json_prints_one_object_per_link_without_writing(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("snapvault.save.Context", lambda folder, http: Context(folder, HTTP()))
    monkeypatch.setattr(sys, "argv", ["snapvault", URL, URL + "b", "--json"])
    assert cli.main() == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    records = [json.loads(line) for line in lines]
    assert [record["url"] for record in records] == [URL, URL + "b"]
    assert all(list(record) == ["url", "title", "source_type", "metadata", "warnings",
                                "markdown"] for record in records)
    assert records[0]["title"] == "Café İstanbul"
    assert records[0]["source_type"] == "article"
    assert records[0]["metadata"] == {} and records[0]["warnings"] == []
    assert records[0]["markdown"].startswith("---\ntitle: Café İstanbul\n")
    assert list(tmp_path.iterdir()) == []


def test_json_reports_a_bad_link_and_continues(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("snapvault.save.Context", lambda folder, http: Context(folder, HTTP()))
    monkeypatch.setattr(sys, "argv", ["snapvault", URL, "ftp://example.com", URL + "b", "--json"])
    assert cli.main() == 1
    captured = capsys.readouterr()
    assert len(captured.out.splitlines()) == 2
    assert captured.err == (
        "Could not save ftp://example.com: Expected an http:// or https:// link\n")


@pytest.mark.parametrize("extra", [("--print",), ("--to", "notes")])
def test_json_cannot_be_combined_with_print_or_to(tmp_path, monkeypatch, capsys, extra):
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(cli, "save_json", lambda *args, **kwargs: calls.append(args) or 0)
    monkeypatch.setattr(sys, "argv", ["snapvault", URL, "--json", *extra])
    assert cli.main() == 1
    assert calls == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Could not save: --json cannot be used with --to or --print\n"
    assert list(tmp_path.iterdir()) == []


def test_json_uses_the_given_title(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("snapvault.save.Context", lambda folder, http: Context(folder, HTTP()))
    monkeypatch.setattr(sys, "argv", ["snapvault", URL, "--json", "--title", "  My  title "])
    assert cli.main() == 0
    record = json.loads(capsys.readouterr().out)
    assert record["title"] == "My title" and "# My title" in record["markdown"]
