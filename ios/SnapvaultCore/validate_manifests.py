"""Check actual Swift-generated capture manifests against the shared protocol schema."""

import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from snapvault.processor import validate

schema = Path(__file__).resolve().parents[2] / "spec" / "capture.schema.json"
validator = Draft202012Validator(json.loads(schema.read_text()), format_checker=FormatChecker())
# macOS may return a temporary directory under /var (a symlink to /private/var).
# Resolve only the trusted fixture root; the processor still refuses symlinks
# inside captures, including capture directories, manifests and attachments.
root = Path(sys.argv[1]).resolve(strict=True)
files = list(root.glob("*/capture.json"))
kinds = set()
for file in files:
    capture = validate(file.parent, maximum=25_000_000)
    validator.validate(capture)
    kinds.add(capture["kind"])
    expected = capture["created_at"].replace("-", "").replace(":", "") + "-" + capture["id"]
    assert file.parent.name == expected
assert kinds == {"url", "text", "file"}, f"Expected all capture kinds, got {kinds}"
print(f"Validated {len(files)} Swift manifests against capture.schema.json and the Python processor.")
