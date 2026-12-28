"""Render typed content as CommonMark, with no raw Markdown escape hatch."""

import re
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


def attachment_link(label, target, image=False):
    """Use a processor-generated, percent-encoded relative path."""
    return f"{'!' if image else ''}[{one_line(label)}](<{target}>)"


class Renderer:
    def __init__(self, embed_remote_images=False, output_limit=OUTPUT_LIMIT):
        self.embed_remote_images = embed_remote_images
        self.output_limit = output_limit
        self.remaining = TOTAL_LIMIT
        self.truncated = False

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
                    parts.append(code_span("".join(code)))
                    code.clear()
                parts.append(content)

        def flush(before_link=False):
            if pending:
                text = escape_text("".join(pending))
                if before_link and text.endswith("!"):
                    text = text[:-1] + r"\!"
                emit(text)
                pending.clear()

        for node in nodes:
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
                emit(before + (marker + text + marker if text else "") + after)
            else:
                raise TypeError("Invalid inline content")
        flush()
        if code:
            parts.append(code_span("".join(code)))
        return "".join(parts)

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
