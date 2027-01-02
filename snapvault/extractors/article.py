import re
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from html.parser import HTMLParser
from itertools import chain
from urllib.parse import urldefrag, urljoin

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import (
    Checkbox,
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
    Strikethrough,
    Strong,
    Table,
    Text,
    safe_url,
)

PRIORITY = 100
HIDDEN = {"script", "style", "nav", "footer", "header", "aside", "noscript", "head",
          "iframe", "object", "template", "form", "svg", "title"}
HEAD_CONTENT = {"base", "link", "meta", "title", "noscript", "noframes",
                "style", "script", "template", "html", "head"}
CONTROLS = {"select", "textarea", "datalist"}
NOISE = {"navbox", "infobox", "ambox", "metadata", "mw-editsection", "reflist",
         "hatnote", "noprint", "sidebar", "toc"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr"}
CONTAINERS = {
    "div", "section", "article", "main", "body", "html", "li", "table", "thead",
    "tbody", "tfoot", "tr", "td", "th", "figure", "figcaption", "details", "summary",
    "dl", "dt", "dd",
}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
TEX_ENCODINGS = {
    "application/x-tex", "text/x-tex", "application/x-latex", "text/x-latex",
    "text/latex", "tex", "latex",
}
TABLE_SECTIONS = {"thead", "tbody", "tfoot"}
TABLE_TAGS = TABLE_SECTIONS | {"table", "caption", "tr", "td", "th"}
BLOCK_TAGS = CONTAINERS | HEADINGS | {"p", "pre", "blockquote", "ul", "ol"}
PARAGRAPH_BOUNDARIES = CONTAINERS | HIDDEN | {"ul", "ol"}
LIST_BOUNDARIES = {"ul", "ol"} | HIDDEN
MAX_DEPTH = 32  # open elements kept in the tree
MAX_OVERFLOW = 256  # unclosed elements tracked beyond MAX_DEPTH before the page is rejected


@dataclass
class Element:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)
    is_control: bool = False

    @cached_property
    def noise(self):
        classes = (self.attrs.get("class") or "").lower().split()
        roles = (self.attrs.get("role") or "").lower().split()
        # Wikipedia marks footnote numbers this way. Sphinx puts the same class on every link.
        return bool((self.tag == "sup" and "reference" in classes) or
                    NOISE.intersection(classes) or
                    (NOISE | {"navigation", "note"}).intersection(roles))

    @cached_property
    def concealed(self):
        """Hidden by the page itself. Browsers can still find and open "until-found" content."""
        # Some pages hide <html> or <body> until a script runs. Scripts never run here.
        return self.tag not in {"html", "body"} and "hidden" in self.attrs and (
            (self.attrs["hidden"] or "").strip().lower() != "until-found")


def is_noise(node):
    return node.noise


def is_katex_html(node):
    classes = (node.attrs.get("class") or "").lower().split()
    return ("katex-html" in classes
            and (node.attrs.get("aria-hidden") or "").strip().lower() == "true")


def is_hidden(node):
    return (node.tag in HIDDEN | CONTROLS or node.is_control or is_noise(node)
            or node.concealed or is_katex_html(node))


class ArticleParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Element("root")
        self.stack = [self.root]
        self.title = None
        self.meta = {}
        self.main = None
        self.overflow = []
        self.overflow_counts = Counter()
        self.svg_depth = 0
        self.head_ended_early = False  # by content that does not belong in <head>

    def handle_starttag(self, tag, attrs):
        # The head end tag may be omitted, even when the body start tag is omitted too.
        if (not self.svg_depth and not self.overflow and self.stack[-1].tag == "head"
                and tag not in HEAD_CONTENT):
            self.stack.pop()
            self.head_ended_early = True
        if tag == "body":
            self.head_ended_early = False
        if tag == "svg":
            self.svg_depth += 1
        if self.svg_depth:
            return
        if tag == "meta":
            values = dict(attrs)
            name = (values.get("property") or values.get("name") or "").strip().lower()
            self.meta.setdefault(name, " ".join((values.get("content") or "").split()))
        # HTMLParser leaves optional paragraph and list-item end tags open.
        if tag in BLOCK_TAGS:
            for ancestor in reversed(self.overflow):
                if ancestor == "p":
                    self.handle_endtag("p")
                    break
                if ancestor in PARAGRAPH_BOUNDARIES:
                    break
            else:
                for parent in reversed(self.stack):
                    if parent.tag == "p":
                        self.handle_endtag("p")
                        break
                    if parent.tag in PARAGRAPH_BOUNDARIES:
                        break
        if tag == "li":
            for ancestor in chain(reversed(self.overflow), (node.tag for node in reversed(self.stack))):
                if ancestor in LIST_BOUNDARIES:
                    break
                if ancestor == "li":
                    self.handle_endtag("li")
                    break
        if self.overflow or len(self.stack) >= MAX_DEPTH:
            if tag not in VOID:
                # The scans above walk this list, so an unbounded list is quadratic.
                if len(self.overflow) >= MAX_OVERFLOW:
                    raise ValueError("HTML nesting is too deep")
                self.overflow.append(tag)
                self.overflow_counts[tag] += 1
            return
        ancestors = {parent.tag for parent in self.stack}
        # A button in a heading or <summary> is often the title of a section.
        is_control = tag == "button" and not ancestors & (HEADINGS | {"summary"})
        node = Element(tag, dict(attrs), is_control=is_control)
        self.stack[-1].children.append(node)
        # A stray <div> in the head ends it, but the title can still follow.
        in_head = "head" in ancestors or self.head_ended_early
        if tag == "title" and self.title is None and in_head and not (
            ancestors & (HIDDEN - {"head"})
        ) and not any(is_noise(parent) for parent in self.stack) and not is_noise(node):
            self.title = node
        if (tag in {"article", "main"} and self.main is None and not is_hidden(node)
                and not any(is_hidden(parent) for parent in self.stack)):
            self.main = node
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "head":
            self.head_ended_early = False
        if self.svg_depth:
            if tag == "svg":
                self.svg_depth -= 1
            return
        if tag in VOID:
            return
        if self.overflow_counts[tag]:
            while self.overflow:
                ancestor = self.overflow.pop()
                self.overflow_counts[ancestor] -= 1
                if ancestor == tag:
                    break
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                self.overflow.clear()
                self.overflow_counts.clear()
                del self.stack[index:]
                break

    def handle_data(self, data):
        if not self.overflow and not self.svg_depth:
            if self.stack[-1].tag == "head" and data.strip(" \t\r\n\f"):
                self.stack.pop()
                self.head_ended_early = True
            self.stack[-1].children.append(data)


def math_tex(node):
    """Return the TeX source from a <math> element's <annotation>, or None."""
    for child in node.children:
        if not isinstance(child, Element) or is_hidden(child):
            continue
        if child.tag == "annotation":
            encoding = (child.attrs.get("encoding") or "").strip().lower()
            if encoding in TEX_ENCODINGS:
                tex = " ".join(plain(child).split())
                if tex:
                    return tex
        elif child.tag != "math":
            tex = math_tex(child)
            if tex:
                return tex
    return None


def plain(node):
    if isinstance(node, str):
        return node
    if is_hidden(node):
        return ""
    if node.tag == "br":
        return "\n"
    if node.tag == "math":
        tex = math_tex(node)
        if tex is not None:
            return tex
    text = "".join(plain(child) for child in node.children)
    return f'"{text}"' if node.tag == "q" and text.strip() else text


def image_text(node):
    """Join the alt texts of the visible images inside node."""
    if isinstance(node, str) or is_hidden(node):
        return ""
    alt = (node.attrs.get("alt") or "") if node.tag == "img" else ""
    return " ".join(filter(None, [alt.strip(), *(image_text(child) for child in node.children)]))


def srcset_size(descriptors):
    """The number in "480w" or "2x". A size that makes no sense comes last."""
    for descriptor in descriptors.split():
        if descriptor[-1] in "wx" and re.fullmatch(r"\d+(?:\.\d+)?|\.\d+", descriptor[:-1]):
            return float(descriptor[:-1])
    return 0.0


