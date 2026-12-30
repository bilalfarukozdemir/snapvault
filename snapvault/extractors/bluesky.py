import re
from urllib.parse import unquote, urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Image, Link, Paragraph, Text

PRIORITY = 10
# The profile is a handle such as example.org, or an ID such as did:plc:abc.
POST = re.compile(r"/profile/([A-Za-z0-9.:_-]+)/post/([A-Za-z0-9]+)/?")


def post_uri(url):
    parts = urlsplit(url)
    match = POST.fullmatch(unquote(parts.path)) if parts.hostname == "bsky.app" else None
    return f"at://{match[1]}/app.bsky.feed.post/{match[2]}" if match else None


def matches(capture):
    return capture["kind"] == "url" and post_uri(capture["url"]) is not None


def extract(capture, ctx):
    url = capture["url"]
    fallback = Note(fallback_title(url), [Paragraph([Link("Open post", url)])])
    try:
        fetched = ctx.get("https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread",
                          params={"uri": post_uri(url), "depth": 0, "parentHeight": 0})
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        # A deleted or blocked post has no "post".
        post = fetched.json()["thread"]["post"]
        handle, text = post["author"]["handle"], post["record"]["text"]
        # The display name is optional and can be empty.
        name = post["author"].get("displayName") or handle
        if not all(isinstance(value, str) for value in (handle, name, text)) or not handle.strip():
            raise TypeError("unexpected field types")
        embed = post.get("embed")
        images = []
        if isinstance(embed, dict) and isinstance(embed.get("images"), list):
            for item in embed["images"]:
                if not isinstance(item, dict):
                    continue
                source = item.get("fullsize")
                if not isinstance(source, str) or not source.strip():
                    continue
                alt = item.get("alt")
                images.append(Image(source, alt if isinstance(alt, str) and alt else "Photo"))
        # A post that is only a photo has an empty text.
        blocks = [Paragraph([Text(text)])] if text.strip() else []
        blocks.extend(Paragraph([image]) for image in images)
        if not blocks:
            blocks = [Paragraph([Link("Open post", url)])]
        return Note(f"Post by {name.strip() or handle}", blocks, {"author": handle})
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid post metadata")
        return fallback
