"""Render typed content as CommonMark, with no raw Markdown escape hatch."""

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

BLOCK_LIMIT = 200_000
TOTAL_LIMIT = 2_000_000
OUTPUT_LIMIT = 4_000_000
MAX_LIST_NUMBER = 999_999_999
LANGUAGES = {
    "python", "js", "ts", "json", "yaml", "bash", "sh", "html", "css", "sql",
    "kotlin", "swift", "go", "rust", "java", "c", "cpp", "text", "toml", "tsx", "jsx",
    "diff", "dockerfile", "ini", "xml", "markdown", "php", "ruby", "csharp", "powershell",
    "lua", "r",
}
TRUNCATED = "\n\n(Content truncated.)"


@dataclass
class Text:
    text: str


@dataclass
class Link:
    text: str
    url: str


@dataclass
class Image:
    url: str
    alt: str


@dataclass
class Emphasis:
    inlines: list


@dataclass
class Strong:
    inlines: list


@dataclass
class Strikethrough:
    inlines: list


MARKERS = {Emphasis: "*", Strong: "**", Strikethrough: "~~"}


@dataclass
class Marked:
    """Rendered text that gets markers once its neighbours are known."""
    marker: str
    text: str
    starts_with_text: bool
    ends_with_text: bool


@dataclass
class Code:
    text: str


@dataclass
class Checkbox:
    checked: bool


@dataclass
class LineBreak:
    pass


@dataclass
class Paragraph:
    inlines: list


@dataclass
class Heading:
    level: int
    inlines: list


@dataclass
class ListBlock:
    items: list[list]
    ordered: bool = False
    start: int = 1


@dataclass
class Quote:
    blocks: list


@dataclass
class CodeBlock:
    text: str
    lang: str = ""


@dataclass
class Table:
    """Every cell is a list of inlines, and every row is as long as the header."""
    header: list[list]
    rows: list[list[list]]


