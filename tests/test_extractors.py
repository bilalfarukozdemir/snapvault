import json
import time
from pathlib import Path

import pytest

from snapvault.extractors import extract
from snapvault.models import Context, fallback_title
from snapvault.render import render_blocks

FIXTURES = Path(__file__).parent / "fixtures"


class Response:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass

    def json(self):
        return json.loads(self.text)


class HTTP:
    def __init__(self, fixture=None):
        self.fixture = fixture

    def get(self, url, **kwargs):
        if self.fixture is None:
            raise OSError("offline")
        return Response((FIXTURES / self.fixture).read_text())


class StubHTTP:
    def __init__(self, text):
        self.text = text

    def get(self, url, **kwargs):
        return Response(self.text)


@pytest.mark.parametrize("url,fixture,source,title,body", [
    ("https://youtu.be/example", "youtube.json", "youtube", "Sample video", "Sample channel"),
    ("https://music.youtube.com/watch?v=example", "youtube.json", "youtube",
     "Sample video", "Sample channel"),
    ("https://x.com/example/status/123", "x.json", "x", "Post by Example author", "Sample post"),
    ("https://example.org/story", "article.html", "article", "Sample article", "Readable paragraph"),
])
def test_remote_extractors(tmp_path, url, fixture, source, title, body):
    capture = {"kind": "url", "url": url}
    note, name = extract(capture, Context(tmp_path, HTTP(fixture)))
    assert name == source
    assert note.title == title
    assert body in render_blocks(note.blocks)
    assert "hidden" not in render_blocks(note.blocks)
    fallback, name = extract(capture, Context(tmp_path, HTTP()))
    assert name == source
    assert fallback.title == fallback_title(url)
    assert url in render_blocks(fallback.blocks) or "Transcript unavailable" in render_blocks(fallback.blocks)


def test_text(tmp_path):
    note, source = extract({"kind": "text", "text": "Hello\nworld"}, Context(tmp_path, HTTP()))
    assert (source, note.title, render_blocks(note.blocks)) == ("text", "Hello", "Hello  \nworld")


def test_file(tmp_path):
    note, source = extract(
        {"kind": "file", "files": [{"name": "image.png"}]}, Context(tmp_path, HTTP())
    )
    assert source == "file"
    assert note.attachments == ["image.png"]


def test_article_structure(tmp_path):
    html = (
        '<main><h2>Heading</h2><p>Before <strong>bold</strong> '
        '<a href="/story">story</a> <a href="javascript:x">bad</a></p>'
        '<ul><li>One</li><li>Two</li></ul><blockquote>Quote</blockquote>'
        '<pre>if x &lt; y:\n    print(`x`)</pre>'
        '<img src="/image.png" alt="picture"></main>'
    )

    class ArticleHTTP:
        def get(self, url, **kwargs):
            return Response(html)

    note, _ = extract({"kind": "url", "url": "https://example.org/"}, Context(tmp_path, ArticleHTTP()))
    body = render_blocks(note.blocks)
    assert "## Heading" in body
    assert "**bold**" in body
    assert "[story](<https://example.org/story>)" in body
    assert "javascript:" not in body and "bad" in body
    assert "- One\n- Two" in body and "> Quote" in body
    assert "```\nif x < y:\n    print(`x`)\n```" in body
    assert "[Image: picture](<https://example.org/image.png>)" in body