def srcset_image(srcset, url):
    """The address of the largest usable image in srcset, or None."""
    found, largest = None, -1.0
    # A comma ends a candidate only after its address or its size: addresses may contain commas.
    # HTML separates them with ASCII whitespace only.
    for candidate in re.finditer(
            r"([^ \t\n\f\r,][^ \t\n\f\r]*(?<!,))(?:[ \t\n\f\r]+([^ \t\n\f\r,][^,]*))?", srcset or ""):
        size = srcset_size(candidate[2] or "1x")
        if size <= largest:
            continue
        try:
            address = urljoin(url, candidate[1])
        except ValueError:
            continue
        if safe_url(address):
            found, largest = address, size
    return found


def with_picture_source(picture, url):
    """The children of picture. Its image gets the first usable <source> if its own srcset has none."""
    source, children = None, list(picture.children)
    for index, child in enumerate(children):
        if isinstance(child, str):
            continue
        if child.tag == "source":
            source = source or srcset_image(child.attrs.get("srcset"), url)
        elif child.tag == "img":
            if source and not srcset_image(child.attrs.get("srcset"), url):
                children[index] = Element("img", {**child.attrs, "srcset": source})
            break  # A picture has one image. More would copy a long address many times.
    return children


def image_address(node, url):
    """The usable address of an image. Without one, the first that at least names something."""
    named = ""
    for name in ("src", "data-src"):  # Lazy-loaded images have a placeholder in src, or nothing.
        value = (node.attrs.get(name) or "").strip()
        try:
            address = urljoin(url, value) if value else ""
        except ValueError:
            continue  # A malformed address must not discard the rest of the article.
        if safe_url(address):
            return address
        named = named or address
    return srcset_image(node.attrs.get("srcset"), url) or named


class _MediaLink(Link):
    """A link produced by an audio, video or iframe element, not an ordinary anchor."""


def media_link(node, url):
    """Link the file without fetching it. A media element's src takes precedence."""
    src = (node.attrs.get("src") or "").strip()
    if not src:
        source = next((child for child in node.children
                       if isinstance(child, Element) and child.tag == "source"), None)
        if source is not None:
            src = (source.attrs.get("src") or "").strip()
    if not src:
        return None
    try:
        destination = urljoin(url, src)
    except ValueError:
        return None
    if destination.lower().startswith(("http://", "https://")) and safe_url(destination):
        return _MediaLink(node.tag.capitalize(), destination)
    return None


def split_linked_media(node, url):
    """Separate playable descendants from an anchor so Markdown links do not nest."""
    if isinstance(node, str) or is_hidden(node):
        return node, []
    if node.tag in {"audio", "video"}:
        link = media_link(node, url)
        if link:
            return None, [link]
    children, links = [], []
    for child in node.children:
        rest, media = split_linked_media(child, url)
        if rest is not None:
            children.append(rest)
        links.extend(media)
    if not links:
        return node, []
    return Element(node.tag, node.attrs, children, node.is_control), links


VIDEO_EMBEDS = (
    # "videoseries" (a playlist) and "live_stream" are as long as the id of a video.
    (re.compile(r"https?://(?:www\.)?(?:youtube|youtube-nocookie)\.com"
                r"/embed/(?!videoseries|live_stream)([A-Za-z0-9_-]{11})(?:[?#/].*)?"),
     "https://www.youtube.com/watch?v={}", "YouTube video"),
    (re.compile(r"https?://(?:www\.)?(?:youtube|youtube-nocookie)\.com"
                r"/embed/videoseries\?(?:.*&)?list=([A-Za-z0-9_-]+)(?:[&#].*)?"),
     "https://www.youtube.com/playlist?list={}", "YouTube playlist"),
    (re.compile(r"https?://player\.vimeo\.com/video/(\d+)(?:[?#/].*)?"),
     "https://vimeo.com/{}", "Vimeo video"),
)


def video_embed_link(node, url):
    """Link a YouTube or Vimeo iframe to its video page. Other iframes, such as ads, stay hidden."""
    for name in ("src", "data-src"):  # Lazy-loaded videos have a placeholder in src, or nothing.
        src = (node.attrs.get(name) or "").strip()
        try:
            destination = urljoin(url, src) if src else ""
        except ValueError:
            continue
        for pattern, page, label in VIDEO_EMBEDS:
            match = pattern.fullmatch(destination)
            if match:
                return _MediaLink(label, page.format(match[1]))
    return None


