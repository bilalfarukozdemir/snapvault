from pathlib import Path

import pytest

from snapvault.render import (
    Code,
    CodeBlock,
    Emphasis,
    Heading,
    Image,
    LineBreak,
    Link,
    ListBlock,
    Paragraph,
    Quote,
    Strong,
    Table,
    Text,
    render_blocks,
)


@pytest.mark.parametrize("source", [
    "`x\n- [a](javascript:alert(1))\n`",
    "`\n# x\n<img src=x onerror=alert(1)>\n`",
    "> [x]: javascript:alert(1)\n\n[tick][x]",
    "- [x]: javascript:alert(1)\n\n[tick][x]",
    "    <img src=x onerror=alert(1)>",
    "1. heading\n===\n---\n+ item",
])
def test_plain_text_cannot_create_markdown_blocks_or_links(source):
    result = render_blocks([Paragraph([Text(source)])])
    assert "<" not in result
    assert "](" not in result
    assert "javascript:" not in result
    assert not any(line.startswith(("    ", "#", ">", "-", "+", "1.", "="))
                   for line in result.splitlines())


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "data:text/html,x", "java\tscript:x", "https://",
    "https://user:pass@example.org", "https://example.org\\@evil.org",
])
def test_invalid_link_becomes_text(url):
    assert render_blocks([Paragraph([Link("click", url)])]) == "click"


def test_structured_golden():
    result = render_blocks([
        Heading(2, [Text("Title")]),
        Paragraph([Link("a [link]", "https://example.org/?a=1&b=2")]),
        ListBlock([[Paragraph([Text("item")])], [Paragraph([Text("second")])]]),
        Quote([Paragraph([Text("quote")])]),
        CodeBlock("if x < y:\n    print(````)", "python"),
    ])
    assert result == (Path(__file__).parent / "fixtures/render-structured.md").read_text().rstrip("\n")


@pytest.mark.parametrize(("start", "first", "second"), [
    (9, 9, 10),
    (999_999_999, 999_999_999, 999_999_999),
])
def test_ordered_list_markers_stay_valid(start, first, second):
    items = [[Paragraph([Text("first")])], [Paragraph([Text("second")])]]
    result = render_blocks([ListBlock(items, ordered=True, start=start)])
    assert result == f"{first}. first\n{second}. second"


def test_literal_golden():
    result = render_blocks([Paragraph([Text("`x\n- [a](javascript:alert(1))\n`")]),
                            Paragraph([Text("Hello, it's e.g. (fine) - ok.")])])
    assert result == (Path(__file__).parent / "fixtures/render-literal.md").read_text().rstrip("\n")


def test_size_limit_keeps_fence_closed():
    result = render_blocks([CodeBlock("x" * 300_000)])
    assert result.endswith("```\n\n(Content truncated.)")
    assert len(result) < 201_000


def test_total_budget_stops_at_safe_boundary():
    blocks = [CodeBlock("x" * 199_999) for _ in range(12)]
    result = render_blocks(blocks)
    assert result.endswith("```\n\n(Content truncated.)")
    assert result.count("```") == 20
    assert len(result) < 2_001_000


def test_valid_links_and_invalid_links_have_expected_count():
    result = render_blocks([Paragraph([
        Link("web", "https://example.org/path"),
        Text(" and "),
        Link("email", "mailto:person@example.org"),
        Text(" and "),
        Link("unsafe", "javascript:x"),
    ])])
    assert result.count("](<") == 2
    assert "javascript:" not in result
    assert "unsafe" in result


@pytest.mark.parametrize("marker", [
    "1. item", "1) item", "- item", "+ item", "* item", "> [!note]", "# heading",
    "===", "---", "_ _ _", "| table", "    indent", "[[wiki]]", "![[embed]]",
    "%% comment %%", "==highlight==", "#tag", "$math$", "^id", "~~strike~~",
    "**strong**", "__strong__", "<html>", "&lt;", "\\escape",
])
def test_literal_markdown_triggers(marker):
    output = render_blocks([Paragraph([Text(marker)])])
    assert output != marker
    assert not output.startswith("    ")


def test_adjacent_literal_fragments_are_escaped_together():
    assert render_blocks([Paragraph([Text("%"), Text("%"), Text(" hidden")])]) == r"\%\% hidden"
    assert render_blocks([Paragraph([Text("Hello "), Strong([Text("w")]), Text(" it's")])]) == (
        "Hello **w** it's"
    )


def test_remote_image_policy_and_empty_link_labels():
    image = Image("https://example.org/pixel", "picture")
    blocks = [Paragraph([image, Image("", "missing")])]
    assert render_blocks(blocks) == "[Image: picture](<https://example.org/pixel>)"
    assert render_blocks(blocks, embed_remote_images=True) == "![picture](<https://example.org/pixel>)"
    assert render_blocks([Paragraph([Link("", image.url)])]) == (
        "[https://example.org/pixel](<https://example.org/pixel>)"
    )