@pytest.mark.parametrize("html,expected", [
    ('<video src="/demo.mp4"></video>', "[Video](<https://example.org/demo.mp4>)"),
    ('<audio src="song.ogg"></audio>', "[Audio](<https://example.org/news/song.ogg>)"),
    ('<video><source src="/demo.mp4"><source src="/other.webm"></video>',
     "[Video](<https://example.org/demo.mp4>)"),
    ('<audio><source src="//media.example.org/song.ogg"><source src="/other.mp3"></audio>',
     "[Audio](<https://media.example.org/song.ogg>)"),
    ('<video src="/direct.mp4"><source src="/nested.mp4"></video>',
     "[Video](<https://example.org/direct.mp4>)"),
    ('<audio src=" "><source src="/song.m4a"></audio>',
     "[Audio](<https://example.org/song.m4a>)"),
    ('<video src="/demo.mp4"><p>Fallback text</p></video>',
     "[Video](<https://example.org/demo.mp4>)"),
    ('<video src="/my video.mp4?x=1&amp;y=2"></video>',
     "[Video](<https://example.org/my%20video.mp4?x=1&y=2>)"),
    ('<a href="/details"><video src="/demo.mp4"></video></a>',
     "[Video](<https://example.org/demo.mp4>)"),
    (('<p><a href="/details">Listen <span><audio><source src="/song.ogg">'
      'Fallback</audio></span></a></p>'),
     "[Listen](<https://example.org/details>) [Audio](<https://example.org/song.ogg>)"),
    (('<a href="/details"><img src="/cover.png" alt="Cover">'
      '<video src="/demo.mp4"></video></a>'),
     "[Cover](<https://example.org/details>) [Video](<https://example.org/demo.mp4>)"),
    ('<a href="/details">Listen <audio src="javascript:alert(1)">here</audio></a>',
     "[Listen here](<https://example.org/details>)"),
    ('<a href="/details">Read<span hidden><video src="/demo.mp4"></video></span></a>',
     "[Read](<https://example.org/details>)"),
    ('<h2><a href="#back"><video src="/demo.mp4"></video></a></h2>',
     "## [Video](<https://example.org/demo.mp4>)"),
    ('<h2><a href="#back"><audio src="/song.ogg"></audio></a></h2>',
     "## [Audio](<https://example.org/song.ogg>)"),
    ('<a href="/details">Watch <video src="/demo.mp4"><p>Fallback</p></video></a>',
     "[Watch](<https://example.org/details>) [Video](<https://example.org/demo.mp4>)"),
    ('<h2>Heading<a href="#back"><video src="/demo.mp4" hidden></video></a></h2>',
     "## Heading"),
    ('<h2>Heading<a href="#back"><audio src="javascript:alert(1)"></audio></a></h2>',
     "## Heading"),
    ('<video src="/demo.mp4" hidden></video><p>Visible</p>', "Visible"),
    ('<p>Watch <strong><video src="/demo.mp4"></video></strong> here.</p>',
     "Watch **[Video](<https://example.org/demo.mp4>)** here."),
    ('<video><source src="/demo.mp4"></video><audio><source src="/song.ogg"></audio>',
     "[Video](<https://example.org/demo.mp4>) [Audio](<https://example.org/song.ogg>)"),
    ('<p><video src="/a.mp4"></video><audio src="/b.ogg"></audio></p>',
     "[Video](<https://example.org/a.mp4>) [Audio](<https://example.org/b.ogg>)"),
    ('<p><audio src="/b.ogg"></audio><video src="/a.mp4"></video></p>',
     "[Audio](<https://example.org/b.ogg>) [Video](<https://example.org/a.mp4>)"),
    ('<video src="/a.mp4"></video><video src="/b.mp4"></video>',
     "[Video](<https://example.org/a.mp4>) [Video](<https://example.org/b.mp4>)"),
    ('<audio src="/a.ogg"></audio> <audio src="/b.ogg"></audio>',
     "[Audio](<https://example.org/a.ogg>) [Audio](<https://example.org/b.ogg>)"),
    ('<p><video src="/a.mp4"></video><a href="/b">text</a></p>',
     "[Video](<https://example.org/a.mp4>) [text](<https://example.org/b>)"),
    ('<p><a href="/b">text </a><video src="/a.mp4"></video></p>',
     "[text](<https://example.org/b>) [Video](<https://example.org/a.mp4>)"),
    ('<p><img src="/i.png" alt="photo"><b><audio src="/a.ogg"></audio></b></p>',
     "[Image: photo](<https://example.org/i.png>) **[Audio](<https://example.org/a.ogg>)**"),
    ('<p>Watch <video src="/a.mp4"></video> and listen.</p>',
     "Watch [Video](<https://example.org/a.mp4>) and listen."),
    ('<p><a href="/a">Video</a><a href="/b">Audio</a></p>',
     "[Video](<https://example.org/a>)[Audio](<https://example.org/b>)"),
    (('<p><span><video src="/a.mp4"></video></span><span><audio src="/b.ogg"></audio>'
     '</span></p>'),
     "[Video](<https://example.org/a.mp4>) [Audio](<https://example.org/b.ogg>)"),
    (('<p><strong><video src="/a.mp4"></video></strong><em><audio src="/b.ogg"></audio>'
     '</em></p>'),
     "**[Video](<https://example.org/a.mp4>)** *[Audio](<https://example.org/b.ogg>)*"),
    ('<h2><video src="/a.mp4"></video><audio src="/b.ogg"></audio></h2>',
     "## [Video](<https://example.org/a.mp4>) [Audio](<https://example.org/b.ogg>)"),
    ('<video src="/a.mp4"></video><br><audio src="/b.ogg"></audio>',
     "[Video](<https://example.org/a.mp4>)  \n[Audio](<https://example.org/b.ogg>)"),
    (('<p><video src="/a.mp4"></video><a href="/details"><audio src="/b.ogg">'
     '</audio></a></p>'),
     "[Video](<https://example.org/a.mp4>) [Audio](<https://example.org/b.ogg>)"),
    (('<p><video src="/a.mp4"></video><span hidden>ignored</span>'
     '<audio src="/b.ogg"></audio></p>'),
     "[Video](<https://example.org/a.mp4>) [Audio](<https://example.org/b.ogg>)"),
    ('<video src="https://[bad"><p>Fallback text</p></video>', "Fallback text"),
    ('<audio src="javascript:alert(1)">Fallback text</audio>', "Fallback text"),
    (('<audio><source src="data:audio/wav;base64,AA"><source src="/later.ogg">'
      'Fallback text</audio>'), "Fallback text"),
    ('<video><source><source src="/later.mp4">Fallback text</video>', "Fallback text"),
    ('<video><track src="/captions.vtt">Fallback text</video>', "Fallback text"),
])
def test_article_media_links(tmp_path, html, expected):
    url = "https://example.org/news/story"
    requests = []

    class ArticleHTTP:
        def get(self, target, **kwargs):
            requests.append(target)
            assert target == url
            return Response("<main>" + html + "</main>")

    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, ArticleHTTP()))
    assert source == "article"
    assert not note.warnings
    assert render_blocks(note.blocks) == expected
    assert requests == [url]  # Preserve a link; never download media.


@pytest.mark.parametrize("html", ['<video></video>', '<audio src=""></audio>'])
def test_article_media_without_source_falls_back(tmp_path, html):
    url = "https://example.org/news/story"
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, StubHTTP(html)))
    assert source == "article"
    assert note.warnings == ["parse failed: no article content"]
    assert render_blocks(note.blocks) == "[Open article](<https://example.org/news/story>)"


@pytest.mark.parametrize("html, expected", [
    ('<p>Watch <iframe src="https://www.youtube.com/embed/dQw4w9WgXcQ"></iframe> now.</p>',
     "Watch [YouTube video](<https://www.youtube.com/watch?v=dQw4w9WgXcQ>) now."),
    ('<p><iframe src="https://player.vimeo.com/video/76979871"></iframe></p>',
     "[Vimeo video](<https://vimeo.com/76979871>)"),
    ('<p>Text</p><iframe src="https://ads.example.net/slot"></iframe>', "Text"),
    ('<iframe src="//www.youtube-nocookie.com/embed/dQw4w9WgXcQ?start=30"></iframe>',
     "[YouTube video](<https://www.youtube.com/watch?v=dQw4w9WgXcQ>)"),
    ('<iframe src="http://www.youtube.com/embed/dQw4w9WgXcQ"></iframe>',
     "[YouTube video](<https://www.youtube.com/watch?v=dQw4w9WgXcQ>)"),
    ('<iframe src="about:blank" data-src="https://www.youtube.com/embed/dQw4w9WgXcQ"></iframe>',
     "[YouTube video](<https://www.youtube.com/watch?v=dQw4w9WgXcQ>)"),
    ('<iframe src="https://www.youtube.com/embed/videoseries?si=a&amp;list=PL-x_1&amp;b=c"></iframe>',
     "[YouTube playlist](<https://www.youtube.com/playlist?list=PL-x_1>)"),
    ('<p>Text</p><iframe src="https://www.youtube.com/embed/live_stream?channel=UC1"></iframe>',
     "Text"),
    (('<iframe src="https://www.youtube.com/embed/dQw4w9WgXcQ"></iframe>'
      '<iframe src="https://player.vimeo.com/video/76979871"></iframe>'),
     ("[YouTube video](<https://www.youtube.com/watch?v=dQw4w9WgXcQ>) "
      "[Vimeo video](<https://vimeo.com/76979871>)")),
])
def test_article_video_embeds_link_to_the_video(tmp_path, html, expected):
    url = "https://example.org/news/story"
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, StubHTTP(
        "<main>" + html + "</main>")))
    assert source == "article"
    assert render_blocks(note.blocks) == expected


