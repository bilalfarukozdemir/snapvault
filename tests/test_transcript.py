import io
from email.message import Message
from types import SimpleNamespace
from xml.etree.ElementTree import ParseError

import pytest
import requests
import urllib3

from snapvault.extractors import youtube
from snapvault.models import MAX_BYTES, Context, FetchError
from snapvault.render import render_blocks
from snapvault.transcript import (
    choose,
    fetch_transcript,
    original_language,
    paragraphs,
    video_id,
)

ID = "jNQXAC9IVRw"
URL = f"https://www.youtube.com/watch?v={ID}"


def track(language, generated=False, snippets=()):
    return SimpleNamespace(language_code=language, is_generated=generated,
                           fetch=lambda: list(snippets))


def snippet(start, text):
    return SimpleNamespace(start=start, text=text)


@pytest.mark.parametrize(("url", "expected"), [
    (URL, ID), (f"https://youtu.be/{ID}?t=5", ID), (f"https://m.youtube.com/shorts/{ID}", ID),
    (f"https://www.youtube.com/live/{ID}", ID), ("https://www.youtube.com/@channel", None),
    ("https://www.youtube.com/watch?v=../../etc", None), ("https://youtu.be/", None),
])
def test_video_id(url, expected):
    assert video_id(url) == expected


def test_prefers_a_human_transcript_in_the_spoken_language():
    arabic, english, automatic = track("ar"), track("en-US"), track("en", generated=True)
    assert choose([arabic, english, automatic]) is english
    assert choose([arabic, automatic]) is automatic
    assert choose([arabic, english]) is arabic


def test_dubbed_video_uses_the_original_sound():
    human, dub, automatic = track("tr"), track("en", generated=True), track("tr", generated=True)
    assert choose([human, dub, automatic], lambda: "tr") is human
    assert choose([human, dub, automatic]) is human
    assert choose([dub, automatic], lambda: "tr-TR") is automatic
    assert choose([dub, automatic]) is dub
    assert choose([dub, automatic], lambda: "de") is dub


def test_original_language_comes_from_the_page(tmp_path):
    class Page:
        text = '{"audioTrackId":"en-US.10"},{"audioTrackId":"tr.4"}'

        def get(self, url, **kwargs):
            return SimpleNamespace(text=self.text, raise_for_status=lambda: None)

    assert original_language(ID, Context(tmp_path, Page())) == "tr"
    Page.text = '{"audioTrackId":"en.3"},{"audioTrackId":"es-419.4"}'
    assert original_language(ID, Context(tmp_path, Page())) == "es-419"
    Page.text = "no sound tracks"
    assert original_language(ID, Context(tmp_path, Page())) is None


def test_joins_snippets_into_minutes():
    assert paragraphs([snippet(1.5, "one\ntwo"), snippet(30, " "), snippet(59, "three"),
                       snippet(62, "four")]) == [(1, "one two three"), (62, "four")]


class HTTP:
    def get(self, url, **kwargs):
        return SimpleNamespace(text='{"title": "Zoo", "author_name": "jawed"}',
                               raise_for_status=lambda: None)


def test_note_links_each_part_to_the_video(tmp_path, monkeypatch):
    monkeypatch.setattr(youtube, "fetch_transcript",
                        lambda url, ctx: ("en", [(0, "Hello *there*"), (3725, "Bye")]))
    note = youtube.extract({"kind": "url", "url": URL}, Context(tmp_path, HTTP()))
    text = render_blocks(note.blocks)
    assert note.metadata == {"channel": "jawed", "transcript": "en"}
    assert "Channel: jawed" in text and "## Transcript" in text and "Hello \\*there\\*" in text
    assert "[1:02:05]" in text and f"watch?v={ID}&t=3725s" in text


def test_no_request_without_a_real_connection(tmp_path):
    assert fetch_transcript(URL, Context(tmp_path, HTTP())) is None


