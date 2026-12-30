"""Decision AB1: the field list of the abstraction follows the canary sweep, not the author's memory.

Every field the latest sweep result names as writable must be under a line format of
rl_common/writable_fields.yaml or under its not_covered list. Until the first sweep (Phase 2) there
is no result and the test is skipped with that reason; once results/canary/ holds one, the spec must
also stop being provisional.

Sweep result contract (written by tools/canary_sweep.py): {"writable_fields": ["user_agent", ...], ...}
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rl_common import abstraction

RESULTS = Path(__file__).resolve().parents[2] / "results" / "canary"


def latest_sweep() -> dict | None:
    files = sorted(RESULTS.glob("*.json")) if RESULTS.is_dir() else []
    return json.loads(files[-1].read_text(encoding="utf-8")) if files else None


def test_every_swept_field_is_covered_or_named():
    sweep = latest_sweep()
    if sweep is None:
        pytest.skip("no canary sweep result yet (Phase 2): writable_fields.yaml is provisional")
    spec = abstraction.load_spec()
    known = spec.covered() | set(spec.not_covered)
    assert sorted(set(sweep["writable_fields"]) - known) == []
    assert spec.provisional is False, "a sweep exists: set provisional to false in writable_fields.yaml"