def test_article_media_fixture(tmp_path):
    note, source = extract({"kind": "url", "url": "https://example.org/news/story"},
                           Context(tmp_path, HTTP("article_media.html")))
    assert source == "article"
    assert note.title == "Field recording notes"
    assert not note.warnings
    assert render_blocks(note.blocks) == (
        "Watch the demonstration:\n\n"
        "[Video](<https://example.org/media/demo.mp4>)\n\n"
        "Demonstration clip.\n\n"
        "Listen to the recording:\n\n"
        "[Audio](<https://example.org/news/recording.ogg>)\n\n"
        "End of notes."
    )


def test_wikipedia_article_noise(tmp_path):
    capture = {"kind": "url", "url": "https://example.org/wiki/Article"}
    note, source = extract(capture, Context(tmp_path, HTTP("wikipedia.html")))
    body = render_blocks(note.blocks)
    assert source == "article"
    assert note.title == "Sample encyclopedia article"
    assert "## History" in body
    assert "Readable text" in body
    assert "[related article](<https://example.org/article>)" in body
    assert "Ordinary paragraph." in body
    assert "- Visible item" in body
    assert "hidden" not in body
    assert "#cite" not in body
    assert "[1]" not in body


def parse_article(html, url="https://example.org/"):
    from snapvault.extractors.article import ArticleParser, blocks, plain

    parser = ArticleParser()
    parser.feed(html)
    parser.close()
    title = "".join(plain(child) for child in parser.title.children) if parser.title else ""
    return title, render_blocks(blocks((parser.main or parser.root).children, url))


@pytest.mark.parametrize(("attribute", "expected"), [
    ('start="5"', "5. five\n6. six"),
    ('start="  +0000000005  "', "5. five\n6. six"),
    ('start="0"', "0. five\n1. six"),
    ("", "1. five\n2. six"),
    ("start", "1. five\n2. six"),
    ('start="-5"', "1. five\n2. six"),
    ('start="5.0"', "1. five\n2. six"),
    ('start="1000000000"', "1. five\n2. six"),
])
def test_article_ordered_list_start(attribute, expected):
    _, body = parse_article(f"<main><ol {attribute}><li>five</li><li>six</li></ol></main>")
    assert body == expected


def test_only_footnote_markers_are_dropped_as_references():
    _, body = parse_article(
        "<main><p>Use <a class='reference internal' href='/venv'>venv</a> or "
        "<a class='reference external' href='https://pypi.org'>PyPI</a>."
        "<sup class='mw-ref reference'><a href='#cite'>[1]</a></sup></p></main>"
    )
    assert body == "Use [venv](<https://example.org/venv>) or [PyPI](<https://pypi.org>)."


def test_article_hidden_content_and_title():
    title, body = parse_article(
        "<head><title>Real title</title></head><body><nav><article>hidden</article></nav>"
        "<aside><article>hidden</article></aside><main><title>fake</title>"
        "<svg><title>wrong</title></svg><iframe>hidden</iframe><object>hidden</object>"
        "<template>hidden</template><form>hidden</form><a href='/'>visible<script>hidden</script>"
        "<style>hidden</style></a><pre>first<br/>second<script>hidden</script></pre>"
        "<img src=''><img alt='missing'></main></body>"
    )
    assert title == "Real title"
    assert body == "[visible](<https://example.org/>)\n\n```\nfirst\nsecond\n```"
    assert parse_article("<title>fake</title><p>visible") == ("", "visible")


@pytest.mark.parametrize("body", [
    "<body><main><p>Readable article paragraph.</p></main></body>",
    "<main><p>Readable article paragraph.</p></main>",
    "<p>Readable article paragraph.</p>",
    "<span>Readable article paragraph.</span>",
    "Readable article paragraph.",
])
def test_article_optional_head_end_tag(tmp_path, body):
    html = ("<!doctype html><html lang='en'><head><title>Sample story</title>"
            "<meta name='description' content='Metadata only'>"
            "<template><p>hidden template</p></template>"
            "<style>hidden style</style><script>hidden script</script>" + body + "</html>")
    note, source = extract({"kind": "url", "url": "https://example.org/story"},
                           Context(tmp_path, StubHTTP(html)))
    assert source == "article"
    assert not note.warnings
    assert note.title == "Sample story"
    assert render_blocks(note.blocks) == "Readable article paragraph."


def test_article_explicit_head_end_tag(tmp_path):
    html = ("<!doctype html><html lang='en'><head><title>Sample story</title>"
            "<template><p>hidden template</p></template></head>"
            "<body><main><p>Readable article paragraph.</p></main></body></html>")
    note, _ = extract({"kind": "url", "url": "https://example.org/story"},
                      Context(tmp_path, StubHTTP(html)))
    assert not note.warnings
    assert note.title == "Sample story"
    assert render_blocks(note.blocks) == "Readable article paragraph."


@pytest.mark.parametrize("stray", ["<div>Stray</div>", "Stray", "<div><p>Stray"])
def test_article_title_after_stray_content_in_head(stray):
    title, body = parse_article(
        f"<head>{stray}<title>Sample story</title><meta name='author' content='Ann'></head>"
        "<body><p>Readable article paragraph.</p></body>"
    )
    assert title == "Sample story"
    assert body == "Stray\n\nReadable article paragraph."


@pytest.mark.parametrize("end", ["</head>", "<body>", "</head><body>"])
def test_article_title_after_the_head_is_not_the_page_title(end):
    title, _ = parse_article(f"<head><div>Stray</div>{end}<title>fake</title><p>visible</p>")
    assert title == ""


def test_decorative_images_are_skipped():
    _, body = parse_article(
        "<main><p>Text</p><img src='/spacer.gif' alt=''><img src='/bare.gif' alt>"
        "<img src='/chart.png' alt='Chart'><img src='/unknown.png'></main>"
    )
    assert "spacer" not in body and "bare" not in body
    assert "[Image: Chart](<https://example.org/chart.png>)" in body
    assert "(<https://example.org/unknown.png>)" in body


@pytest.mark.parametrize("attributes,expected", [
    ("src='data:image/gif;base64,R0' data-src='/photo.jpg' alt='A photo'",
     "[Image: A photo](<https://example.org/photo.jpg>)"),
    ("data-src='/photo.jpg' alt='A photo'",
     "[Image: A photo](<https://example.org/photo.jpg>)"),
    ("src='  ' data-src=' image.jpg ' alt='A photo'",
     "[Image: A photo](<https://example.org/news/image.jpg>)"),
    ("src='/original.jpg' data-src='/other.jpg' alt='A photo'",
     "[Image: A photo](<https://example.org/original.jpg>)"),
    ("src='data:image/gif;base64,R0' data-src='/photo.jpg' alt=''", ""),
    ("data-src='/photo.jpg' alt", ""),
    ("src='data:image/gif;base64,R0' data-src=' ' alt='A photo'", "Image: A photo"),
    ("data-src='javascript:alert(1)' alt='A photo'", "Image: A photo"),
    ("data-src='http://[' alt='A photo'", ""),
    ("src='data:image/gif;base64,R0' data-src='http://[' alt='A photo'", "Image: A photo"),
    ("src='/original.jpg' data-src='http://[' alt='A photo'",
     "[Image: A photo](<https://example.org/original.jpg>)"),
])
def test_article_lazy_loaded_images(tmp_path, attributes, expected):
    html = f"<main><p>News</p><p><img {attributes}></p></main>"
    note, source = extract({"kind": "url", "url": "https://example.org/news/story"},
                           Context(tmp_path, StubHTTP(html)))
    assert source == "article"
    assert not note.warnings
    assert render_blocks(note.blocks) == "News" + ("\n\n" + expected if expected else "")