def test_package_answers_and_failures(tmp_path, monkeypatch):
    package = pytest.importorskip("youtube_transcript_api", reason="needs the youtube extra")
    ctx = Context(tmp_path, requests.Session(), resolver=lambda *args, **kwargs: [])
    tracks = [track("ar"), track("en", True, [snippet(0, "Hi")])]

    def refuse(self, video):
        raise package.YouTubeTranscriptApiException("blocked")

    monkeypatch.setattr(package.YouTubeTranscriptApi, "list", lambda self, video: tracks)
    assert fetch_transcript(URL, ctx) == ("en (automatic)", [(0, "Hi")])
    tracks[:] = []
    assert fetch_transcript(URL, ctx) is None
    monkeypatch.setattr(package.YouTubeTranscriptApi, "list", refuse)
    assert fetch_transcript(URL, ctx) is None


PUBLIC, PRIVATE = "142.250.187.110", "192.168.1.1"


def answer(body=b"", status=200, **headers):
    headers = {name.replace("_", "-"): value for name, value in headers.items()}
    message = Message()
    for name, value in headers.items():
        message[name] = value
    original = SimpleNamespace(msg=message, isclosed=lambda: False, close=lambda: None)
    response = requests.Response()
    response.status_code = status
    response.headers.update(headers)
    response.raw = urllib3.HTTPResponse(io.BytesIO(body), headers=headers, preload_content=False,
                                        original_response=original)
    return response


class Network:
    """Stands in for the sockets below requests and gives out the prepared answers in order."""

    def __init__(self, tmp_path, monkeypatch):
        self.package = pytest.importorskip("youtube_transcript_api", reason="needs the youtube extra")
        self.monkeypatch = monkeypatch
        self.answers, self.sent, self.addresses, self.now = [], [], [PUBLIC], 0
        self.ctx = Context(tmp_path, requests.Session(), clock=lambda: self.now,
                           resolver=lambda *args, **kwargs: [(0, 0, 0, "", (address, 443))
                                                             for address in self.addresses])

        def send(adapter, request, **kwargs):
            self.sent.append(SimpleNamespace(request=request, adapter=adapter, **kwargs))
            result = self.answers.pop(0)
            if isinstance(result, Exception):
                raise result
            result.url, result.request = request.url, request
            return result

        monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)

    def run(self, probe):
        """Call probe with the session that the package gets; return its result or error."""
        outcome = []

        class Api:
            def __init__(self, http_client):
                self.session = http_client

            def list(self, video):
                try:
                    outcome.append(probe(self.session))
                except OSError as exc:
                    outcome.append(exc)
                return [track("en", snippets=[snippet(0, "Hi")])]

        self.monkeypatch.setattr(self.package, "YouTubeTranscriptApi", Api)
        assert fetch_transcript(URL, self.ctx) == ("en", [(0, "Hi")])
        return outcome[0]


@pytest.fixture
def network(tmp_path, monkeypatch):
    return Network(tmp_path, monkeypatch)


@pytest.mark.parametrize("error", [ParseError, AttributeError, TypeError])
def test_no_package_error_loses_the_note(network, monkeypatch, error):
    def fail(self, video):
        raise error("unexpected")

    monkeypatch.setattr(network.package.YouTubeTranscriptApi, "list", fail)
    assert fetch_transcript(URL, network.ctx) is None


def test_an_interrupt_is_not_swallowed(network, monkeypatch):
    def interrupt(self, video):
        raise KeyboardInterrupt

    monkeypatch.setattr(network.package.YouTubeTranscriptApi, "list", interrupt)
    with pytest.raises(KeyboardInterrupt):
        fetch_transcript(URL, network.ctx)


