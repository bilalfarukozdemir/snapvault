"""Regression tests for the Swift integration fixture validation harness."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "ios" / "SnapvaultCore" / "validate_manifests.py"


@pytest.fixture
def fixture_root(tmp_path):
    root = tmp_path / "real" / "fixtures"
    root.mkdir(parents=True)
    for index, kind in enumerate(("url", "text", "file")):
        identifier = f"{index:08x}"
        folder = root / f"20260101T123000Z-{identifier}"
        folder.mkdir()
        capture = {
            "schema_version": 1,
            "id": identifier,
            "created_at": "2026-01-01T12:30:00Z",
            "client": {"name": "Snapvault test", "version": "1.0", "platform": "ios"},
            "kind": kind,
            "files": [],
        }
        if kind == "url":
            capture["url"] = "https://example.com/"
        elif kind == "text":
            capture["text"] = "Hello"
        else:
            data = b"abc"
            (folder / "file.txt").write_bytes(data)
            capture["files"] = [{
                "name": "file.txt",
                "mime": "text/plain",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }]
        (folder / "capture.json").write_text(json.dumps(capture), encoding="utf-8")
        (folder / "READY").touch()
    # Simulate /var -> /private/var on macOS: a symlink in the trusted root's ancestors.
    alias = tmp_path / "alias"
    alias.symlink_to(root.parent, target_is_directory=True)
    return root, alias / root.name


def run_validator(root):
    return subprocess.run(
        [sys.executable, str(VALIDATOR), str(root)],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
        check=False,
    )


def test_validator_accepts_symlink_ancestor_of_trusted_root(fixture_root):
    _, alias = fixture_root
    result = run_validator(alias)
    assert result.returncode == 0, result.stderr
    assert "Validated 3 Swift manifests" in result.stdout


@pytest.mark.parametrize("entry", ["directory", "capture.json", "file.txt"])
def test_validator_still_refuses_symlink_inside_fixture_root(fixture_root, entry):
    root, alias = fixture_root
    folder = root / "20260101T123000Z-00000002"
    path = folder if entry == "directory" else folder / entry
    outside = root.parent / "outside"
    path.rename(outside)
    path.symlink_to(outside, target_is_directory=entry == "directory")

    result = run_validator(alias)
    assert result.returncode != 0
    assert "Missing or unsafe file:" in result.stderr