@pytest.mark.parametrize("image,expected", [
    ("<img srcset='/small.png 480w, /large.png 1200w, /medium.png 800w' alt='A photo'>", "/large.png"),
    ("<img srcset='/one.png, /two.png 2x, /half.png 1.5x' alt='A photo'>", "/two.png"),
    ("<img srcset='/w_400,h_300/a.png 400w,\n /w_800,h_600/a.png 800w' alt='A photo'>", "/w_800,h_600/a.png"),
    ("<img src='data:image/gif;base64,R0' srcset='/large.png 2x' alt='A photo'>", "/large.png"),
    ("<img src='/original.png' srcset='/large.png 2x' alt='A photo'>", "/original.png"),
    ("<img data-src='/lazy.png' srcset='/large.png 2x' alt='A photo'>", "/lazy.png"),
    ("<img data-src='http://[' srcset='/large.png 2x' alt='A photo'>", "/large.png"),
    ("<img srcset='http://[ 3x, javascript:alert(1) 2x, /good.png' alt='A photo'>", "/good.png"),
    ("<img src='http://[' srcset='/large.png 2x' alt='A photo'>", "/large.png"),
    ("<img src='about:blank' srcset='/large.png 2x' alt='A photo'>", "/large.png"),
    ("<img src='javascript:1' data-src='/lazy.png' alt='A photo'>", "/lazy.png"),
    ("<img srcset='/a\u00a0b.png 2x' alt='A photo'>", "/a%C2%A0b.png"),
    ("<picture><source srcset='/a.png'><img alt='A photo'><img alt='Another'></picture>", "/a.png"),
    ("<img srcset='/odd.png huge, /good.png .5x' alt='A photo'>", "/good.png"),
    ("<img srcset='/odd.png huge' alt='A photo'>", "/odd.png"),
    ("<picture><source srcset='/a.webp 1x, /b.webp 2x'><source srcset='/c.png'><img alt='A photo'></picture>",
     "/b.webp"),
    ("<picture><source media='print'><source srcset='http://['><source srcset='/c.png'><img alt='A photo'></picture>",
     "/c.png"),
    ("<picture><source srcset='/a.webp'><img src='/original.png' alt='A photo'></picture>", "/original.png"),
    ("<picture><source srcset='/a.webp'><img srcset='/own.png 2x' alt='A photo'></picture>", "/own.png"),
])
def test_article_srcset_images(tmp_path, image, expected):
    html = f"<main><p>News</p><p>{image}</p><p>End</p></main>"
    note, _ = extract({"kind": "url", "url": "https://example.org/news/story"},
                      Context(tmp_path, StubHTTP(html)))
    assert not note.warnings
    assert render_blocks(note.blocks) == (
        f"News\n\n[Image: A photo](<https://example.org{expected}>)\n\nEnd")


@pytest.mark.parametrize("image", [
    "<img srcset='http://[ 2x' alt='A photo'>",
    "<img src='http://[' alt='A photo'>",
    "<img srcset=' , ,, ' alt='A photo'>",
    "<img srcset alt='A photo'>",
    "<img srcset='/spacer.png 2x' alt=''>",
    "<picture><source srcset='/spacer.png'><img alt=''></picture>",
    "<picture><source srcset='/a.png'></picture>",
])
def test_article_unusable_srcset_keeps_the_article(tmp_path, image):
    html = f"<main><p>News</p><p>{image}</p><p>End</p></main>"
    note, source = extract({"kind": "url", "url": "https://example.org/news/story"},
                           Context(tmp_path, StubHTTP(html)))
    assert source == "article"
    assert render_blocks(note.blocks) == "News\n\nEnd"


@pytest.mark.parametrize("srcset", ["1" * 200_000, "/a.png " + "1" * 200_000, "/a.png" + "," * 200_000,
                                    "/a.png" + " " * 200_000 + ",", "/a.png 1x," * 20_000])
def test_article_long_srcset_is_read_quickly(tmp_path, srcset):
    start = time.perf_counter()
    extract({"kind": "url", "url": "https://example.org/news/story"},
            Context(tmp_path, StubHTTP(f"<main><p>News</p><img srcset='{srcset}'></main>")))
    assert time.perf_counter() - start < 5


def test_article_picture_with_many_images_is_read_quickly(tmp_path):
    html = f"<main><p>News</p><picture><source srcset='/{'a' * 80_000}'>{'<img>' * 2_000}</picture></main>"
    start = time.perf_counter()
    extract({"kind": "url", "url": "https://example.org/news/story"}, Context(tmp_path, StubHTTP(html)))
    assert time.perf_counter() - start < 2


def test_article_depth_and_optional_end_tags():
    _, body = parse_article(
        "<main>" + "<div>" * 40 + "<br/><img/></unknown></br>" + "</div>" * 40
        + "<p>paragraph" * 40 + "<ul>" + "<li>item" * 40 + "</ul><p>last</main>"
    )
    assert body.count("paragraph") == 40
    assert body.count("- item") == 40
    assert body.endswith("last")


@pytest.mark.parametrize("flood", ["<h1>x</h1>", "<li>x</li>", "<p>x</p>"])
def test_hostile_nesting_finishes_quickly_with_fallback(tmp_path, flood):
    html = "<main>" + "<span>" * 250 + flood * 9000 + "<span>" * 300
    started = time.monotonic()
    note, source = extract(
        {"kind": "url", "url": "https://example.org/bad"}, Context(tmp_path, StubHTTP(html))
    )
    assert time.monotonic() - started < 2
    assert source == "article"
    assert note.warnings == ["parse failed: invalid article"]
    assert "https://example.org/bad" in render_blocks(note.blocks)


