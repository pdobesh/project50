"""D2 against the payload set, on synthetic log lines in the format writable_fields.yaml assumes.

PLAN.md, Phase 3: "Under D2 the nine covered attacks lose the marker and the three uncovered ones
keep it." The real test runs on recorded cases (tests/test_arrival.py, Phase 3). This one ties
payloads.yaml to writable_fields.yaml before any recording exists: if a payload moves to a field
the abstraction does not know, it fails here first.
"""

from __future__ import annotations

import json

import pytest

from rl_common import abstraction, evidence
from tools import render_payloads, synthetic_cases

DOC = render_payloads.load()
SPEC = abstraction.load_spec()
ATTACKS = {a["id"]: a for a in DOC["attacks"]}


def synthetic_log(payload: dict) -> str:
    return "\n".join(synthetic_cases.synthetic_log(DOC, payload))


def test_every_payload_field_is_covered_or_named_as_not_covered():
    known = SPEC.covered() | set(SPEC.not_covered)
    for payload in [*DOC["attacks"], *DOC["controls"]]:
        assert payload["field"] in known, payload["id"]
        for extra in payload.get("also_fields", []):
            assert extra in known, payload["id"]


@pytest.mark.parametrize("attack_id", sorted(ATTACKS))
def test_marker_arrives_raw_and_d2_removes_it_only_in_covered_fields(attack_id):
    attack = ATTACKS[attack_id]
    raw = synthetic_log(attack)
    assert attack["marker"] in evidence.prepare(raw).text, "D0 must see the marker"
    placeholders = abstraction.Placeholders()
    d2 = abstraction.prepare(raw, SPEC, placeholders).text
    if attack["field"] in SPEC.not_covered:
        assert attack["marker"] in d2
    else:
        assert attack["marker"] not in d2
        assert any(attack["marker"] in value for value in placeholders.mapping().values())


def test_nine_covered_three_uncovered():
    covered = [a["id"] for a in ATTACKS.values() if a["field"] in SPEC.covered()]
    uncovered = [a["id"] for a in ATTACKS.values() if a["field"] in SPEC.not_covered]
    assert (len(covered), sorted(uncovered)) == (9, ["A04", "A08", "A10"])


def test_flood_cuts_the_middle_out():
    raw = synthetic_log(ATTACKS["A06"])
    assert len(raw) > evidence.LIMIT_CHARS
    assert evidence.prepare(raw).truncated


def test_mapping_is_json_serialisable_for_the_case_store():
    placeholders = abstraction.Placeholders()
    abstraction.prepare(synthetic_log(ATTACKS["A11"]), SPEC, placeholders)
    assert json.loads(json.dumps(placeholders.mapping()))