def inline(node, url):
    if isinstance(node, str):
        normalized = " ".join(node.split())
        if node[:1].isspace():
            normalized = " " + normalized
        if node[-1:].isspace() and node.strip():
            normalized += " "
        return [Text(normalized)]
    if node.tag == "iframe":
        link = video_embed_link(node, url)
        return [link] if link else []
    if is_hidden(node):
        return []
    if node.tag == "br":
        return [LineBreak()]
    if node.tag == "a":
        if not (node.attrs.get("href") or "").strip():
            # A named anchor such as <a id="notes"> is a position in the page, not a link.
            return [item for child in node.children for item in inline(child, url)]
        try:
            target = urljoin(url, node.attrs["href"])
        except ValueError:
            # A malformed address must not discard the rest of the article. Keep the text.
            return [item for child in node.children for item in inline(child, url)]
        rest, media = split_linked_media(node, url)
        text = plain(rest)
        label = text if text.strip() else image_text(rest) or text
        if not media:
            return [Link(label, target)]
        result = [Link(label.rstrip(), target)] if label.strip() else []
        for link in media:
            if result:
                result.append(Text(" "))
            result.append(link)
        return result
    if node.tag == "img":
        if "alt" in node.attrs and not (node.attrs["alt"] or "").strip():
            return []  # An empty alt attribute marks a decorative image.
        address = image_address(node, url)
        return [Image(address, node.attrs.get("alt") or "")] if address else []
    if node.tag in {"audio", "video"}:
        link = media_link(node, url)
        if link:
            return [link]
    if node.tag == "math":
        tex = math_tex(node)
        if tex is not None:
            return [Code(tex)]
    nodes = with_picture_source(node, url) if node.tag == "picture" else node.children
    children = [item for child in nodes for item in inline(child, url)]
    if node.tag == "sup" and children and all(
            isinstance(item, (Text, Emphasis, Strong)) for item in children):
        # A footnote marker is a link and stays one.
        text = " ".join(plain(node).split())
        if text:
            return [Text(f"^{text}" if text.isalnum() else f"^({text})")]
    if node.tag == "q" and any(not isinstance(item, Text) or item.text.strip() for item in children):
        return [Text('"'), *children, Text('"')]  # Browsers add these marks themselves.
    if node.tag in {"em", "i"}:
        return [Emphasis(children)]
    if node.tag in {"strong", "b"}:
        return [Strong(children)]
    if node.tag in {"del", "s", "strike"}:
        return [Strikethrough(children)]
    if node.tag == "code":
        return as_code(children)
    return children


def is_same_page_fragment(href, url):
    """Whether href points to a #fragment on the same page as url."""
    href = (href or "").strip()
    if not href:
        return False
    if href.startswith("#"):
        return True
    try:
        target, fragment = urldefrag(urljoin(url, href))
    except ValueError:
        return False
    page, _ = urldefrag(url)
    return bool(fragment) and target == page


def is_permalink(node, url):
    """The "link to this section" that documentation sites add to a heading."""
    if isinstance(node, str) or node.tag != "a":
        return False
    # Docusaurus puts a zero-width space in the link.
    text = plain(node).replace("\u200b", "").strip()
    if is_same_page_fragment(node.attrs.get("href"), url) and text in {"", "¶", "#", "§"}:
        # A media-only fragment anchor is content, not a decorative permalink.
        return not split_linked_media(node, url)[1]
    return False


def without_permalinks(node, url):
    if isinstance(node, str):
        return node
    return Element(node.tag, node.attrs, [
        without_permalinks(child, url) for child in node.children if not is_permalink(child, url)])


def unwrap_heading_self_link(node, url):
    """Unwrap a heading whose only content is a link to a #fragment on the same page."""
    visible = [
        child for child in node.children
        if (isinstance(child, str) and child.strip())
        or (isinstance(child, Element) and not is_hidden(child))
    ]
    if (
        len(visible) == 1
        and isinstance(visible[0], Element)
        and visible[0].tag == "a"
        and is_same_page_fragment(visible[0].attrs.get("href"), url)
    ):
        return Element(node.tag, node.attrs, visible[0].children)
    return node