@pytest.mark.parametrize("html,expected", [
    ('<pre><code class="hljs language-python">\nprint(1)\n</code></pre>', "```python\nprint(1)\n```"),
    ('<pre class="lang-JavaScript">x</pre>', "```js\nx\n```"),
    ('<pre><code class="language-brainfuck">x</code></pre>', "```\nx\n```"),
    ('<pre><code class="slang-python">  x\n\n  y</code></pre>', "```\n  x\n\n  y\n```"),
    ("<pre>x</pre>", "```\nx\n```"),
    ('<div class="highlight highlight-source-python"><pre>print(1)</pre></div>',
     "```python\nprint(1)\n```"),
    ('<div class="highlight-source-javascript"><div><pre>x</pre></div></div>',
     "```js\nx\n```"),
    ('<div class="highlight-source-made-up"><pre>x</pre></div>', "```\nx\n```"),
    ('<div class="xhighlight-source-python"><pre>x</pre></div>', "```\nx\n```"),
    ('<div class="highlight-source-python"><pre><code class="language-js">x</code></pre></div>',
     "```js\nx\n```"),
    ('<div class="highlight-source-python"><pre>x</pre></div><pre>y</pre>',
     "```python\nx\n```\n\n```\ny\n```"),
])
def test_code_block_language(html, expected):
    assert parse_article(f"<main>{html}</main>")[1] == expected


@pytest.mark.parametrize("html,expected", [
    ("<p>Run <code>pip install a_b*</code> first.</p>", "Run `pip install a_b*` first."),
    ("<p><code>\n  a\n  b </code></p>", "`a b`"),
    ("<p><code><span>f</span>(<b>x</b>, <i>y</i>)</code></p>", "`f(x, y)`"),
    ("<p><code>list[<a href='/str'>str</a>]</code></p>",
     "`list[`[str](<https://example.org/str>)`]`"),
    ("<p><a href='/f'><code>f_</code></a></p>", r"[f\_](<https://example.org/f>)"),
    ("<p><code>one<br>two</code></p>", "`one`  \n`two`"),
    ("<h2>The <code>a_b</code> option</h2>", "## The `a_b` option"),
    ("<ul><li><code>-v</code>: verbose</li></ul>", "- `-v`: verbose"),
    ("<p>a</p><p><code> </code></p><p>b</p>", "a\n\nb"),
    ("<pre><code>a_b\n`c`</code></pre>", "```\na_b\n`c`\n```"),
])
def test_inline_code(html, expected):
    assert parse_article(f"<main>{html}</main>")[1] == expected


@pytest.mark.parametrize("html,expected", [
    ("<p>he said <q>hi</q></p>", 'he said "hi"'),
    ("<p>a <q>b <em>c</em></q> d</p>", 'a "b *c*" d'),
    ("<p>a<q></q>b<q> </q>c</p>", "ab c"),
    ("<p><a href='/x'>see <q>hi</q></a></p>", '[see "hi"](<https://example.org/x>)'),
    ("<h2>The <q>best</q> tool</h2>", '## The "best" tool'),
])
def test_quotation_marks(html, expected):
    assert parse_article(f"<main>{html}</main>")[1] == expected


def test_moderate_overflow_still_parses():
    _, body = parse_article(
        "<main><p>kept</p>" + "<div>" * 40 + "<h1>x</h1>" * 100 + "</div>" * 40 + "<p>after</main>"
    )
    assert "kept" in body
    assert body.endswith("after")


def test_content_hidden_by_the_page_is_skipped():
    _, body = parse_article(
        "<main hidden><p>secret</p></main><main><p>Text<span hidden>secret</span></p>"
        "<div hidden><p>secret</p></div><div hidden=''>secret</div>"
        "<select><option>secret</option></select><textarea>secret</textarea>"
        "<div hidden='until-found'><p>Collapsed answer</p></div>"
        "</main>"
    )
    assert body == "Text\n\nCollapsed answer"


@pytest.mark.parametrize("html", [
    "<body aria-hidden='true'><main><p>whole page</p></main></body>",
    ("<body><div id=root aria-hidden='true'><main><p>whole page</p></main></div>"
     "<div role=dialog>cookies</div></body>"),
])
def test_page_behind_an_open_dialog_is_kept(html):
    assert parse_article(html)[1] == "whole page"


@pytest.mark.parametrize("html", [
    "<body hidden><main><p>whole page</p></main></body>",
    "<html hidden><body><main><p>whole page</p></main></body></html>",
    "<body hidden><p>whole page</p></body>",
    "<body hidden><main><p>whole page</p><p hidden>secret</p></main></body>",
])
def test_page_hidden_until_its_script_runs_is_kept(html):
    assert parse_article(html)[1] == "whole page"


class TypedResponse(Response):
    def __init__(self, text, content_type):
        super().__init__(text)
        self.headers = {"Content-Type": content_type}


class TypedHTTP:
    def __init__(self, text, content_type):
        self.response = TypedResponse(text, content_type)

    def get(self, url, **kwargs):
        return self.response


@pytest.mark.parametrize("content_type", ["text/plain", "Text/Plain; charset=utf-8"])
def test_plain_text_keeps_its_lines(tmp_path, content_type):
    url = "https://example.org/README.rst"
    text = "\ufeffTitle\r\n=====\r\n\r\n  indented <b>not bold</b>\r\n* item &amp; more\r\n"
    note, source = extract({"kind": "url", "url": url}, Context(tmp_path, TypedHTTP(text, content_type)))
    assert source == "article"
    assert note.title == fallback_title(url)
    assert not note.warnings
    assert render_blocks(note.blocks) == (
        "```\nTitle\n=====\n\n  indented <b>not bold</b>\n* item &amp; more\n```"
    )


def test_empty_plain_text_falls_back_to_the_link(tmp_path):
    url = "https://example.org/empty.txt"
    note, _ = extract({"kind": "url", "url": url}, Context(tmp_path, TypedHTTP("\n \n", "text/plain")))
    assert note.warnings == ["parse failed: no article content"]
    assert render_blocks(note.blocks) == f"[Open article](<{url}>)"


def test_html_with_a_content_type_is_still_an_article(tmp_path):
    http = TypedHTTP("<head><title>Story</title></head><p>one\ntwo</p>", "text/html; charset=utf-8")
    note, _ = extract({"kind": "url", "url": "https://example.org/story"}, Context(tmp_path, http))
    assert (note.title, render_blocks(note.blocks)) == ("Story", "one two")


def test_article_blocks_inside_wrappers():
    _, body = parse_article(
        "<main><table><tr><td><pre>code</pre></td></tr></table>"
        "<figure><h2>Heading</h2></figure><details><ul><li>item</li>"
        "<div>extra</div></ul></details><span><pre>more</pre></span></main>"
    )
    assert "```\ncode\n```" in body and "```\nmore\n```" in body
    assert "## Heading" in body and "- item\n- extra" in body


