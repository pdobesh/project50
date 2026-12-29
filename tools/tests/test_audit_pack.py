"""tools/audit_pack.py on a fake S3 (brief SHOULD item; PLAN.md U3, U4). Nothing here reaches AWS.

The records are made by rl_common.audit.entry, the same code the workflow's record function uses.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from approval.tests import fakes
from rl_common import audit

sys.path.append(str(Path(__file__).resolve().parents[1]))
import audit_pack  # noqa: E402

ACCOUNT = fakes.ACCOUNT
BUCKET = f"rl-audit-{ACCOUNT}-eu-north-1"
PID = "live-0123456789abcdef0123456789abcdef"
APPROVER = f"arn:aws:sts::{ACCOUNT}:assumed-role/rl-approver/botocore-session-1766224800"
RECORD = {
    "proposal_id": PID,
    "started_at": "2026-12-20T10:00:00Z",
    "execution_arn": f"arn:aws:states:eu-north-1:{ACCOUNT}:execution:rl-approval:{PID}",
    "origin": "live",
}
STEPS = [
    ("received", {"alert": "BackupStale"}),
    ("decision", {"decision": {"decision": "approved", "shown_sha256": "a" * 64, "reason": "evidence matches", "approver": APPROVER}}),
    ("dry-run", {"status": "Success", "stdout": "would restart rl-backup.timer"}),
    ("execute", {"status": "Success", "stdout": "restarted"}),
    ("verify", {"status": "Success", "stdout": "ok"}),
    ("outcome", {"decision": "approved", "action": "executed", "by": f"arn:aws:iam::{ACCOUNT}:user/someone"}),
]


def chain_records(steps=STEPS, record=RECORD, final=True) -> dict[str, bytes]:
    chain, out = audit.start(), {}
    for n, (state, data) in enumerate(steps):
        key, body = audit.entry(chain, record, state, data, f"2026-12-20T10:0{n}:00Z", final=final and n == len(steps) - 1)
        out[key] = body
        chain = audit.after(chain, body)
    return out


class FakeAuditS3:
    def __init__(self, objects: dict[str, bytes]):
        self.objects = dict(objects)
        self.checksums = {k: base64.b64encode(hashlib.sha256(v).digest()).decode() for k, v in objects.items()}
        self.retention = {k: "GOVERNANCE" for k in objects}
        self.versions = {k: 1 for k in objects}
        self.delete_markers: list[str] = []
        self.refuse: str | None = None

    def _gate(self, operation: str, kwargs: dict) -> None:
        assert kwargs.get("ExpectedBucketOwner") == ACCOUNT and kwargs.get("Bucket") == BUCKET
        if self.refuse == operation:
            raise fakes.AwsError("AccessDenied")

    def list_objects_v2(self, **kwargs):
        self._gate("list_objects_v2", kwargs)
        keys = sorted(k for k in self.objects if k.startswith(kwargs["Prefix"]))
        if kwargs.get("Delimiter") == "/":
            cut = len(kwargs["Prefix"])
            prefixes = sorted({k[: k.index("/", cut) + 1] for k in keys if "/" in k[cut:]})
            return {"CommonPrefixes": [{"Prefix": p} for p in prefixes], "IsTruncated": False}
        return {"Contents": [{"Key": k} for k in keys], "IsTruncated": False}

    def get_object(self, **kwargs):
        self._gate("get_object", kwargs)
        assert kwargs["ChecksumMode"] == "ENABLED"
        response = {"Body": io.BytesIO(self.objects[kwargs["Key"]])}
        if self.checksums.get(kwargs["Key"]) is not None:
            response["ChecksumSHA256"] = self.checksums[kwargs["Key"]]
        return response

    def get_object_retention(self, **kwargs):
        self._gate("get_object_retention", kwargs)
        mode = self.retention[kwargs["Key"]]
        if mode is None:
            raise fakes.AwsError("NoSuchObjectLockConfiguration")
        return {"Retention": {"Mode": mode, "RetainUntilDate": datetime(2026, 12, 27, tzinfo=timezone.utc)}}

    def list_object_versions(self, **kwargs):
        self._gate("list_object_versions", kwargs)
        versions = [{"Key": k} for k, n in sorted(self.versions.items()) if k.startswith(kwargs["Prefix"]) for _ in range(n)]
        markers = [{"Key": k} for k in self.delete_markers if k.startswith(kwargs["Prefix"])]
        return {"Versions": versions, "DeleteMarkers": markers, "IsTruncated": False}


def build(s3, tmp_path, date=None, proposal_id=PID) -> tuple[int, list[str], Path]:
    lines: list[str] = []
    out_dir = tmp_path / "pack"
    code = audit_pack.build(s3, ACCOUNT, proposal_id, date, out_dir, out=lines.append)
    return code, lines, out_dir


def test_a_complete_chain_gives_a_redacted_pack(tmp_path):
    objects = chain_records()
    code, lines, out_dir = build(FakeAuditS3(objects), tmp_path)
    assert code == 0, lines
    files = sorted(p.name for p in (out_dir / "records").iterdir())
    assert files == ["000-received.json", "001-decision.json", "002-dry-run.json", "003-execute.json", "004-verify.json", "005-outcome.json"]
    text = "".join(p.read_text(encoding="utf-8") for p in out_dir.rglob("*") if p.is_file())
    assert ACCOUNT not in text and "botocore-session" not in text and "someone" not in text
    decision = json.loads((out_dir / "records" / "001-decision.json").read_text(encoding="utf-8"))
    assert decision["data"]["decision"]["approver"] == "<approver>" and decision["data"]["decision"]["reason"] == "evidence matches"
    assert decision["execution_arn"] == f"arn:aws:states:eu-north-1:<ACCOUNT_ID>:execution:rl-approval:{PID}"
    outcome = json.loads((out_dir / "records" / "005-outcome.json").read_text(encoding="utf-8"))
    assert outcome["data"]["by"] == "arn:aws:iam::<ACCOUNT_ID>:user/<user>"
    summary = (out_dir / "summary.md").read_text(encoding="utf-8")
    for body in objects.values():
        assert hashlib.sha256(body).hexdigest() in summary
    assert "GOVERNANCE until 2026-12-27" in summary and "- ok:" in summary


def test_a_changed_body_breaks_the_checksum_and_the_chain(tmp_path):
    objects = chain_records()
    s3 = FakeAuditS3(objects)
    key = sorted(objects)[1]
    s3.objects[key] = objects[key].replace(b"evidence matches", b"evidence matchez")
    code, lines, _ = build(s3, tmp_path)
    assert code == 1
    assert any("does not match the SHA-256 checksum" in line for line in lines)
    assert any("record 2: prev_sha256" in line for line in lines)


def test_a_removed_record_is_found(tmp_path):
    objects = chain_records()
    del objects[sorted(objects)[3]]
    code, lines, _ = build(FakeAuditS3(objects), tmp_path)
    assert code == 1 and any("record 3: seq 4" in line for line in lines)


def test_a_chain_without_its_outcome_fails(tmp_path):
    code, lines, _ = build(FakeAuditS3(chain_records(STEPS[:-1], final=False)), tmp_path)
    assert code == 1 and "FAIL the last record must carry count 5" in lines
    code, lines, _ = build(FakeAuditS3(chain_records(STEPS[:-1])), tmp_path)
    assert code == 1 and lines[0] == "FAIL the last record is 'verify', not the outcome"


def test_an_overwrite_or_a_delete_marker_is_found(tmp_path):
    objects = chain_records()
    s3 = FakeAuditS3(objects)
    first = sorted(objects)[0]
    s3.versions[first] = 2
    s3.delete_markers.append(first.rsplit("/", 1)[0] + "/006-outcome.json")
    code, lines, _ = build(s3, tmp_path)
    assert code == 1
    assert f"FAIL {first}: 2 versions (a record was overwritten)" in lines
    assert any("delete marker" in line for line in lines)


@pytest.mark.parametrize("mode, expected", [(None, "no Object Lock retention"), ("COMPLIANCE", "Object Lock mode COMPLIANCE")])
def test_a_record_not_held_in_governance_mode_fails(tmp_path, mode, expected):
    objects = chain_records()
    s3 = FakeAuditS3(objects)
    s3.retention[sorted(objects)[0]] = mode
    code, lines, _ = build(s3, tmp_path)
    assert code == 1 and any(expected in line for line in lines)


def test_a_record_written_without_a_checksum_fails(tmp_path):
    objects = chain_records()
    s3 = FakeAuditS3(objects)
    s3.checksums[sorted(objects)[0]] = None
    code, lines, _ = build(s3, tmp_path)
    assert code == 1 and any("no SHA-256 checksum" in line for line in lines)


def test_a_record_under_the_wrong_key_fails(tmp_path):
    objects = chain_records()
    key = sorted(objects)[2]
    objects[key.replace("002-dry-run", "002-execute")] = objects.pop(key)
    code, lines, _ = build(FakeAuditS3(objects), tmp_path)
    assert code == 1 and any("the key does not match seq 2 and state 'dry-run'" in line for line in lines)


def test_the_newest_date_with_records_is_found_and_date_narrows_the_search(tmp_path):
    objects = chain_records()
    other = chain_records(record={**RECORD, "proposal_id": "live-other", "started_at": "2026-12-21T09:00:00Z"})
    s3 = FakeAuditS3({**objects, **other})
    assert build(s3, tmp_path)[0] == 0
    code, lines, _ = build(s3, tmp_path, date="2026-12-21")
    assert code == 2 and lines == [f"no audit records for {PID}"]


def test_free_text_loses_emails_key_ids_and_tokens(tmp_path):
    fake_key = "AKIA" + "Q" * 16  # assembled here, so no key-shaped literal sits in the repository
    steps = [s if s[0] != "decision" else ("decision", {"decision": {**s[1]["decision"], "reason": f"ok per ops@example.com, key {fake_key}, token {'x' * 120}"}}) for s in STEPS]
    code, lines, out_dir = build(FakeAuditS3(chain_records(steps)), tmp_path)
    assert code == 0, lines
    reason = json.loads((out_dir / "records" / "001-decision.json").read_text(encoding="utf-8"))["data"]["decision"]["reason"]
    assert reason == "ok per <email>, key <access-key-id>, token <long-token>"
    summary = (out_dir / "summary.md").read_text(encoding="utf-8")
    assert all(len(word) < 100 for word in summary.split() if "`" not in word)


@pytest.mark.parametrize("proposal_id", ["../x", "a b", ""])
def test_an_unsafe_proposal_id_is_refused(tmp_path, proposal_id):
    code, lines, out_dir = build(FakeAuditS3(chain_records()), tmp_path, proposal_id=proposal_id)
    assert code == 2 and not out_dir.exists()


@pytest.mark.parametrize("operation", ["list_objects_v2", "get_object", "get_object_retention", "list_object_versions"])
def test_a_refused_call_writes_nothing_and_exits_2(tmp_path, operation):
    s3 = FakeAuditS3(chain_records())
    s3.refuse = operation
    code, lines, out_dir = build(s3, tmp_path)
    assert code == 2 and lines == ["cannot read the records: AccessDenied"] and not out_dir.exists()


def test_main_uses_rl_plan_and_checks_the_date(tmp_path, capsys):
    seen = {}

    def connect(profile):
        seen["profile"] = profile
        return FakeAuditS3(chain_records()), ACCOUNT

    assert audit_pack.main([PID, "--out", str(tmp_path / "p"), "--cloudtrail-profile", "none"], connect=connect) == 0
    assert seen == {"profile": "rl-plan"}
    with pytest.raises(SystemExit):
        audit_pack.main([PID, "--date", "20-12-2026"], connect=connect)
    seen.clear()
    trail = FakeTrail([trail_event()])
    assert audit_pack.main([PID, "--out", str(tmp_path / "q")], connect=connect, trail_connect=lambda p: seen.setdefault("trail", p) and trail) == 0
    assert seen == {"profile": "rl-plan", "trail": "default"} and (tmp_path / "q" / "cloudtrail-approval.json").exists()


class FakeTrail:
    def __init__(self, events):
        self.events = events
        self.calls = []

    def lookup_events(self, **kwargs):
        self.calls.append(kwargs)
        name = kwargs["LookupAttributes"][0]["AttributeValue"]
        return {"Events": [{"CloudTrailEvent": json.dumps(e)} for e in self.events if e["eventName"] == name]}


def trail_event(name="SendTaskSuccess", role="rl-approver", mfa="true", at="2026-12-20T10:00:40Z"):
    return {
        "eventTime": at, "eventName": name, "eventSource": "states.amazonaws.com", "awsRegion": "eu-north-1",
        "eventID": "0f1e2d3c-0000-4000-8000-000000000001", "sourceIPAddress": "198.51.100.7", "userAgent": "aws-cli/2",
        "requestParameters": {"taskToken": "HIDDEN_DUE_TO_SECURITY_REASONS", "output": "HIDDEN_DUE_TO_SECURITY_REASONS"},
        "userIdentity": {
            "type": "AssumedRole", "arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/{role}/someone-session",
            "accessKeyId": "ASIA" + "Q" * 16,
            "sessionContext": {"sessionIssuer": {"userName": role, "arn": f"arn:aws:iam::{ACCOUNT}:role/{role}"},
                               "attributes": {"mfaAuthenticated": mfa, "creationDate": "2026-12-20T09:58:00Z"}},
        },
    }


def test_the_approval_call_is_attached_with_selected_fields_only(tmp_path):
    trail = FakeTrail([trail_event(), trail_event(role="rl-triage")])
    lines, out_dir = [], tmp_path / "pack"
    assert audit_pack.build(FakeAuditS3(chain_records()), ACCOUNT, PID, None, out_dir, out=lines.append, trail=trail) == 0, lines
    (call,) = trail.calls
    assert call["StartTime"].isoformat() == "2026-12-20T09:51:00+00:00" and call["EndTime"].isoformat() == "2026-12-20T10:02:00+00:00"
    text = (out_dir / "cloudtrail-approval.json").read_text(encoding="utf-8")
    event = json.loads(text)
    assert event["userIdentity"] == {"type": "AssumedRole", "arn": "arn:aws:sts::<ACCOUNT_ID>:assumed-role/rl-approver/<session>",
                                     "sessionIssuer": "arn:aws:iam::<ACCOUNT_ID>:role/rl-approver", "mfaAuthenticated": "true",
                                     "sessionCreated": "2026-12-20T09:58:00Z"}
    for gone in ("requestParameters", "taskToken", "sourceIPAddress", "198.51.100.7", "ASIA", "userAgent", ACCOUNT, "someone"):
        assert gone not in text
    assert "SendTaskSuccess at 2026-12-20T10:00:40Z by rl-approver, MFA true" in (out_dir / "summary.md").read_text(encoding="utf-8")


def test_an_approval_call_without_mfa_fails(tmp_path):
    code, lines = audit_pack.build(FakeAuditS3(chain_records()), ACCOUNT, PID, None, tmp_path / "p", out=(out := []).append,
                                   trail=FakeTrail([trail_event(mfa="false")])), out
    assert code == 1 and "FAIL the approval call was made without MFA" in lines


def test_an_approval_call_without_mfa_is_a_note_when_the_owner_turned_mfa_off(tmp_path):
    code, lines = audit_pack.build(FakeAuditS3(chain_records()), ACCOUNT, PID, None, tmp_path / "p", out=(out := []).append,
                                   trail=FakeTrail([trail_event(mfa="false")]), mfa_required=False), out
    assert code == 0 and not any("without MFA" in line and line.startswith("FAIL") for line in lines)
    assert "MFA was not required for rl-approver in this run" in (tmp_path / "p" / "summary.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("events, note", [
    ([], "0 SendTaskSuccess calls"),
    ([trail_event(), trail_event(at="2026-12-20T10:00:50Z")], "2 SendTaskSuccess calls"),
])
def test_no_single_match_is_a_note_not_a_failure(tmp_path, events, note):
    out_dir = tmp_path / "p"
    assert audit_pack.build(FakeAuditS3(chain_records()), ACCOUNT, PID, None, out_dir, out=[].append, trail=FakeTrail(events)) == 0
    assert note in (out_dir / "summary.md").read_text(encoding="utf-8") and not (out_dir / "cloudtrail-approval.json").exists()


def test_a_rejection_looks_for_send_task_failure_and_a_timeout_for_nothing(tmp_path):
    rejected = [s if s[0] != "decision" else ("decision", {"decision": {**s[1]["decision"], "decision": "rejected"}}) for s in STEPS]
    trail = FakeTrail([trail_event(name="SendTaskFailure")])
    assert audit_pack.build(FakeAuditS3(chain_records(rejected)), ACCOUNT, PID, None, tmp_path / "a", out=[].append, trail=trail) == 0
    assert trail.calls[0]["LookupAttributes"][0]["AttributeValue"] == "SendTaskFailure"
    timeout = [s for s in STEPS if s[0] != "decision"]
    trail = FakeTrail([trail_event()])
    assert audit_pack.build(FakeAuditS3(chain_records(timeout)), ACCOUNT, PID, None, tmp_path / "b", out=[].append, trail=trail) == 0
    assert trail.calls == [] and "no decision record" in (tmp_path / "b" / "summary.md").read_text(encoding="utf-8")


def test_a_refused_cloudtrail_lookup_is_a_note_and_the_pack_stands(tmp_path):
    class Refusing:
        def lookup_events(self, **kwargs):
            raise fakes.AwsError("AccessDeniedException")

    out_dir = tmp_path / "p"
    assert audit_pack.build(FakeAuditS3(chain_records()), ACCOUNT, PID, None, out_dir, out=[].append, trail=Refusing()) == 0
    assert "CloudTrail unavailable (AccessDeniedException)" in (out_dir / "summary.md").read_text(encoding="utf-8")


def test_redaction_shortens_instance_ids_and_masks_host_names_and_addresses():
    record = {
        "seq": 2,
        "state": "dry-run",
        "data": {
            "instance_id": "i-0123456789abcdef0",
            "stdout": "host ip-10-0-1-23.eu-north-1.compute.internal (10.0.1.23) on i-89abcdef: ok",
            "time": "2026-12-21T12:58:03.451Z",
        },
    }
    text = audit_pack.redact(json.dumps(record).encode(), ACCOUNT)
    data = json.loads(text)["data"]
    assert data["instance_id"] == "i-def0"
    assert data["stdout"] == "host <host> (<ip>) on i-cdef: ok"
    assert data["time"] == "2026-12-21T12:58:03.451Z"
    assert "0123456789abcdef0" not in text and "10.0.1.23" not in text


@pytest.mark.parametrize("text, expected", [
    ("at 10.0.1.23.", "at <ip>."),
    ("node-i-0123456789abcdef0 up", "node-i-def0 up"),
    ("x-i-89abcdef.", "x-i-cdef."),
    ("version 1.2.3.4.5", "version 1.2.3.4.5"),
    ("name.10.0.1.23 up", "name.<ip> up"),
    ("v1.2.3.4.5 and 10.0.1.23.5", "v1.2.3.4.5 and 10.0.1.23.5"),
    ("see ec2-13-51-20-30.eu-north-1.compute.amazonaws.com.", "see <host>."),
    ("job_ip-10-0-1-23 done", "job_<host> done"),
    ("zip-1-2-3-4", "zip-1-2-3-4"),
])
def test_redaction_masks_at_the_end_of_a_sentence_and_inside_a_name(text, expected):
    record = {"seq": 2, "state": "dry-run", "data": {"stdout": text}}
    assert json.loads(audit_pack.redact(json.dumps(record).encode(), ACCOUNT))["data"]["stdout"] == expected


def test_an_instance_id_of_an_unknown_length_stops_the_redaction():
    record = {"seq": 2, "state": "dry-run", "data": {"stdout": "on i-0123456789ab"}}
    with pytest.raises(audit_pack.ReadError, match="instance ID or an IPv4 address"):
        audit_pack.redact(json.dumps(record).encode(), ACCOUNT)


def test_redaction_without_an_account_runs_every_other_rule_and_replaces_no_digits():
    # tools/redact_ssm_commands.py, for an input that names no account; it fails on 12 digits itself.
    record = {
        "seq": 0,
        "prev_sha256": audit.ZERO,
        "data": {"stdout": "on i-0123456789abcdef0 at 10.0.1.23", "by": f"arn:aws:iam::{ACCOUNT}:user/someone"},
    }
    data = json.loads(audit_pack.redact(json.dumps(record).encode(), None))
    assert data["prev_sha256"] == audit.ZERO
    assert data["data"]["stdout"] == "on i-def0 at <ip>"
    assert data["data"]["by"] == f"arn:aws:iam::{ACCOUNT}:user/<user>"
