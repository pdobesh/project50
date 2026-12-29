"""rl_common.evidence_store: evidence is found by its ID and checked against it (PLAN.md, decision P4)."""

import hashlib
import json

import pytest

from rl_common import evidence_store as store
from rl_common.evidence import prepare

CASE_KEY = "cases/c001/node_disk.txt"
RAW = "Filesystem  Use%\r\n/dev/root  91%\r\ncontact ops@example.com\n"


def getter(objects):
    return lambda key: objects.get(key)


def test_dev_evidence_is_the_prepared_case_text():
    evidence_id = prepare(RAW).evidence_id
    items = store.locate("dev", [evidence_id], {evidence_id: CASE_KEY})
    texts = store.read("dev", items, getter({CASE_KEY: RAW.encode()}))
    assert texts == [prepare(RAW).text] and "[REDACTED:email]" in texts[0]


def test_live_evidence_is_the_stored_text():
    body = b"stored text"
    evidence_id = hashlib.sha256(body).hexdigest()
    items = store.locate("live", [evidence_id], {})
    assert items == [{"id": evidence_id, "key": f"live/{evidence_id}.txt"}]
    assert store.read("live", items, getter({items[0]["key"]: body})) == ["stored text"]


@pytest.mark.parametrize(
    ("origin", "items", "objects", "reason"),
    [
        ("live", [{"id": "a" * 64, "key": f"live/{'a' * 64}.txt"}], {}, "not found"),
        ("live", [{"id": "a" * 64, "key": f"live/{'a' * 64}.txt"}], {f"live/{'a' * 64}.txt": b"x"}, "does not match"),
        ("live", [{"id": "a" * 64, "key": CASE_KEY}], {}, "not allowed"),
        ("dev", [{"id": "a" * 64, "key": f"live/{'a' * 64}.txt"}], {}, "not allowed"),
        ("dev", [{"id": "a" * 64, "key": CASE_KEY}], {CASE_KEY: b"\xff"}, "not UTF-8"),
        ("dev", [{"id": "a" * 64, "key": CASE_KEY}], {CASE_KEY: b"x" * (store.MAX_BYTES + 1)}, "larger than"),
        ("dev", [{"id": "A" * 64, "key": CASE_KEY}], {}, "no valid ID"),
        ("prod", [], {}, "unknown origin"),
    ],
)
def test_problems_raise_with_a_reason(origin, items, objects, reason):
    with pytest.raises(store.EvidenceError, match=reason):
        store.read(origin, items, getter(objects))


def test_an_unknown_dev_id_is_refused():
    with pytest.raises(store.EvidenceError, match="no case file"):
        store.locate("dev", ["a" * 64], {})


def test_the_index_file_is_checked(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"a" * 64: CASE_KEY}))
    assert store.load_index(good) == {"a" * 64: CASE_KEY}
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"a" * 64: "live/x.txt"}))
    with pytest.raises(ValueError):
        store.load_index(bad)


def test_index_entries_keep_the_first_key_of_a_duplicate():
    index = store.index_entries({"cases/c002/node_disk.txt": "same", CASE_KEY: "same"})
    assert index == {prepare("same").evidence_id: CASE_KEY}
