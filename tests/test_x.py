import json
from pathlib import Path

import pytest

from snapvault.extractors import extract, x
from snapvault.models import Context
from snapvault.render import render_blocks

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "x_photos.json").read_text())


class Response:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class HTTP:
    def __init__(self, data):
        self.data = data

    def get(self, url, **kwargs):
        return Response(json.dumps(self.data))


def run(tmp_path, url="https://x.com/example/status/123", **changes):
    data = {"tweet": FIXTURE["tweet"] | changes}
    capture = {"kind": "url", "url": url}
    note, source = extract(capture, Context(tmp_path, HTTP(data)))
    assert (source, note.title, note.warnings) == ("x", "Post by Example author", [])
    return render_blocks(note.blocks)


PHOTOS = "[Image: Photo](<https://example.org/1.jpg>)\n\n[Image: A cat](<https://example.org/2.jpg>)"


def test_photos_follow_the_text(tmp_path):
    assert run(tmp_path) == "Sample post\n\n" + PHOTOS


def test_post_with_only_photos(tmp_path):
    assert run(tmp_path, text="") == PHOTOS


@pytest.mark.parametrize("media", [
    None, [], {}, {"photos": None}, {"photos": ["x", {}, {"url": 42}, {"url": ""}]},
])
def test_unexpected_media_is_ignored(tmp_path, media):
    assert run(tmp_path, media=media) == "Sample post"


@pytest.mark.parametrize("host", ["mobile.x.com", "mobile.twitter.com"])
def test_mobile_hosts(tmp_path, host):
    assert run(tmp_path, url=f"https://{host}/example/status/123") == "Sample post\n\n" + PHOTOS


@pytest.mark.parametrize("host", ["mobile.x.com.example.org", "notmobile.x.com"])
def test_look_alike_hosts_are_refused(host):
    assert not x.matches({"kind": "url", "url": f"https://{host}/example/status/123"})