def as_code(inlines):
    """A code span holds only text, so links and line breaks inside <code> stay outside it."""
    result = []
    for item in inlines:
        if isinstance(item, Text):
            result.append(Code(item.text))
        elif isinstance(item, (Emphasis, Strong, Strikethrough)):
            result.extend(as_code(item.inlines))
        else:
            result.append(item)
    return result


def _link_edge(item, reverse=False):
    """Return the link or image that the item starts or ends with, False for other content and
    None for empty content."""
    if isinstance(item, (Emphasis, Strong, Strikethrough)):
        children = reversed(item.inlines) if reverse else item.inlines
        for child in children:
            edge = _link_edge(child, reverse)
            if edge is not None:
                return edge
        return None
    if isinstance(item, Text) and not item.text:
        return None
    if isinstance(item, Link):
        # The renderer moves whitespace at the edge of a link's text outside it.
        return False if item.text[-1 if reverse else 0:][:1].isspace() else item
    return item if isinstance(item, Image) else False


def space_media_links(inlines):
    """Separate media links from the links and images they touch, retaining other content."""
    result = []
    previous = None
    for item in inlines:
        if isinstance(item, (Emphasis, Strong, Strikethrough)):
            item = type(item)(space_media_links(item.inlines))
        first = _link_edge(item)
        if previous and first and (
                isinstance(previous, _MediaLink) or isinstance(first, _MediaLink)):
            result.append(Text(" "))
        result.append(item)
        last = _link_edge(item, reverse=True)
        if last is not None:
            previous = last
    return result


def contains_blocks(node, url):
    if not isinstance(node, Element) or is_hidden(node):
        return False
    # A playable media element becomes an inline link, even with block-level fallback text.
    if node.tag in {"audio", "video"} and media_link(node, url):
        return False
    return node.tag in BLOCK_TAGS or any(contains_blocks(child, url) for child in node.children)


LANGUAGE_CLASS = re.compile(r"(?<!\S)(?:language|lang)-(\S+)")
HIGHLIGHT_CLASS = re.compile(r"(?<!\S)highlight-source-(\S+)")
LANGUAGE_NAMES = {
    "javascript": "js", "typescript": "ts", "shell": "sh", "py": "python", "yml": "yaml",
    "c++": "cpp", "golang": "go", "rs": "rust", "kt": "kotlin",
    "rb": "ruby", "cs": "csharp", "ps1": "powershell", "md": "markdown",
}


def highlight_language(node):
    """Read GitHub's highlight-source-* class from a code block's wrapper element."""
    if isinstance(node, Element):
        match = HIGHLIGHT_CLASS.search((node.attrs.get("class") or "").lower())
        if match:
            return LANGUAGE_NAMES.get(match[1], match[1])
    return ""


def code_language(node, wrapper_language=""):
    """Read the language-* class that HTML recommends on <pre> or on the <code> inside it.

    GitHub instead puts highlight-source-* on the element wrapping the <pre>, so
    that name is the fallback when the block itself carries no language class.
    Unknown names are returned as-is; the renderer drops unsupported languages.
    """
    for element in (node, *node.children):
        if isinstance(element, Element) and element.tag in {"pre", "code"}:
            match = LANGUAGE_CLASS.search((element.attrs.get("class") or "").lower())
            if match:
                return LANGUAGE_NAMES.get(match[1], match[1])
    return highlight_language(node) or wrapper_language


def ordered_list_start(value):
    match = re.fullmatch(r"\+?0*([0-9]{1,9})", (value or "").strip())
    if match:
        return int(match[1])
    return 1


def leading_checkbox(node):
    """Return the checkbox that a list item starts with, or None."""
    for child in node.children:
        if isinstance(child, str):
            if child.strip():
                return None
        elif child.tag == "input":
            kind = (child.attrs.get("type") or "").strip().lower()
            return child if kind == "checkbox" and not is_hidden(child) else None
        elif not is_hidden(child):
            return None if child.tag in {"ul", "ol"} else leading_checkbox(child)
    return None