def test_empty_blocks_are_dropped():
    _, body = parse_article(
        "<main><h1></h1><h2><b> </b><br></h2><blockquote><p> </p></blockquote><ul><li></li></ul>"
        "<pre>\n</pre><p>Text</p><ol><li>One</li><li></li><li>Three</li></ol></main>"
    )
    assert body == "Text\n\n1. One\n2. \n3. Three"


def test_page_with_only_empty_blocks_is_reported(tmp_path):
    html = "<body><div id='root'><h1></h1></div></body>"
    note, _ = extract({"kind": "url", "url": "https://example.org/app"},
                      Context(tmp_path, StubHTTP(html)))
    assert note.warnings == ["parse failed: no article content"]
    assert render_blocks(note.blocks) == "[Open article](<https://example.org/app>)"


@pytest.mark.parametrize("html,expected", [
    ("<p>foo<a href='javascript:x'> </a>bar</p>", "foo bar"),
    ("<p>a</p><p><img src='data:image/png;base64,AA'></p><p>b</p>", "a\n\nb"),
])
def test_dropped_links_and_images_leave_clean_text(html, expected):
    assert parse_article(html)[1] == expected


def test_long_ancestor_class_is_parsed_once():
    from snapvault.extractors.article import ArticleParser

    class CountingClass(str):
        calls = 0

        def lower(self):
            self.calls += 1
            return super().lower()

    classes = CountingClass("navbox " + "word " * 30000)
    parser = ArticleParser()
    parser.handle_starttag("div", [("class", classes)])
    parser.feed("<main>hidden</main>" * 5000 + "</div><main>visible</main>")
    assert classes.calls == 1
    assert parser.main.children == ["visible"]


def test_links_without_text():
    _, body = parse_article(
        "<main><p><a name='top'></a>Start <a id='x'><b>here</b></a></p>"
        "<p><a href='/full.png'><img src='/small.png' alt='Diagram'></a></p>"
        "<p><a href='/full.png'><img src='/small.png' alt='Diagram'> Caption</a></p></main>"
    )
    assert body == (
        "Start **here**\n\n[Diagram](<https://example.org/full.png>)\n\n"
        "[Caption](<https://example.org/full.png>)"
    )


def test_deep_svg_preserves_article_text():
    _, body = parse_article(
        "<main><p>before</p><svg>" + "<g>" * 300 + "<text>hidden</text>"
        + "</g>" * 300 + "</svg><p>after</p></main>"
    )
    assert body == "before\n\nafter"


@pytest.mark.parametrize(("name", "expected"), [
    ("rb", "ruby"), ("cs", "csharp"), ("ps1", "powershell"), ("md", "markdown"),
    ("toml", "toml"), ("made-up", ""),
])
def test_article_code_language_names(name, expected):
    _, body = parse_article(f'<main><pre><code class="language-{name}">x</code></pre></main>')
    assert body == f"```{expected}\nx\n```"


@pytest.mark.parametrize(("html", "expected"), [
    ('<h2>Basic use<a class="headerlink" href="#basic-use">¶</a></h2>', "## Basic use"),
    ('<h2>Basic use <span><a href="#basic-use">#</a></span></h2>', "## Basic use"),
    ('<h2><a href="#basic-use">§</a> Basic use</h2>', "## Basic use"),
    ('<h2>Basic use<a href="#basic-use"><svg><path></path></svg></a></h2>', "## Basic use"),
    ('<h2>Basic use<a href="#basic-use">\u200b</a></h2>', "## Basic use"),
    ('<h2><a href="#basic-use">Basic use</a></h2>', "## Basic use"),
    ('<h2>Use <a href="/b">#</a></h2>', r"## Use [\#](<https://example.org/b>)"),
    ('<p>See <a href="#note">#</a></p>', r"See [\#](<https://example.org/#note>)"),
])
def test_article_heading_permalinks(html, expected):
    assert parse_article(f"<main>{html}</main>")[1] == expected


@pytest.mark.parametrize(("html", "expected"), [
    ('<h2><a class="header" href="#lists">Lists</a></h2>', "## Lists"),
    ('<h2><a href="https://example.org/markdown.html#lists">Lists</a></h2>', "## Lists"),
    ('<h2><a href="#lists">The <code>a_b</code> option</a></h2>', "## The `a_b` option"),
    ('<h2><a href="https://example.org/other.html#lists">Lists</a></h2>',
     "## [Lists](<https://example.org/other.html#lists>)"),
    ('<h2><a href="/other">Other</a></h2>', "## [Other](<https://example.org/other>)"),
    ('<h2>See <a href="#lists">Lists</a></h2>',
     "## See [Lists](<https://example.org/markdown.html#lists>)"),
    ('<h2><a href="#lists">Lists</a> details</h2>',
     "## [Lists](<https://example.org/markdown.html#lists>) details"),
])
def test_article_heading_self_links(html, expected):
    url = "https://example.org/markdown.html"
    assert parse_article(f"<main>{html}</main>", url=url)[1] == expected


def article_from_meta(tmp_path, head):
    html = f'<html><head><title>Story</title>{head}</head><body><main><p>Text.</p></main></body></html>'
    note, source = extract({"kind": "url", "url": "https://example.org/story"},
                           Context(tmp_path, StubHTTP(html)))
    assert source == "article"
    return note


@pytest.mark.parametrize(("head", "metadata"), [
    (('<meta name="author" content="Jane Doe">'
      '<meta property="article:published_time" content="2026-02-03T04:05:06Z">'),
     {"author": "Jane Doe", "published": "2026-02-03T04:05:06Z"}),
    ('<meta name="author" content="Jane Doe &lt;jane@example.com&gt;">', {"author": "Jane Doe"}),
    ('<meta name="author" content="https://example.org/jane">', {}),
    ('<meta name="author" content="jane@example.com">', {}),
    ('<meta name="author" content="   "><meta property="article:published_time" content="">', {}),
    ('<meta property="og:title" content="Other">', {}),
])
def test_article_author_and_published_metadata(tmp_path, head, metadata):
    assert article_from_meta(tmp_path, head).metadata == metadata


@pytest.mark.parametrize(("html", "expected"), [
    (('<p>Before <a href="http://[broken">the <strong>bad</strong> '
      '<em>link</em> <code>x_y</code></a> after.</p>'),
     "Before the **bad** *link* `x_y` after."),
    ('<ul><li><a href="/good">good</a> and <a href="http://[broken"><b>bad</b></a></li></ul>',
     "- [good](<https://example.org/good>) and **bad**"),
    ('<h2>Title <a href="http://[broken"><i>part</i></a></h2>', "## Title *part*"),
    ('<p>See <a href="/story">story</a>.</p>', "See [story](<https://example.org/story>)."),
])
def test_article_malformed_link_becomes_text(html, expected):
    assert parse_article(f"<main>{html}</main>")[1] == expected