def clean_text(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    return re.sub(r"[\x00-\x09\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", text)


def break_templates(text):
    return re.sub(r"(?<=<)(?=%)|(?<=%)(?=>)|(?<={)(?={)|(?<=})(?=})", "\u200d", text)


def escape_text(text):
    """Escape syntax while retaining ordinary prose punctuation."""
    lines = clean_text(text).split("\n")
    escaped = []
    for line in lines:
        if line.startswith("    "):
            line = line.lstrip()
        if len(lines) > 1:
            line = line.rstrip()
        line = line.replace("\\", "\\\\")
        line = line.replace("&", "&amp;")
        if "<" in line:
            line = line.replace(">", "&gt;")
        else:
            line = re.sub(r"^( {0,3})>", r"\1&gt;", line)
        line = line.replace("<", "&lt;")
        line = re.sub(r"([\[\]`$|])", r"\\\1", line)
        line = re.sub(r"(?<!\s)\*|\*(?!\s)", r"\\*", line)
        line = re.sub(r"(?<!\w)_(?=\S)|(?<=\S)_(?!\w)|_(?=_)", r"\\_", line)
        line = re.sub(r"%(?=%)|(?<=%)%|~(?=~)|(?<=~)~|=(?==)|(?<==)=", r"\\\g<0>", line)
        line = re.sub(r"(?<!\w)#(?=\w)|\^(?=[\w-]+\s*$)|!(?=\\\[)", r"\\\g<0>", line)
        line = re.sub(r"(?i)(javascript|data):", r"\1\\:", line)
        line = re.sub(r"(?<=\\\])([(:])", r"\\\1", line)
        line = re.sub(r"^( {0,3})(#(?=\s|$)|[+*-](?=\s|$)|-(?=-)|=(?=\s|$)|_(?=\s|$)"
                      r"|[0-9]{1,9}[.)](?=\s|$))",
                      lambda m: m[1] + m[2][:-1] + "\\" + m[2][-1], line)
        escaped.append(line)
    return break_templates("  \n".join(escaped))


def one_line(text):
    return escape_text(" ".join(clean_text(text[:BLOCK_LIMIT]).split()))


def safe_url(url):
    if not url or "\\" in url or re.search(r"[\u202a-\u202e\u2066-\u2069]", url):
        return None
    authority = re.match(r"https?://[^/?#]*", url, re.IGNORECASE)
    if authority and re.search(r"[\s\x00-\x1f\x7f]", authority[0]):
        return None
    # Encode before parsing so urlsplit cannot silently strip whitespace or controls.
    url = re.sub(r"[\s\x00-\x1f\x7f]", lambda m: quote(m[0], safe=""), url)
    try:
        parts = urlsplit(url)
        if parts.scheme in {"http", "https"}:
            if not parts.hostname or parts.username is not None or parts.password is not None:
                return None
            _ = parts.port
        elif parts.scheme != "mailto" or not parts.path or parts.netloc:
            return None
    except ValueError:
        return None
    url = re.sub(r"%(?![0-9a-fA-F]{2})", "%25", url)
    return quote(url, safe=":/?#@!'()*+,;=&%")


def backticks(code, minimum):
    """Return a delimiter longer than every run of backticks in code."""
    return "`" * max(minimum, max(map(len, re.findall("`+", code)), default=0) + 1)


def code_span(text):
    """Backslashes do not escape inside a code span, so only its delimiter can protect it."""
    code = break_templates(" ".join(clean_text(text).split()))
    if not code:
        return " " if text else ""
    delimiter = backticks(code, 1)
    padding = " " if code.startswith("`") or code.endswith("`") else ""
    span = delimiter + padding + code + padding + delimiter
    return " " * text[:1].isspace() + span + " " * text[-1:].isspace()


def is_punctuation(character):
    return unicodedata.category(character)[0] in "PS"


def escaped_characters(text):
    """Split escaped text into characters, with each escape sequence in one piece."""
    return re.findall(r"\\.|&(?:amp|lt|gt);|.", text, re.DOTALL)


def add_markers(parts):
    """Join rendered parts and put markers around the marked ones.

    CommonMark ignores a marker between a letter and punctuation, as in name*: type*. That
    punctuation goes outside the markers. Where it belongs to a link or code, the markers go.
    """
    result = []
    for index, part in enumerate(parts):
        if isinstance(part, str):
            result.append(part)
            continue
        marker, text = part.marker, part.text
        # Markers of the same kind that touch are read as one run.
        before = next(filter(None, (item.rstrip(marker[0]) for item in reversed(result))), "")[-1:]
        after = ""
        for position in range(index + 1, len(parts)):
            following = parts[position]
            after = following if isinstance(following, str) else following.text
            if not isinstance(following, str) and following.marker[0] == marker[0]:
                after = after.lstrip(marker[0])
            if after:
                break
        after = after[:1]
        first, last = text.lstrip(marker[0])[:1], text.rstrip(marker[0])[-1:]
        left = right = ""
        if before and not before.isspace() and not is_punctuation(before) and is_punctuation(first):
            if part.starts_with_text:
                left = escaped_characters(text)[0]
                text = text[len(left):]
                left += text[:len(text) - len(text.lstrip())]
                text = text.lstrip()
            else:
                marker = ""
        if text and after and not after.isspace() and not is_punctuation(after) and (
                is_punctuation(last)):
            if part.ends_with_text:
                right = escaped_characters(text)[-1]
                text = text[:len(text) - len(right)]
                right = text[len(text.rstrip()):] + right
                text = text.rstrip()
            else:
                marker = ""
        if "``" in (before + first, last + after):
            marker = part.marker  # Two touching code spans would read as one.
        result.append(left + (marker + text + marker if text else "") + right)
    return "".join(result)


def attachment_link(label, target, image=False):
    """Use a processor-generated, percent-encoded relative path."""
    return f"{'!' if image else ''}[{one_line(label)}](<{target}>)"


def joined_markup(nodes):
    """Join touching nodes of the same markup, because *a**b* is not read as two."""
    result = []
    for node in nodes:
        if type(node) in MARKERS:
            if result and type(result[-1]) is type(node):
                result[-1].inlines.extend(node.inlines)
            else:
                result.append(type(node)(list(node.inlines)))
        elif not isinstance(node, Text) or node.text:
            result.append(node)
    return result


class Renderer:
    def __init__(self, embed_remote_images=False, output_limit=OUTPUT_LIMIT):
        self.embed_remote_images = embed_remote_images
        self.output_limit = output_limit
        self.remaining = TOTAL_LIMIT
        self.truncated = False
        self.in_table = False

    def take(self, text):
        limit = min(self.remaining, BLOCK_LIMIT)
        if len(text) > limit:
            self.truncated = True
        encoded = text[:limit].encode("utf-8", errors="replace")
        if len(encoded) > limit:
            self.truncated = True
        result = encoded[:limit].decode("utf-8", errors="ignore")
        self.remaining -= min(len(encoded), limit)
        return result

    def code(self, text):
        """In a table, | ends the cell even inside a code span, unless it is escaped."""
        if not self.in_table:
            return code_span(text)
        if r"\|" in text:
            return escape_text(text)  # The two characters cannot be told from an escaped |.
        return code_span(text).replace("|", r"\|")

    def table_row(self, cells, depth):
        contents = []
        for cell in cells:
            available = self.remaining
            self.remaining = budget = min(available, BLOCK_LIMIT)
            # A row is one line, so line breaks become spaces.
            contents.append(" ".join(self.inlines(cell, depth).split()))
            self.remaining = max(0, available - (budget - self.remaining) - 1)
        return "| " + " | ".join(contents) + " |"

    def table(self, node, depth):
        self.in_table = True
        lines = [self.table_row(node.header, depth), "|" + " --- |" * len(node.header)]
        for row in node.rows:
            if self.remaining <= 0:
                self.truncated = True
                break
            lines.append(self.table_row(row, depth))
        self.in_table = False
        return "\n".join(lines)

    def inlines(self, nodes, depth):
        if depth > 32:
            self.truncated = True
            return ""
        parts = []
        pending = []
        code = []

        def emit(content):
            # Two touching code spans would read as one, so join code until other output follows.
            if content:
                if code:
                    parts.append(self.code("".join(code)))
                    code.clear()
                parts.append(content)

        def flush(before_link=False):
            if pending:
                text = escape_text("".join(pending))
                if before_link and text.endswith("!"):
                    text = text[:-1] + r"\!"
                emit(text)
                pending.clear()

        for node in joined_markup(nodes):
            if self.remaining <= 0:
                self.truncated = True
                break
            self.remaining -= 1
            if isinstance(node, Text):
                pending.append(self.take(node.text))
                continue
            flush(isinstance(node, (Link, Image)))
            if isinstance(node, Code):
                code.append(self.take(node.text))
            elif isinstance(node, (Link, Image)):
                raw = self.take(node.text if isinstance(node, Link) else node.alt)
                label = one_line(raw)
                url = self.take(node.url)
                destination = safe_url(url) if url == node.url else None
                if not destination and not label:
                    # Nothing to read or open, e.g. an inline data: image. Words stay apart.
                    emit(" " if isinstance(node, Link) and raw else "")
                    continue
                if isinstance(node, Image):
                    if not url.strip():
                        continue
                    if not self.embed_remote_images:
                        label = "Image: " + (label or one_line(url))
                    prefix = "!" if self.embed_remote_images else ""
                else:
                    label = label or one_line(url)
                    prefix = ""
                content = f"{prefix}[{label}](<{destination}>)" if destination else label
                emit(" " * raw[:1].isspace() + content + " " * raw[-1:].isspace())
            elif isinstance(node, Checkbox):
                emit("[x] " if node.checked else "[ ] ")
            elif isinstance(node, LineBreak):
                emit("  \n")
            elif isinstance(node, tuple(MARKERS)):
                marker = MARKERS[type(node)]
                inner = self.inlines(node.inlines, depth + 1)
                text = inner.strip()
                # CommonMark ignores markers next to whitespace, so keep it outside them.
                before, after = inner.split(text, 1) if text else (inner, "")
                emit(before)
                if text:
                    visible = [item for item in node.inlines
                               if not isinstance(item, Text) or item.text.strip()]
                    emit(Marked(marker, text, isinstance(visible[0], Text),
                                isinstance(visible[-1], Text)))
                emit(after)
            else:
                raise TypeError("Invalid inline content")
        flush()
        if code:
            parts.append(self.code("".join(code)))
        return add_markers(parts)

    def blocks(self, nodes, depth=0):
        if depth > 32:
            self.truncated = True
            return ""
        parts = []
        size = 0
        for node in nodes:
            if self.remaining <= 0:
                self.truncated = True
                break
            self.remaining -= 1
            if isinstance(node, (Paragraph, Heading)):
                available = self.remaining
                self.remaining = min(available, BLOCK_LIMIT)
                block_budget = self.remaining
                content = self.inlines(node.inlines, depth + 1).strip()
                self.remaining = available - (block_budget - self.remaining)
                if not content:
                    continue
                if isinstance(node, Heading):
                    content = "#" * min(6, max(1, node.level)) + " " + content.replace("\n", " ")
            elif isinstance(node, CodeBlock):
                code = break_templates(clean_text(self.take(node.text)))
                fence = backticks(code, 3)
                lang = self.take(node.lang)
                if lang not in LANGUAGES:
                    lang = ""
                content = f"{fence}{lang}\n{code}\n{fence}"
            elif isinstance(node, Quote):
                body = self.blocks(node.blocks, depth + 1)
                if not body:
                    continue
                content = "\n".join("> " + line for line in body.split("\n"))
            elif isinstance(node, ListBlock):
                items = []
                for item in node.items:
                    if self.remaining <= 0:
                        self.truncated = True
                        break
                    self.remaining -= 1
                    body = self.blocks(item, depth + 1)
                    if item and not body:
                        continue  # Its content was dropped. An item that was empty stays.
                    number = min(node.start + len(items), MAX_LIST_NUMBER)
                    marker = f"{number}. " if node.ordered else "- "
                    items.append(marker + body.replace("\n", "\n" + " " * len(marker)))
                if not items:
                    continue
                content = "\n".join(items)
            elif isinstance(node, Table):
                content = self.table(node, depth + 1)
            else:
                raise TypeError("Invalid block content")
            size += len(content.encode("utf-8")) + 2
            if size > self.output_limit - len(TRUNCATED):
                self.truncated = True
                break
            parts.append(content)
        return "\n\n".join(parts)


def render_blocks(blocks, embed_remote_images=False, output_limit=OUTPUT_LIMIT):
    renderer = Renderer(embed_remote_images, output_limit)
    result = renderer.blocks(blocks)
    return result + (TRUNCATED if renderer.truncated else "")
