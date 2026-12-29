"""rl_common.audit: keys, canonical bodies and the hash chain (PLAN.md, decision U3)."""

import json

import pytest

from rl_common import audit

RECORD = {"proposal_id": "live-" + "a" * 32, "execution_arn": "arn", "origin": "live", "started_at": "2026-12-16T10:00:00.000Z"}


def chain_of(states):
    chain, keys, bodies = audit.start(), [], []
    for i, state in enumerate(states):
        key, body = audit.entry(chain, RECORD, state, {"n": i}, "2026-12-16T10:00:01.000Z", final=i == len(states) - 1)
        keys.append(key)
        bodies.append(body)
        chain = audit.after(chain, body)
    return keys, bodies


def test_a_chain_verifies():
    keys, bodies = chain_of(["received", "decision", "dry-run", "outcome"])
    assert keys[0] == f"audit/2026-12-16/{RECORD['proposal_id']}/000-received.json"
    assert keys[-1].endswith("003-outcome.json")
    assert audit.verify(bodies) == []
    assert json.loads(bodies[-1])["count"] == 4 and json.loads(bodies[0])["prev_sha256"] == audit.ZERO


def test_a_changed_dropped_or_reordered_record_is_found():
    _, bodies = chain_of(["received", "decision", "dry-run", "outcome"])
    changed = bodies[:1] + [bodies[1].replace(b'"n":1', b'"n":9')] + bodies[2:]
    assert audit.verify(changed)
    assert audit.verify(bodies[:1] + bodies[2:])
    assert audit.verify([bodies[1], bodies[0]] + bodies[2:])
    assert audit.verify(bodies[:-1])  # no count on the last one


def test_bad_chain_states_and_states_are_refused():
    with pytest.raises(ValueError):
        audit.entry({"seq": True, "prev_sha256": audit.ZERO}, RECORD, "received", {}, "t")
    with pytest.raises(ValueError):
        audit.entry(audit.start(), RECORD, "apply-patch", {}, "t")


def test_an_unsafe_proposal_id_gets_a_stand_in():
    assert audit.safe_id("../../etc") .startswith("invalid-")
    key, _ = audit.entry(audit.start(), {**RECORD, "proposal_id": "a/b"}, "outcome", {}, "2026-12-16T00:00:00Z")
    assert "/a/b/" not in key and key.count("/") == 3


def test_the_body_is_canonical_utf8():
    _, body = audit.entry(audit.start(), RECORD, "received", {"text": "žluťoučký"}, "t")
    assert body.endswith(b"\n") and "žluťoučký".encode() in body and b": " not in body