@pytest.mark.parametrize(("body", "expected"), [
    (b'<transcript><text start="0" dur="1">Hi</text></transcript>', ("en", [(0, "Hi")])),
    (b"", None), (b"<html><p>Sorry", None),
])
def test_package_connects_only_to_the_checked_address(network, body, expected):
    captions = (b'{"playabilityStatus": {"status": "OK"}, "captions": '
                b'{"playerCaptionsTracklistRenderer": {"captionTracks": [{"languageCode": "en", '
                b'"baseUrl": "https://www.youtube.com/api/timedtext?v=1", '
                b'"name": {"runs": [{"text": "English"}]}}]}}}')
    network.answers = [answer(b'"INNERTUBE_API_KEY": "key"'), answer(captions), answer(body)]
    assert fetch_transcript(URL, network.ctx) == expected
    assert [call.request.method for call in network.sent] == ["GET", "POST", "GET"]
    for call in network.sent:
        assert call.request.url.startswith(f"https://{PUBLIC}/")
        assert call.request.headers["Host"] == "www.youtube.com"
        assert call.adapter.hostname == "www.youtube.com"
        assert call.timeout == (5, 10) and not call.proxies and call.verify is True


REFUSED = ["http://www.youtube.com/", "https://example.com/", "https://youtube.com.example.com/",
           "https://notyoutube.com/", "https://127.0.0.1/", "https://me:pw@www.youtube.com/"]


@pytest.mark.parametrize("url", REFUSED)
def test_session_refuses_other_places(network, url):
    network.answers = [answer()]
    assert isinstance(network.run(lambda session: session.get(url)), FetchError)
    assert network.sent == []


@pytest.mark.parametrize("url", REFUSED)
def test_session_refuses_redirects_to_other_places(network, url):
    network.answers = [answer(status=302, Location=url), answer()]
    assert isinstance(network.run(lambda session: session.get(URL)), FetchError)
    assert len(network.sent) == 1


def test_session_checks_the_address_of_every_request(network):
    network.addresses = [PUBLIC, PRIVATE]
    network.answers = [answer()]
    assert isinstance(network.run(lambda session: session.get(URL)), FetchError)
    assert network.sent == []

    def rebind(session):
        network.addresses = [PUBLIC]
        network.answers = [answer(), answer()]
        session.get(URL)
        network.addresses = [PRIVATE]
        session.get(URL)

    assert isinstance(network.run(rebind), FetchError)
    assert len(network.sent) == 1


def test_session_keeps_cookies_and_the_real_address(network):
    network.answers = [
        answer(status=302, Location="https://m.youtube.com/b",
               Set_Cookie="a=1; Domain=.youtube.com; Path=/"), answer(b"ok")]
    response = network.run(lambda session: session.get("https://youtube.com/a"))
    assert response.url == "https://m.youtube.com/b" and response.text == "ok"
    assert response.history[0].url == "https://youtube.com/a"
    second = network.sent[1].request
    assert second.headers["Cookie"] == "a=1" and second.headers["Host"] == "m.youtube.com"
    assert second.url == f"https://{PUBLIC}/b"


def test_session_tries_the_next_address(network):
    network.addresses = ["2a00:1450:4017::200e", PUBLIC]
    network.answers = [requests.ConnectionError("unreachable"), answer(b"ok")]
    assert network.run(lambda session: session.get("https://youtube.com/a")).text == "ok"
    assert [call.request.url for call in network.sent] == [
        "https://[2a00:1450:4017::200e]/a", f"https://{PUBLIC}/a"]


@pytest.mark.parametrize("headers", [{}, {"Content_Length": str(MAX_BYTES + 1)}])
def test_session_limits_the_size(network, headers):
    network.answers = [answer(b"x" * (MAX_BYTES + 1), **headers)]
    assert isinstance(network.run(lambda session: session.get(URL)), FetchError)


def test_session_stops_when_the_time_is_up(network):
    def late(session):
        network.now = 26
        session.get(URL)
        network.now = 31
        session.get(URL)

    network.answers = [answer(), answer()]
    assert isinstance(network.run(late), FetchError)
    assert [call.timeout for call in network.sent] == [(4, 4)]
