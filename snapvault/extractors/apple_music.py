import re
from urllib.parse import parse_qs, urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 10
ALBUM = re.compile(r"/([a-zA-Z]{2})/album/(?:[^/]+/)?([1-9][0-9]*)/?")


def album_info(url):
    """Return the storefront and album ID for an Apple Music album URL, or None."""
    try:
        parts = urlsplit(url)
        if (
            parts.scheme not in {"http", "https"}
            or parts.hostname != "music.apple.com"
            or parts.username is not None
            or parts.password is not None
            or parts.port not in {None, 443 if parts.scheme == "https" else 80}
        ):
            return None
    except ValueError:
        return None
    # A link to one song in an album carries its own ID in the query string.
    if "i" in parse_qs(parts.query):
        return None
    match = ALBUM.fullmatch(parts.path)
    return (match[1].lower(), match[2]) if match else None


def matches(capture):
    return capture["kind"] == "url" and album_info(capture["url"]) is not None


def release_day(value):
    """Return the date part of an ISO release timestamp, or an empty string."""
    if not isinstance(value, str):
        return ""
    day = value.strip()[:10]
    return day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else ""


def extract(capture, ctx):
    url = capture["url"]
    country, album_id = album_info(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open in Apple Music", url)])])
    try:
        fetched = ctx.get("https://itunes.apple.com/lookup", params={"id": album_id, "country": country})
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        payload = fetched.json()
        if not isinstance(payload, dict):
            raise TypeError("Invalid album payload")
        count = payload.get("resultCount")
        results = payload.get("results")
        if type(count) is not int or count != 1 or not isinstance(results, list) or len(results) != 1:
            raise ValueError("Album not found")
        album = results[0]
        if not isinstance(album, dict):
            raise TypeError("Invalid album entry")
        if album.get("trackId") is not None and str(album["trackId"]) != album_id:
            raise ValueError("Unexpected album ID")

        name = album.get("collectionName") or album.get("trackName")
        artist = album.get("artistName")
        genre = album.get("primaryGenreName")
        released = release_day(album.get("releaseDate"))
        tracks = album.get("trackCount")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Missing album name")
        if not isinstance(artist, str) or not artist.strip():
            raise ValueError("Missing artist")
        if not isinstance(genre, str) or not genre.strip():
            raise ValueError("Missing genre")
        if not released:
            raise ValueError("Missing release date")
        if type(tracks) is not int or tracks <= 0:
            raise ValueError("Missing track count")
        name, artist, genre = name.strip(), artist.strip(), genre.strip()

        details = (
            f"Artist: {artist}\nGenre: {genre}\nReleased: {released}\nTracks: {tracks}"
        )
        body = [
            Paragraph([Text(details)]),
            Paragraph([Link("Open in Apple Music", url)]),
        ]
        metadata = {"artist": artist, "genre": genre, "released": released, "tracks": tracks}
        return Note(name, body, metadata)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid album metadata")
        return fallback
