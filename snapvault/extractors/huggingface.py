import re
from urllib.parse import unquote, urlsplit

from snapvault.models import Note, fallback_title, fetch_warning
from snapvault.render import Link, Paragraph, Text

PRIORITY = 20
_HOSTS = {"huggingface.co", "www.huggingface.co"}
SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# Site sections that also live at two-segment paths, so they are not models.
RESERVED = {
    "api", "audio", "blog", "brand", "changelog", "chat", "collections", "contact",
    "datasets", "docs", "enterprise", "events", "inference", "join", "learn", "llm",
    "login", "logout", "marketplace", "models", "new", "organizations", "papers",
    "posts", "pricing", "privacy", "questions", "search", "security", "settings",
    "spaces", "support", "tasks", "terms", "training",
}


def model_id(url):
    """Return the model ID for a Hugging Face model URL, or None for other pages."""
    try:
        parts = urlsplit(url)
        if (
            parts.scheme not in {"http", "https"}
            or parts.hostname not in _HOSTS
            or parts.username is not None
            or parts.password is not None
            or parts.port not in {None, 443 if parts.scheme == "https" else 80}
        ):
            return None
    except ValueError:
        return None
    segments = [unquote(segment) for segment in parts.path.split("/") if segment]
    if len(segments) != 2:
        return None
    owner, name = segments
    if owner.lower() in RESERVED:
        return None
    if not SEGMENT.fullmatch(owner) or not SEGMENT.fullmatch(name):
        return None
    return f"{owner}/{name}"


def matches(capture):
    return capture["kind"] == "url" and model_id(capture["url"]) is not None


def text_field(data, key):
    value = data.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"Unexpected {key} type")
    return value.strip()[:200]


def license_name(data):
    tags = data.get("tags")
    if tags is None:
        return ""
    if not isinstance(tags, list):
        raise TypeError("Unexpected tags type")
    for tag in tags:
        if isinstance(tag, str) and tag.startswith("license:"):
            name = tag.split(":", 1)[1].strip()
            if name:
                return name[:100]
    return ""


def extract(capture, ctx):
    url = capture["url"]
    model = model_id(url)
    fallback = Note(fallback_title(url), [Paragraph([Link("Open on Hugging Face", url)])])
    try:
        fetched = ctx.get(f"https://huggingface.co/api/models/{model}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        fallback.warnings.append(fetch_warning(exc))
        return fallback
    try:
        data = fetched.json()
        if not isinstance(data, dict):
            raise TypeError("Invalid model payload")
        name = data.get("id") or data.get("modelId")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Missing model name")
        task = text_field(data, "pipeline_tag")
        library = text_field(data, "library_name")
        license_text = license_name(data)
        name = name.strip()[:200]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        fallback.warnings.append("parse failed: invalid model metadata")
        return fallback

    details = []
    if task:
        details.append(f"Task: {task}")
    if library:
        details.append(f"Library: {library}")
    if license_text:
        details.append(f"License: {license_text}")
    blocks = []
    if details:
        blocks.append(Paragraph([Text("\n".join(details))]))
    blocks.append(Paragraph([Link("Open on Hugging Face", url)]))
    metadata = {"model": name}
    if task:
        metadata["task"] = task
    if library:
        metadata["library"] = library
    if license_text:
        metadata["license"] = license_text
    return Note(name, blocks, metadata)