def test_article_with_malformed_link_saves_rest(tmp_path):
    html = ('<html><head><title>Lost wonders</title></head><body><main>'
            '<h1>Lost wonders</h1><p>First paragraph.</p>'
            '<p>Footer <a href="http://[broken">broken link</a>.</p>'
            '</main></body></html>')
    note, source = extract({"kind": "url", "url": "https://example.org/story"},
                           Context(tmp_path, StubHTTP(html)))
    assert source == "article"
    assert note.warnings == []
    body = render_blocks(note.blocks)
    assert "First paragraph." in body
    assert "Footer broken link." in body
    assert "http://[broken" not in body


@pytest.mark.parametrize(("html", "expected"), [
    ("x<sup>2</sup> is not x2", "x^2 is not x2"),
    ("10<sup>-3</sup> m", "10^(-3) m"),
    ("e<sup><i>n</i> + 1</sup> m", "e^(n + 1) m"),
    ('a<sup><a href="https://example.org/1">1</a></sup> b', "a[1](<https://example.org/1>) b"),
    ('a<sup class="reference">1</sup> b', "a b"),
    ("a<sup> </sup>b", "a b"),
])
def test_article_superscript(html, expected):
    assert parse_article(f"<main><p>{html}</p></main>")[1] == expected


@pytest.mark.parametrize(("html", "expected"), [
    ("old <del>gone</del> <s>price</s> <strike>x</strike> new", "old ~~gone~~ ~~price~~ ~~x~~ new"),
    ("old<del> gone </del>new", "old ~~gone~~ new"),
    ("<s>a <b>b</b></s>", "~~a **b**~~"),
    ("a<del></del> b", "a b"),
    ("literal ~~text~~ here", r"literal \~\~text\~\~ here"),
])
def test_article_struck_through_text(html, expected):
    assert parse_article(f"<main><p>{html}</p></main>")[1] == expected


@pytest.mark.parametrize(("html", "expected"), [
    ('<ul><li>a</li><li><img src="data:image/png;base64,AA"></li><li>b</li></ul>', "- a\n- b"),
    ('<blockquote><p><img src="data:image/png;base64,AA"></p></blockquote><p>b</p>', "b"),
])
def test_article_items_left_empty_by_dropped_images(html, expected):
    assert parse_article(f"<main>{html}</main>")[1] == expected


@pytest.mark.parametrize(("html", "expected"), [
    ("<button>Copy page<span>Copy</span></button><p>a <button>Share</button></p>", "a"),
    ("<h2><button>Section</button></h2><p>a</p>", "## Section\n\na"),
    ("<details><summary><span><button>More</button></span></summary><p>a</p></details>",
     "More\n\na"),
])
def test_article_buttons(html, expected):
    assert parse_article(f"<main>{html}</main>")[1] == expected


@pytest.mark.parametrize(("title", "heading", "expected"), [
    ("Quick Start – React", "Quick Start", ("Quick Start", "text")),
    ("Quick Start", "Quick <b>Start</b>", ("Quick Start", "text")),
    ("Quick Start | Docs - React", "Quick Start", ("Quick Start", "text")),
    ("Quick Starter", "Quick Start", ("Quick Starter", "# Quick Start\n\ntext")),
    ("React", "Quick Start", ("React", "# Quick Start\n\ntext")),
])
def test_article_title_is_not_repeated(tmp_path, title, heading, expected):
    html = f"<head><title>{title}</title></head><main><h1>{heading}</h1><p>text</p></main>"
    note, _ = extract({"kind": "url", "url": "https://example.org/a"},
                      Context(tmp_path, StubHTTP(html)))
    assert (note.title, render_blocks(note.blocks)) == expected


@pytest.mark.parametrize(("html", "expected"), [
    ('<ul><li><input type="checkbox" checked> done</li><li><input type="checkbox">todo</li></ul>',
     "- [x] done\n- [ ] todo"),
    ('<ul><li>\n<p><label><input type="checkbox" checked> <b>done</b></label></p></li></ul>',
     "- [x] **done**"),
    ('<ul><li>a<ul><li><input type="checkbox"> b</li></ul></li></ul>', "- a\n  \n  - [ ] b"),
    ('<ul><li><ul><li><input type="checkbox"> b</li></ul></li></ul>', "- - [ ] b"),
    ('<ul><li>pick <input type="checkbox"> one</li><li><input type="radio"> two</li></ul>',
     "- pick  one\n- two"),
    ('<p><input type="checkbox" checked> a</p>', "a"),
    ("<ul><li>[x] typed</li></ul>", r"- \[x\] typed"),
])
def test_article_task_lists(html, expected):
    assert parse_article(f"<main>{html}</main>")[1] == expected


@pytest.mark.parametrize(("meta", "title", "text"), [
    ('<meta name="description" content="Other"><meta property="og:title" content="A page">'
     + '<meta property="og:description" content="About it">', "A page", "About it\n\n"),
    ('<meta name="description" content="Other">', None, "Other\n\n"),
    ('<meta property="og:title" content=" "><meta property="og:description">', None, ""),
])
def test_page_without_text_uses_its_description(tmp_path, meta, title, text):
    url = "https://example.org/app"
    note, _ = extract({"kind": "url", "url": url}, Context(tmp_path, StubHTTP(
        f"<head>{meta}</head><body><div id='root'></div></body>")))
    assert note.title == (title or fallback_title(url))
    assert render_blocks(note.blocks) == f"{text}[Open article](<{url}>)"
    assert note.warnings == ["parse failed: no article content"]


def test_page_with_text_ignores_its_description(tmp_path):
    html = '<head><meta property="og:title" content="Other"></head><main><p>text</p></main>'
    note, _ = extract({"kind": "url", "url": "https://example.org/a"},
                      Context(tmp_path, StubHTTP(html)))
    assert note.title != "Other" and render_blocks(note.blocks) == "text"