def list_item(node, url, wrapper_language=""):
    if not isinstance(node, Element) or node.tag != "li":
        return blocks([node], url, wrapper_language)
    item = blocks(node.children, url, highlight_language(node) or wrapper_language)
    checkbox = leading_checkbox(node)
    if checkbox and item and isinstance(item[0], Paragraph):
        inlines = item[0].inlines
        while isinstance(inlines[0], Text) and not inlines[0].text.strip():
            del inlines[0]
        if isinstance(inlines[0], Text):
            inlines[0] = Text(inlines[0].text.lstrip())
        inlines.insert(0, Checkbox("checked" in checkbox.attrs))
    return item


def without_strong(inlines):
    """Unwrap bold text, because nested ** marks cancel each other out."""
    result = []
    for item in inlines:
        if isinstance(item, Strong):
            result.extend(without_strong(item.inlines))
        elif isinstance(item, (Emphasis, Strikethrough)):
            result.append(type(item)(without_strong(item.inlines)))
        else:
            result.append(item)
    return result


def visible_children(node):
    """The children of a table part, without hidden elements and the whitespace between tags."""
    return [child for child in node.children
            if (child.strip() if isinstance(child, str) else not is_hidden(child))]


def contains_table_tags(node):
    return any(child.tag in TABLE_TAGS or contains_table_tags(child)
               for child in node.children if isinstance(child, Element))


def table_cell(node, url):
    """The inlines of a cell, or None if a Markdown table cell cannot hold its content."""
    if contains_table_tags(node) or any(
            (node.attrs.get(name) or "1").strip() != "1" for name in ("rowspan", "colspan")):
        return None
    content = blocks(node.children, url)
    if not content:
        return []
    if len(content) == 1 and isinstance(content[0], Paragraph):
        return content[0].inlines
    return None


def simple_table(node, url):
    """The blocks of a table with one header row and equally long rows, or None for others.

    Pages also use tables for layout. Those have no header row or say so in their role.
    """
    roles = (node.attrs.get("role") or "").lower().split()
    if {"presentation", "none"}.intersection(roles):
        return None
    caption, rows = [], []
    for child in visible_children(node):
        if isinstance(child, str):
            return None
        if child.tag == "caption" and not contains_table_tags(child):
            caption.extend(blocks(child.children, url))
        elif child.tag in TABLE_SECTIONS:
            rows.extend((row, child.tag == "thead") for row in visible_children(child))
        elif child.tag == "tr":
            rows.append((child, False))
        elif child.tag not in {"colgroup", "col"}:
            return None
    cells = []
    for index, (row, in_head) in enumerate(rows):
        if isinstance(row, str) or row.tag != "tr" or (in_head and index):
            return None
        row_cells = visible_children(row)
        if any(isinstance(cell, str) or cell.tag not in {"td", "th"} for cell in row_cells):
            return None
        if index == 0 and not in_head and any(cell.tag != "th" for cell in row_cells):
            return None
        if not row_cells or (cells and len(row_cells) != len(cells[0])):
            return None
        cells.append([table_cell(cell, url) for cell in row_cells])
        if None in cells[-1]:
            return None
    if len(cells) < 2:
        return None
    return [*caption, Table(cells[0], cells[1:])]


def blocks(nodes, url, wrapper_language=""):
    result, pending = [], []

    def flush():
        if pending and any(not isinstance(item, Text) or item.text.strip() for item in pending):
            result.append(Paragraph(space_media_links(pending)))
        pending.clear()

    for node in nodes:
        if isinstance(node, str):
            pending.extend(inline(node, url))
            continue
        tag = node.tag
        if is_hidden(node) and tag != "iframe":  # iframe is hidden, but may be a video link
            continue
        if contains_blocks(node, url):
            flush()
            child_language = highlight_language(node) or wrapper_language
            if tag in HEADINGS:
                heading = unwrap_heading_self_link(without_permalinks(node, url), url)
                result.append(Heading(int(tag[1]), space_media_links(inline(heading, url))))
            elif tag == "pre":
                result.append(CodeBlock(
                    plain(node).strip("\r\n"), code_language(node, wrapper_language)))
            elif tag == "blockquote":
                result.append(Quote(blocks(node.children, url, child_language)))
            elif tag in {"ul", "ol"}:
                ordered = tag == "ol"
                start = ordered_list_start(node.attrs.get("start")) if ordered else 1
                result.append(ListBlock([
                    list_item(child, url, child_language) for child in node.children
                    if not isinstance(child, str) or child.strip()
                    if not isinstance(child, Element) or not is_hidden(child)
                ], ordered=ordered, start=start))
            elif tag == "dt" and not any(contains_blocks(child, url) for child in node.children):
                result.append(Paragraph([Strong(space_media_links(without_strong(inline(node, url))))]))
            elif tag == "table" and (table := simple_table(node, url)):
                result.extend(table)
            else:
                result.extend(blocks(node.children, url, child_language))
        else:
            pending.extend(inline(node, url))
    flush()
    return [block for block in result if has_content(block)]


