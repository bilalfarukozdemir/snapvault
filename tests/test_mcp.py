import asyncio
import sys

import pytest

from snapvault import __main__ as cli

mcp = pytest.importorskip("mcp", reason="needs the mcp extra")

from snapvault import mcp_server

URL = "https://example.com/a"


class Response:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class HTTP:
    def __init__(self, body="Hello <b>world</b> and more text."):
        self.page = f"<html><body><article><h1>Café</h1><p>{body}</p></article></body></html>"

    def get(self, url, **kwargs):
        return Response(self.page)


class Offline:
    def get(self, url, **kwargs):
        raise OSError("secret detail")


def use(server, *calls):
    """Return the tools of the server and the (is_error, text) result of each call."""
    async def work():
        async with mcp.Client(server) as client:
            tools = (await client.list_tools()).tools
            results = [await client.call_tool(name, arguments) for name, arguments in calls]
            return tools, [(bool(result.is_error), result.content[0].text) for result in results]

    return asyncio.run(work())


def test_reads_a_link_without_writing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tools, [(error, text)] = use(mcp_server.create_server(http=HTTP()),
                                 ("read_link", {"url": URL}))
    assert [tool.name for tool in tools] == ["read_link"]
    assert tools[0].annotations.read_only_hint
    assert not error and text.startswith("---\n") and "**world**" in text
    assert list(tmp_path.iterdir()) == []


def test_saves_only_in_the_chosen_folder(tmp_path):
    server = mcp_server.create_server(tmp_path, HTTP())
    tools, results = use(server, ("save_link", {"url": URL, "title": "../../My title"}),
                         ("save_link", {"url": URL, "title": "../../My title"}))
    save = next(tool for tool in tools if tool.name == "save_link")
    assert set(save.input_schema["properties"]) == {"url", "title"}
    assert not save.annotations.read_only_hint
    names = sorted(path.name for path in tmp_path.iterdir())
    assert len(names) == 2 and all(name.endswith(".md") and "my-title" in name for name in names)
    assert all(not error and text.startswith(f"Saved: {tmp_path.resolve()}")
               for error, text in results)


def test_long_notes_come_in_parts(monkeypatch):
    monkeypatch.setattr(mcp_server, "PART_LENGTH", 300)
    server = mcp_server.create_server(http=HTTP("word " * 100 + "the end"))
    _, [first, second, outside, negative] = use(
        server, ("read_link", {"url": URL}), ("read_link", {"url": URL, "start": 300}),
        ("read_link", {"url": URL, "start": 9999}), ("read_link", {"url": URL, "start": -1}))
    assert "start=300 for more" in first[1] and "the end" not in first[1]
    assert not second[0] and second[1] != first[1]
    assert outside[0] and negative[0]


class Counting(HTTP):
    """Changes the page on every download."""

    def __init__(self):
        self.urls = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        super().__init__(f"version{len(self.urls)} " * 100)
        return super().get(url)


def test_later_parts_come_from_the_same_download(monkeypatch):
    monkeypatch.setattr(mcp_server, "PART_LENGTH", 300)
    http = Counting()
    _, results = use(mcp_server.create_server(http=http),
                     *(("read_link", {"url": URL, "start": start}) for start in (0, 300, 9999, 0, 300)))
    assert http.urls == [URL, URL]
    assert "version1 " in results[1][1] and "version2" not in results[1][1]
    assert results[2][0] and "start must be between" in results[2][1]
    assert "version2 " in results[4][1] and "version1 " not in results[4][1]


def test_remembers_only_the_last_notes(monkeypatch):
    monkeypatch.setattr(mcp_server, "PART_LENGTH", 300)
    http = Counting()
    urls = [f"{URL}{number}" for number in range(9)]
    use(mcp_server.create_server(http=http), *(("read_link", {"url": url}) for url in urls),
        ("read_link", {"url": urls[1], "start": 300}), ("read_link", {"url": urls[0], "start": 300}))
    assert http.urls == [*urls, urls[0]]