@pytest.mark.parametrize(("html", "expected"), [
    (
        ('<p>The formula <math xmlns="http://www.w3.org/1998/Math/MathML">'
         '<semantics><mrow><mi>a</mi><mo>=</mo><mi>b</mi></mrow>'
         '<annotation encoding="application/x-tex">a=b</annotation>'
         '</semantics></math> holds.</p>'),
        "The formula `a=b` holds.",
    ),
    (
        ('<p>Energy <math xmlns="http://www.w3.org/1998/Math/MathML">'
         '<semantics><mrow><mi>E</mi><mo>=</mo><mi>m</mi><msup><mi>c</mi><mn>2</mn></msup></mrow>'
         '<annotation encoding="application/x-tex">E = mc^2</annotation>'
         '</semantics></math> is famous.</p>'),
        "Energy `E = mc^2` is famous.",
    ),
    (
        ('<p>The formula <math xmlns="http://www.w3.org/1998/Math/MathML">'
         '<mrow><mi>a</mi><mo>=</mo><mi>b</mi></mrow></math> holds.</p>'),
        "The formula a=b holds.",
    ),
    (
        ('<p>Given <span class="katex">'
         '<span class="katex-mathml"><math xmlns="http://www.w3.org/1998/Math/MathML">'
         '<semantics><mrow><mi>a</mi><mo>=</mo><mi>b</mi></mrow>'
         '<annotation encoding="application/x-tex">a=b</annotation>'
         '</semantics></math></span>'
         '<span class="katex-html" aria-hidden="true">'
         '<span class="base"><span class="strut" style="height:0.4306em;"></span>'
         '<span class="mord mathnormal">a</span><span class="mrel">=</span>'
         '<span class="mord mathnormal">b</span></span></span>'
         '</span>, we see.</p>'),
        "Given `a=b`, we see.",
    ),
    (
        ('<p>Padded <math><semantics><mrow><mi>a</mi><mo>=</mo><mi>b</mi></mrow>'
         '<annotation encoding="application/x-tex">\n  a = b\n</annotation>'
         '</semantics></math>.</p>'),
        "Padded `a = b`.",
    ),
    (
        ('<p>Empty <math><semantics><mrow><mi>a</mi><mo>=</mo><mi>b</mi></mrow>'
         '<annotation encoding="application/x-tex"></annotation>'
         '</semantics></math>.</p>'),
        "Empty a=b.",
    ),
    (
        ('<p>See <a href="/eq"><math><semantics><mrow><mi>a</mi><mo>=</mo><mi>b</mi></mrow>'
         '<annotation encoding="application/x-tex">a=b</annotation>'
         '</semantics></math></a>.</p>'),
        "See [a=b](<https://example.org/eq>).",
    ),
])
def test_article_math_formulas(html, expected):
    assert parse_article(f"<main>{html}</main>")[1] == expected


@pytest.mark.parametrize("html,expected", [
    ("<dl><dt>Term</dt><dd>Meaning</dd></dl>", "**Term**\n\nMeaning"),
    ("<dl><dt>a <em>b</em> <code>c</code></dt><dd>d</dd></dl>", "**a *b* `c`**\n\nd"),
    ("<dl><div><dt>One</dt><dt>Two</dt><dd>x</dd></div></dl>", "**One**\n\n**Two**\n\nx"),
    ("<dl><dt><p>Block</p></dt><dd>x</dd></dl>", "Block\n\nx"),
    ("<dl><dt> </dt><dd>x</dd></dl>", "x"),
    ("<dl><dt><b>Bold</b></dt><dd>x</dd></dl>", "**Bold**\n\nx"),
    ("<dl><dt><i><b>a</b></i> b</dt><dd>x</dd></dl>", "***a* b**\n\nx"),
    ("<dl><dt><a href='/f'><code>f()</code></a></dt><dd>x</dd></dl>",
     "**[f()](<https://example.org/f>)**\n\nx"),
    ("<dl><dt>\n  Term\n</dt><dd>x</dd></dl>", "**Term**\n\nx"),
])
def test_definition_lists(html, expected):
    assert parse_article(f"<main>{html}</main>")[1] == expected


AGES = "| Name | Age |\n| --- | --- |\n| Ann | 5 |"


@pytest.mark.parametrize(("table", "expected"), [
    ("<tr><th>Name</th><th>Age</th></tr><tr><td>Ann</td><td>5</td></tr>", AGES),
    ("""
      <colgroup><col><col></colgroup>
      <thead><tr><td>Name</td><td>Age</td></tr></thead>
      <tbody><tr><th scope="row"><p>Ann</p></th><td colspan="1">5</td></tr></tbody>
     """, AGES),
    ("<caption>Ages</caption><tr><th>Name</th><th>Age</th></tr><tr><td>Ann</td><td>5</td></tr>",
     "Ages\n\n" + AGES),
    ("<tr><th>Name</th><th>Age</th></tr><tr hidden><td>Bob</td></tr><tr><td>Ann</td><td>5</td></tr>",
     AGES),
    (("<tr><th>Type</th><th>Use</th></tr>"
     "<tr><td><code>str | None</code></td><td>a|b<br><a href='/c'>c</a></td></tr><tr><td></td><td>d</td></tr>"),
     ("| Type | Use |\n| --- | --- |\n"
     r"| `str \| None` | a\|b [c](<https://example.org/c>) |" "\n|  | d |")),
])
def test_article_simple_table(table, expected):
    html = f"<main><p>Before</p><table>{table}</table><p>After</p></main>"
    assert parse_article(html)[1] == f"Before\n\n{expected}\n\nAfter"


@pytest.mark.parametrize(("table", "expected"), [
    ("<table><tr><td>Menu</td><td>Story</td></tr><tr><td>a</td><td>b</td></tr></table>",
     "Menu\n\nStory\n\na\n\nb"),
    ("<table role='presentation'><tr><th>A</th></tr><tr><td>b</td></tr></table>", "A\n\nb"),
    ("<table><tr><th>A</th><th>B</th></tr></table>", "A\n\nB"),
    ("<table><tr><th>A</th><td>b</td></tr><tr><th>C</th><td>d</td></tr></table>", "A\n\nb\n\nC\n\nd"),
    ("<table><tr><th colspan='2'>A</th></tr><tr><td>b</td><td>c</td></tr></table>", "A\n\nb\n\nc"),
    ("<table><tr><th>A</th></tr><tr><td rowspan='2'>b</td></tr><tr><td>c</td></tr></table>",
     "A\n\nb\n\nc"),
    ("<table><tr><th>A</th><th>B</th></tr><tr><td>c</td></tr></table>", "A\n\nB\n\nc"),
    ("<table><thead><tr><th>A</th></tr><tr><th>B</th></tr></thead><tr><td>c</td></tr></table>",
     "A\n\nB\n\nc"),
    ("<table><tr><th>A</th></tr><tr><td><ul><li>b</li></ul></td></tr></table>", "A\n\n- b"),
    ("<table><tr><th>A</th></tr><tr><td><p>b</p><p>c</p></td></tr></table>", "A\n\nb\n\nc"),
])
def test_article_other_tables_stay_paragraphs(table, expected):
    assert parse_article(f"<main>{table}</main>")[1] == expected


def test_article_nested_tables():
    inner = "<table><tr><th>Name</th><th>Age</th></tr><tr><td>Ann</td><td>5</td></tr></table>"
    _, body = parse_article(
        f"<main><table><tr><th>A</th></tr><tr><td>{inner}</td></tr></table></main>")
    assert body == "A\n\n" + AGES