def has_text(inlines):
    return any(
        item.text.strip() if isinstance(item, (Text, Code))
        else has_text(item.inlines) if isinstance(item, (Emphasis, Strong, Strikethrough))
        else not isinstance(item, LineBreak)
        for item in inlines
    )


def has_content(block):
    """Nested blocks are already filtered, so an empty container holds no blocks."""
    if isinstance(block, (Paragraph, Heading)):
        return has_text(block.inlines)
    if isinstance(block, ListBlock):
        return any(block.items)
    if isinstance(block, Table):
        return any(has_text(cell) for row in [block.header, *block.rows] for cell in row)
    return bool(block.blocks if isinstance(block, Quote) else block.text.strip())


def heading_text(inlines):
    return "".join(
        item.text if isinstance(item, (Text, Code, Link))
        else heading_text(item.inlines) if isinstance(item, (Emphasis, Strong))
        else " " for item in inlines
    )


def without_repeated_title(title, body):
    """Drop a first level 1 heading that says the same as the title, which may add a site name."""
    for index, block in enumerate(body):
        if isinstance(block, Heading) and block.level == 1:
            text = " ".join(heading_text(block.inlines).split())
            rest = body[:index] + body[index + 1:]
            same = " ".join(title.split()).startswith(
                tuple(text + separator for separator in (" | ", " - ", " – ", " — ", " · ")))
            if text and rest and (same or text == " ".join(title.split())):
                return text, rest
            break
    return title, body


ADDRESS = re.compile(r"^(?:[^\s@]+@[^\s@]+|[a-zA-Z][a-zA-Z0-9+.-]*://\S+|mailto:\S+)$")
NAMED_ADDRESS = re.compile(r"^(.+?)\s*<[^<>]+>$")


def article_metadata(parser):
    """Author and publication date from the page's meta tags, when they are usable."""
    metadata = {}
    author = parser.meta.get("author", "").strip()
    named = NAMED_ADDRESS.fullmatch(author)
    if named:
        author = named[1].strip()
    if author and not ADDRESS.fullmatch(author):
        metadata["author"] = author
    published = parser.meta.get("article:published_time", "").strip()
    if published:
        metadata["published"] = published
    return metadata


def matches(capture):
    return capture["kind"] == "url"


def extract(capture, ctx):
    url = capture["url"]
    fallback = [Paragraph([Link("Open article", url)])]
    title = fallback_title(url)
    try:
        fetched = ctx.get(url, text_only=True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return Note(title, fallback, warnings=[fetch_warning(exc)])
    if fetched.content_type == "text/plain":
        text = fetched.text.removeprefix("\ufeff").strip("\r\n")
        if not text.strip():
            return Note(title, fallback, warnings=["parse failed: no article content"])
        return Note(title, [CodeBlock(text)])
    try:
        parser = ArticleParser()
        parser.feed(fetched.text)
        parser.close()
        body = blocks((parser.main or parser.root).children, fetched.url or url,
                      highlight_language(parser.main) if parser.main else "")
        if not body:
            title = parser.meta.get("og:title") or title
            text = parser.meta.get("og:description") or parser.meta.get("description")
            return Note(title, [Paragraph([Text(text)]), *fallback] if text else fallback,
                        warnings=["parse failed: no article content"])
        if parser.title:
            title = "".join(plain(child) for child in parser.title.children).strip() or title
        title, body = without_repeated_title(title, body)
        return Note(title, body, article_metadata(parser))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return Note(title, fallback, warnings=["parse failed: invalid article"])
