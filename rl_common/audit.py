"""Audit records with a hash chain (PLAN.md, decision U3; the brief's SHOULD item).

One object per state: audit/<start date>/<proposal id>/<seq>-<state>.json in the audit bucket. Each
body is canonical JSON (sorted keys, no spaces, UTF-8) and one line end, and carries prev_sha256, the
SHA-256 of the previous body of the same proposal (64 zeros for the first). The outcome record also
carries count, the number of records of the proposal. The chain state {"seq", "prev_sha256"} travels
in the workflow variable $chain, so each record function knows its place without a read.

verify() checks a downloaded set: consecutive seq from 0, each prev_sha256 the hash of the body before,
one proposal ID, and count on the last record equal to the number of records.
"""

from __future__ import annotations

import hashlib
import json
import re

ZERO = "0" * 64
STATES = ("received", "decision", "for-human", "dry-run", "execute", "verify", "outcome")
_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_HEX = re.compile(r"[0-9a-f]{64}")


def start() -> dict:
    return {"seq": 0, "prev_sha256": ZERO}


def check_chain(chain: object) -> dict:
    if (
        not isinstance(chain, dict)
        or set(chain) != {"seq", "prev_sha256"}
        or not isinstance(chain["seq"], int)
        or isinstance(chain["seq"], bool)
        or not 0 <= chain["seq"] < 1000
        or not isinstance(chain["prev_sha256"], str)
        or not _HEX.fullmatch(chain["prev_sha256"])
    ):
        raise ValueError("not a chain state")
    return chain


def safe_id(proposal_id: object) -> str:
    """The proposal ID if it is safe in a key, else a stand-in derived from it."""
    if isinstance(proposal_id, str) and _ID.fullmatch(proposal_id):
        return proposal_id
    return "invalid-" + hashlib.sha256(str(proposal_id).encode("utf-8")).hexdigest()[:16]


def entry(chain: dict, record: dict, state: str, data: object, now: str, final: bool = False) -> tuple[str, bytes]:
    """(key, body) of the next record."""
    chain = check_chain(chain)
    if state not in STATES:
        raise ValueError(f"unknown audit state {state!r}")
    proposal_id = safe_id(record.get("proposal_id"))
    started = str(record.get("started_at", ""))[:10]
    date = started if _DATE.fullmatch(started) else now[:10]
    document = {
        "proposal_id": proposal_id,
        "execution_arn": record.get("execution_arn"),
        "origin": record.get("origin"),
        "seq": chain["seq"],
        "state": state,
        "time": now,
        "data": data,
        "prev_sha256": chain["prev_sha256"],
    }
    if final:
        document["count"] = chain["seq"] + 1
    key = f"audit/{date}/{proposal_id}/{chain['seq']:03d}-{state}.json"
    return key, canonical(document)


def after(chain: dict, body: bytes) -> dict:
    """The chain state after a stored body."""
    return {"seq": check_chain(chain)["seq"] + 1, "prev_sha256": hashlib.sha256(body).hexdigest()}


def canonical(document: object) -> bytes:
    return (json.dumps(document, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def verify(bodies: list[bytes]) -> list[str]:
    """Problems of one proposal's records, given in key order. Empty means the chain holds."""
    found = []
    previous = ZERO
    ids = set()
    documents = []
    for position, body in enumerate(bodies):
        try:
            document = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            found.append(f"record {position}: not JSON")
            previous = hashlib.sha256(body).hexdigest()
            continue
        documents.append(document)
        ids.add(document.get("proposal_id"))
        if document.get("seq") != position:
            found.append(f"record {position}: seq {document.get('seq')}")
        if document.get("prev_sha256") != previous:
            found.append(f"record {position}: prev_sha256 does not match the record before")
        if canonical(document) != body:
            found.append(f"record {position}: not in canonical form")
        previous = hashlib.sha256(body).hexdigest()
    if len(ids) > 1:
        found.append("records of more than one proposal")
    if documents and documents[-1].get("count") != len(bodies):
        found.append(f"the last record must carry count {len(bodies)}")
    return found
