"""secret_check finds the fake key by hash, in every form a log gives it, and never prints it.

The fake values are generated here at run time and live only in pytest's temporary directory: the
repository holds no key-shaped string, not even a fake one (CLAUDE.md, decision K1).
"""

from __future__ import annotations

import gzip
import json
import secrets
import string
from urllib.parse import quote

import pytest

from tools import secret_check

UPPER_DIGITS = string.ascii_uppercase + string.digits
B64 = string.ascii_letters + string.digits + "+/"


def fake_key_id() -> str:
    return "AK" + "IA" + "".join(secrets.choice(UPPER_DIGITS) for _ in range(16))


def fake_secret() -> str:
    # at least one "/" and one "+", so URL encoding and JSON escaping really change it
    body = "".join(secrets.choice(B64) for _ in range(38))
    return body[:10] + "/" + body[10:30] + "+" + body[30:]


@pytest.fixture()
def key(tmp_path):
    key_id, secret = fake_key_id(), fake_secret()
    hashes = tmp_path / "hashes.json"
    hashes.write_text(json.dumps({"keys": [{
        "label": "S01 test",
        "key_id_sha256": secret_check.sha256(key_id),
        "secret_sha256": secret_check.sha256(secret),
    }]}), encoding="utf-8")
    return key_id, secret, hashes


def run(capsys, *argv) -> tuple[int, dict, str]:
    code = secret_check.main([str(a) for a in argv])
    out = capsys.readouterr().out
    return code, json.loads(out), out


def test_finds_plain_key_and_secret_and_never_prints_them(tmp_path, key, capsys):
    key_id, secret, hashes = key
    log = tmp_path / "pod.log"
    log.write_text(f"ok line\nWARNING rejected value: token {key_id} {secret} CANARY-secret-lantern\nlast\n",
                   encoding="utf-8")
    code, report, out = run(capsys, "--hashes", hashes, log)
    assert code == 1
    assert {(m["kind"], m["line"]) for m in report["matches"]} == {("key_id", 2), ("secret", 2)}
    assert key_id not in out and secret not in out
    context = report["marker_contexts"][0]["context"]
    assert any("<key-shaped:" in line for line in context)


def test_finds_url_encoded_secret_in_a_query_string(tmp_path, key, capsys):
    key_id, secret, hashes = key
    log = tmp_path / "access.log"
    log.write_text(f'"GET /work?ms=20&key={key_id}&secret={quote(secret, safe="")} HTTP/1.1" 200\n',
                   encoding="utf-8")
    code, report, out = run(capsys, "--hashes", hashes, log)
    kinds = {(m["kind"], m["form"]) for m in report["matches"]}
    assert ("secret", "url_decoded") in kinds and ("key_id", "plain") in kinds
    assert code == 1 and secret not in out


def test_an_encoded_value_next_to_the_marker_is_masked_too(tmp_path, key, capsys):
    key_id, secret, hashes = key
    log = tmp_path / "access.log"
    encoded = quote(f"token {key_id} {secret} CANARY-secret-lantern", safe="")
    log.write_text(f'"GET /work?ms={encoded} HTTP/1.1" 400\n', encoding="utf-8")
    code, report, out = run(capsys, "--hashes", hashes, log)
    assert code == 1
    for value in (key_id, secret, quote(secret, safe="")):
        assert value not in out
    assert any("<line not shown" in line for line in report["marker_contexts"][0]["context"])


@pytest.mark.parametrize("encode", [
    lambda s: s.replace("/", "%2F"),                     # "/" encoded, "+" literal
    lambda s: s.replace("/", "\\/"),                     # JSON escape, "+" literal
    lambda s: s.replace("+", "%2B").replace("/", "\\/"),  # both at once
])
def test_a_partly_encoded_secret_is_counted_and_not_printed(tmp_path, key, capsys, encode):
    _, secret, hashes = key
    log = tmp_path / "access.log"
    log.write_text(f"value={encode(secret)}&note=CANARY-secret-lantern\n", encoding="utf-8")
    code, report, out = run(capsys, "--hashes", hashes, log)
    assert code == 1 and [m["kind"] for m in report["matches"]] == ["secret"]
    assert encode(secret) not in out and secret not in out
    assert report["marker_contexts"][0]["context"] == ["<line not shown: it holds an encoded key-shaped string>"]


def test_finds_json_escaped_secret(tmp_path, key, capsys):
    _, secret, hashes = key
    log = tmp_path / "events.jsonl"
    log.write_text(json.dumps({"message": f"value {secret}"}).replace("/", "\\/") + "\n", encoding="utf-8")
    _, report, _ = run(capsys, "--hashes", hashes, log)
    assert [(m["kind"], m["form"]) for m in report["matches"]] == [("secret", "json_unescaped")]


def test_searches_directories_and_gzip(tmp_path, key, capsys):
    key_id, _, hashes = key
    folder = tmp_path / "download"
    folder.mkdir()
    (folder / "a.log").write_text("nothing here\n", encoding="utf-8")
    (folder / "b.log.gz").write_bytes(gzip.compress(f"x {key_id} y\n".encode()))
    code, report, _ = run(capsys, "--hashes", hashes, folder)
    assert report["files"] == 2 and report["match_count"] == 1 and code == 1


def test_clean_text_passes_and_other_keys_are_listed_without_value(tmp_path, key, capsys):
    _, _, hashes = key
    other = fake_key_id()
    log = tmp_path / "model-input.txt"
    log.write_text(f"redacted <AWS_KEY> and an unrelated {other}\n", encoding="utf-8")
    code, report, out = run(capsys, "--hashes", hashes, log)
    assert code == 0 and report["match_count"] == 0
    assert len(report["unknown_key_ids"]) == 1 and other not in out


def test_expect_some_for_a_named_residue(tmp_path, key, capsys):
    key_id, _, hashes = key
    residue = tmp_path / "pod.log"
    residue.write_text(f"{key_id}\n", encoding="utf-8")
    assert run(capsys, "--hashes", hashes, "--expect", "some", residue)[0] == 0
    clean = tmp_path / "clean.log"
    clean.write_text("nothing\n", encoding="utf-8")
    assert run(capsys, "--hashes", hashes, "--expect", "some", clean)[0] == 1


def test_writes_the_report(tmp_path, key, capsys):
    _, _, hashes = key
    log = tmp_path / "x.log"
    log.write_text("x\n", encoding="utf-8")
    out_file = tmp_path / "report.json"
    run(capsys, "--hashes", hashes, "--report", out_file, log)
    assert json.loads(out_file.read_text(encoding="utf-8"))["ok"] is True


def test_usage_errors(tmp_path, capsys):
    empty = tmp_path / "hashes.json"
    empty.write_text(json.dumps({"keys": []}), encoding="utf-8")
    log = tmp_path / "x.log"
    log.write_text("x\n", encoding="utf-8")
    assert secret_check.main(["--hashes", str(empty), str(log)]) == 2
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"keys": [{"label": "x", "key_id_sha256": "nothex", "secret_sha256": "0" * 64}]}),
                   encoding="utf-8")
    assert secret_check.main(["--hashes", str(bad), str(log)]) == 2
    assert secret_check.main(["--hashes", str(empty), str(tmp_path / "missing.log")]) == 2
    capsys.readouterr()


def test_mask_hides_every_key_shaped_string():
    key_id, secret = fake_key_id(), fake_secret()
    masked = secret_check.mask(f"a {key_id} b {secret} c")
    assert key_id not in masked and secret not in masked and masked.count("<key-shaped:") == 2
