import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = Draft202012Validator(json.loads((ROOT / "spec" / "delivery.schema.json").read_text()))


def example():
    section = (ROOT / "SPEC.md").read_text().split("## Delivery receipts", 1)[1]
    return json.loads(re.search(r"```json\n(.*?)```", section, re.DOTALL)[1])


def test_spec_example_is_a_valid_receipt():
    VALIDATOR.validate(example())


@pytest.mark.parametrize("change", [
    {"schema_version": 2},
    {"id": "A1B2C3D4"},
    {"delivered_at": "2026-01-01 13:00"},
    {"consumer": ""},
    {"consumer": " "},
])
def test_malformed_receipts_are_rejected(change):
    assert not VALIDATOR.is_valid(example() | change)
