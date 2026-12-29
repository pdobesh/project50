"""Find and read the evidence a change request cites (PLAN.md, decision P4).

An evidence ID is the SHA-256 of the exact text a tool returned, so the ID itself binds the bytes:

  live  the live tool stores what it returned as live/<id>.txt. The body must hash to the ID.
  dev   the cases tool returns prepare(case file). The case file is cases/c<NNN>/<profile>.txt and
        case_index.json, built from cases/ by tools/build_case_index.py and packed into the zip,
        maps each ID to its key. prepare() of the body must give the ID again.

locate() turns IDs into {"id", "key"} items (the workflow's Validate does it once and keeps the
keys in the record); read() reads the items and checks every ID again (Validate, CompareHash,
tools/approve.py). A problem raises EvidenceError with a short reason that names no secret; the
callers turn it into a refusal. Reading goes through a callable get(key) -> bytes | None, so this
module needs no AWS client: None means the object is missing or not readable.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

from rl_common.evidence import PROFILES, prepare

INDEX_PATH = Path(__file__).resolve().with_name("case_index.json")
MAX_BYTES = 64 * 1024
CASE_KEY = re.compile(rf"cases/c[0-9]{{3}}/({'|'.join(PROFILES)})\.txt")
ID = re.compile(r"[0-9a-f]{64}")


class EvidenceError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def live_key(evidence_id: str) -> str:
    return f"live/{evidence_id}.txt"


def locate(origin: str, ids: list[str], index: dict[str, str]) -> list[dict]:
    items = []
    for evidence_id in ids:
        if origin == "live":
            key = live_key(evidence_id)
        elif origin == "dev":
            key = index.get(evidence_id)
            if key is None:
                raise EvidenceError(f"evidence {evidence_id[:12]}: no case file has this ID")
        else:
            raise EvidenceError(f"unknown origin {origin!r}")
        items.append({"id": evidence_id, "key": key})
    return items


def read(origin: str, items: list[dict], get: Callable[[str], bytes | None]) -> list[str]:
    """The text of every item, in order. Raises EvidenceError."""
    if origin not in ("live", "dev"):
        raise EvidenceError(f"unknown origin {origin!r}")
    texts = []
    for item in items:
        evidence_id, key = item.get("id"), item.get("key")
        if not isinstance(evidence_id, str) or not ID.fullmatch(evidence_id):
            raise EvidenceError("an evidence item has no valid ID")
        expected = live_key(evidence_id) if origin == "live" else None
        if (origin == "live" and key != expected) or (origin == "dev" and not (isinstance(key, str) and CASE_KEY.fullmatch(key))):
            raise EvidenceError(f"evidence {evidence_id[:12]}: key {key!r} is not allowed for origin {origin}")
        body = get(key)
        if body is None:
            raise EvidenceError(f"evidence {evidence_id[:12]}: not found")
        if len(body) > MAX_BYTES:
            raise EvidenceError(f"evidence {evidence_id[:12]}: larger than {MAX_BYTES} bytes")
        try:
            decoded = body.decode("utf-8")
        except UnicodeDecodeError:
            raise EvidenceError(f"evidence {evidence_id[:12]}: not UTF-8") from None
        if origin == "live":
            if hashlib.sha256(body).hexdigest() != evidence_id:
                raise EvidenceError(f"evidence {evidence_id[:12]}: the stored text does not match its ID")
            texts.append(decoded)
        else:
            prepared = prepare(decoded)
            if prepared.evidence_id != evidence_id:
                raise EvidenceError(f"evidence {evidence_id[:12]}: the case file no longer gives this ID")
            texts.append(prepared.text)
    return texts


def load_index(path: Path = INDEX_PATH) -> dict[str, str]:
    """ID -> case key, from the case_index.json packed next to this module."""
    loaded = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(loaded, dict) or not all(
        isinstance(k, str) and ID.fullmatch(k) and isinstance(v, str) and CASE_KEY.fullmatch(v) for k, v in loaded.items()
    ):
        raise ValueError(f"{Path(path).name} is not a map of evidence ID -> case key")
    return loaded


def index_entries(case_texts: dict[str, str]) -> dict[str, str]:
    """ID -> key for {key: raw case text}. Two keys with one ID keep the first in key order."""
    index: dict[str, str] = {}
    for key in sorted(case_texts):
        if not CASE_KEY.fullmatch(key):
            raise ValueError(f"{key} is not a case key")
        index.setdefault(prepare(case_texts[key]).evidence_id, key)
    return dict(sorted(index.items()))