@pytest.mark.parametrize("lang", ["templater", "dataviewjs", "PYTHON", "python extra", ""])
def test_code_block_templates_and_control_characters(lang):
    output = render_blocks([CodeBlock("<% x %> {{ y }}\x00\x1b\u202e\u2066", lang)])
    assert output == "```\n<\u200d% x %\u200d> {\u200d{ y }\u200d}\n```"
    assert render_blocks([Paragraph([Text("a\x00\x1b\u202ab\u2069")])]) == "ab"


@pytest.mark.parametrize("wrapper,marker", [(Emphasis, "*"), (Strong, "**")])
def test_emphasis_line_break_boundaries(wrapper, marker):
    assert render_blocks([Paragraph([wrapper([LineBreak(), Text("b"), LineBreak()])])]) == (
        marker + "b" + marker
    )


@pytest.mark.parametrize("url", ["data:image/png;base64," + "A" * 5000, "javascript:void(0)"])
def test_unlinkable_url_is_not_printed_as_text(url):
    blocks = [Paragraph([Text("before "), Image(url, ""), Link("", url), Text("after")])]
    assert render_blocks(blocks) == "before after"
    assert render_blocks([Paragraph([Image(url, "Chart"), Text(" "), Link("Menu", url)])]) == (
        "Image: Chart Menu"
    )


def test_dropped_link_keeps_the_space_between_words():
    blocks = [Paragraph([Text("foo"), Link(" ", "javascript:x"), Text("bar")])]
    assert render_blocks(blocks) == "foo bar"


def test_paragraph_left_without_content_leaves_no_blank_lines():
    image = Image("data:image/png;base64,AA", "")
    blocks = [Paragraph([Text("a")]), Paragraph([image]), Paragraph([Text("b")])]
    assert render_blocks(blocks) == "a\n\nb"


def test_url_escape_percent_and_extension_delimiters():
    url = "https://example.org/a%20b%xy[]$?a=1&b=2"
    assert render_blocks([Paragraph([Link("click", url)])]) == (
        "[click](<https://example.org/a%20b%25xy%5B%5D%24?a=1&b=2>)"
    )


def test_search_url_preserves_query_parameters():
    url = "https://www.google.com/search?tbm=nws&q=x"
    assert render_blocks([Paragraph([Link("Search", url)])]) == f"[Search](<{url}>)"


def test_url_encodes_angle_brackets_whitespace_and_controls():
    url = "https://example.org/<a b>\x00\n?q=%2f&x=%"
    assert render_blocks([Paragraph([Link("click", url)])]) == (
        "[click](<https://example.org/%3Ca%20b%3E%00%0A?q=%2f&x=%25>)"
    )


@pytest.mark.parametrize("nodes,expected", [
    ([Strong([Text("Note: ")]), Text("read this")], "**Note:** read this"),
    ([Text("a"), Emphasis([Text(" b ")]), Text("c")], "a *b* c"),
    ([Text("a"), Strong([Text(" ")]), Text("b")], "a b"),
    ([Strong([Text("Note:"), LineBreak()]), Text("next")], "**Note:**  \nnext"),
    ([Text("see"), Link(" this page ", "https://example.org/"), Text("now")],
     "see [this page](<https://example.org/>) now"),
    ([Strong([Text("whole paragraph ")])], "**whole paragraph**"),
])
def test_whitespace_moves_outside_inline_markup(nodes, expected):
    assert render_blocks([Paragraph(nodes)]) == expected


@pytest.mark.parametrize("nodes,expected", [
    ([Text("cli"), Emphasis([Text(": Group")])], "cli: *Group*"),
    ([Text("a"), Strong([Text("(b)")]), Text("c")], "a(**b**)c"),
    ([Strong([Text("Note:")]), Text("text")], "**Note**:text"),
    ([Text("a"), Emphasis([Text("*b")])], r"a\**b*"),
    ([Text("a"), Emphasis([Text(":")]), Text("b")], "a:b"),
    ([Text("a"), Strong([Code("x")]), Text("b")], "a`x`b"),
    ([Text("a "), Strong([Code("x")]), Text(", b")], "a **`x`**, b"),
    ([Code("x"), Emphasis([Code("y")]), Text("b")], "`x`*`y`*b"),
    ([Text("a"), Emphasis([Link("b", "https://example.org/")])], "a[b](<https://example.org/>)"),
    ([Emphasis([Text("a")]), Emphasis([Text("b")])], "*ab*"),
    ([Emphasis([Text("a")]), Strong([Text("b")])], "*a***b**"),
    ([Strong([Text("cli"), Emphasis([Text(": Group")])])], "**cli: *Group***"),
])
def test_punctuation_that_would_disable_markup(nodes, expected):
    assert render_blocks([Paragraph(nodes)]) == expected