def test_problems_reach_the_agent_without_private_details(tmp_path):
    server = mcp_server.create_server(tmp_path, Offline())
    _, [invalid, read, saved] = use(server, ("read_link", {"url": "file:///etc/passwd"}),
                                    ("read_link", {"url": URL}), ("save_link", {"url": URL}))
    assert invalid[0] and "Expected an http:// or https:// link" in invalid[1]
    assert not read[0] and "fetch failed" in read[1]
    assert not saved[0] and "Warning: fetch failed" in saved[1]
    assert "secret detail" not in read[1] + saved[1]


def test_local_addresses_are_refused():
    _, [(_, text)] = use(mcp_server.create_server(),
                         ("read_link", {"url": "http://127.0.0.1:9/private"}))
    assert "fetch failed" in text


def test_command_reports_a_missing_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["snapvault", "mcp", "--to", str(tmp_path / "none")])
    assert cli.main() == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "Folder does not exist" in captured.err


def test_command_explains_the_missing_package(monkeypatch, capsys):
    monkeypatch.delitem(sys.modules, "snapvault.mcp_server")
    monkeypatch.setitem(sys.modules, "mcp.server", None)
    monkeypatch.setitem(sys.modules, "mcp", None)
    monkeypatch.setattr(sys, "argv", ["snapvault", "mcp"])
    assert cli.main() == 1
    assert "snapvault[mcp" in capsys.readouterr().err


def test_first_part_of_a_long_note_lists_headings_with_start_values(monkeypatch):
    markdown = ("---\ntitle: Long\n---\n\n# Intro\nIntro text.\n\n## First section\n"
                + "body " * 40 + "\n\n## Second section\nmore text at the end\n### Deep part\nend\n")
    monkeypatch.setattr(mcp_server, "PART_LENGTH", 120)
    monkeypatch.setattr(mcp_server, "fetch", lambda url, title=None, http=None, readme=False: ("stem", markdown, []))
    _, [(error, first)] = use(mcp_server.create_server(), ("read_link", {"url": URL}))
    assert not error
    assert first.rstrip().splitlines()[-1] == f"- start={markdown.index('### Deep part')}: Deep part"
    lines = [line for line in first.splitlines() if line.startswith("- start=")]
    assert len(lines) == 4
    for line in lines:
        start = int(line.split(":")[0].removeprefix("- start="))
        assert markdown[start:].startswith("#")


def test_short_note_does_not_list_headings(monkeypatch):
    markdown = "# Tiny\n\n## Part\nsmall note\n"
    monkeypatch.setattr(mcp_server, "fetch", lambda url, title=None, http=None, readme=False: ("stem", markdown, []))
    _, [(error, text)] = use(mcp_server.create_server(), ("read_link", {"url": URL}))
    assert not error and text == markdown and "Headings in this note" not in text


def test_headings_inside_code_blocks_are_not_listed(monkeypatch):
    markdown = ("---\ntitle: Code\n---\n# Top\n\n```\n# not a heading\n```\n\n"
                "````md\n```\n# still code\n```\n````\n\n## Real heading\n" + "text " * 60)
    monkeypatch.setattr(mcp_server, "PART_LENGTH", 100)
    monkeypatch.setattr(mcp_server, "fetch", lambda url, title=None, http=None, readme=False: ("stem", markdown, []))
    _, [(_, first)] = use(mcp_server.create_server(), ("read_link", {"url": URL}))
    listed = [line for line in first.splitlines() if line.startswith("- start=")]
    assert listed == ["- start=20: Top", f"- start={markdown.index('## Real heading')}: Real heading"]


def test_heading_list_is_capped_and_drops_the_deepest_levels_first(monkeypatch):
    lines = [f"# Title {number}\n" + "text\n" for number in range(5)]
    lines += [f"#### Deep {number}\n" + "text\n" for number in range(60)]
    markdown = "".join(lines)
    monkeypatch.setattr(mcp_server, "PART_LENGTH", 200)
    monkeypatch.setattr(mcp_server, "fetch", lambda url, title=None, http=None, readme=False: ("stem", markdown, []))
    _, [(_, first)] = use(mcp_server.create_server(), ("read_link", {"url": URL}))
    listed = [line for line in first.splitlines() if line.startswith("- start=")]
    assert len(listed) == mcp_server.HEADING_LIMIT
    titles = [line.split(": ", 1)[1] for line in listed]
    assert all(f"Title {number}" in titles for number in range(5))
    assert sum(title.startswith("Deep ") for title in titles) == 45