@pytest.mark.parametrize("nodes,expected", [
    ([Text("Run "), Code("pip install a_b*"), Text(" first.")], "Run `pip install a_b*` first."),
    ([Code("a`b")], "``a`b``"),
    ([Code("a``b`c")], "```a``b`c```"),
    ([Code("`x`")], "`` `x` ``"),
    ([Code("C:\\")], "`C:\\`"),
    ([Code("<b> & [x](y)")], "`<b> & [x](y)`"),
    ([Text("a"), Code(" b\n\n# c "), Text("d")], "a `b # c` d"),
    ([Text("a"), Code(" "), Text("b")], "a b"),
    ([Code("")], ""),
    ([Text("`"), Code("x"), Text("`")], r"\``x`\`"),
    ([Strong([Code("x")])], "**`x`**"),
    ([Code("x\x00\u202e")], "`x`"),
])
def test_code_span(nodes, expected):
    assert render_blocks([Paragraph(nodes)]) == expected


@pytest.mark.parametrize("dropped", [
    [], [Text("")], [Image("data:image/png;base64,AA", "")], [Emphasis([])],
])
def test_touching_code_spans_are_joined(dropped):
    assert render_blocks([Paragraph([Code("a"), *dropped, Code("b")])]) == "`ab`"


def test_code_span_templates_are_interrupted():
    output = render_blocks([Paragraph([Code("{{ x }} <% y %>"), Text(" "), Code("{"), Code("{")])])
    assert all(token not in output for token in ("{{", "}}", "<%", "%>"))


def test_truncated_code_span_stays_closed():
    output = render_blocks([Paragraph([Code("x" * 300_000)])])
    assert output.endswith("x`\n\n(Content truncated.)")


def test_expanded_output_limit():
    output = render_blocks([Paragraph([Text("&" * 190_000)]) for _ in range(12)])
    assert len(output.encode("utf-8")) <= 4_000_000
    assert output.endswith("(Content truncated.)")
    assert output.split("\n\n")[0].endswith("&amp;")


def test_template_runs_are_fully_interrupted():
    output = render_blocks([CodeBlock("{{{{{ }}}}} <%>")])
    assert all(token not in output for token in ("{{", "}}", "<%", "%>"))


def test_exclamation_and_hyphen_only_escape_when_needed():
    assert render_blocks([Paragraph([Text("Hello! - ok. 1.example")])]) == (
        "Hello! - ok. 1.example"
    )
    assert render_blocks([Paragraph([Text("!"), Link("click", "https://example.org")])]) == (
        r"\![click](<https://example.org>)"
    )


@pytest.mark.parametrize("lang", [
    "toml", "tsx", "jsx", "diff", "dockerfile", "ini", "xml", "markdown", "php", "ruby",
    "csharp", "powershell", "lua", "r",
])
def test_code_block_keeps_common_languages(lang):
    assert render_blocks([CodeBlock("x", lang)]) == f"```{lang}\nx\n```"


def test_items_and_quotes_left_empty_are_skipped():
    dropped = [Paragraph([Image("data:image/png;base64,AA", "")])]
    a, b = [Paragraph([Text("a")])], [Paragraph([Text("b")])]
    assert render_blocks([ListBlock([a, dropped, b])]) == "- a\n- b"
    assert render_blocks([ListBlock([a, dropped, b], ordered=True, start=3)]) == "3. a\n4. b"
    assert render_blocks([Quote(dropped), ListBlock([dropped]), *b]) == "b"


def test_table():
    table = Table([[Text("Name")], [Strong([Text("Age")])]], [
        [[Text("a|b")], [Text("1"), LineBreak(), Text("2")]],
        [[], [Link("x|y", "https://example.org/a|b")]],
    ])
    assert render_blocks([Paragraph([Text("Before")]), table]) == (
        "Before\n\n"
        "| Name | **Age** |\n"
        "| --- | --- |\n"
        r"| a\|b | 1 2 |" "\n"
        r"|  | [x\|y](<https://example.org/a%7Cb>) |"
    )


@pytest.mark.parametrize(("code", "expected"), [
    ("a | b", r"`a \| b`"),
    (r"a\|b", r"a\\\|b"),
])
def test_table_code_cannot_end_its_cell(code, expected):
    assert render_blocks([Table([[Code(code)]], [[[Text("x")]]])]) == f"| {expected} |\n| --- |\n| x |"
    assert render_blocks([Paragraph([Code(code)])]) == f"`{code}`"


def test_table_size_limits():
    header = [[Text("A")], [Text("B")]]
    long_cell = render_blocks([Table(header, [[[Text("x" * 200_001)], [Text("y")]]])])
    assert long_cell.endswith("x | y |\n\n(Content truncated.)")
    rows = [[[Text("x" * 100_000)], [Text("y")]]] * 30
    many_rows = render_blocks([Table(header, rows)])
    assert len(many_rows) < 2_100_000
    assert many_rows.endswith(" |\n\n(Content truncated.)")
    assert all(line.count("|") == 3 for line in many_rows.splitlines()[:-2])
