"""tools/redact_ssm_commands.py on made-up list-commands output (PLAN.md, Phase 6). Nothing here reaches AWS."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))
import audit_pack  # noqa: E402
import redact_ssm_commands as tool  # noqa: E402

ACCOUNT = "111122223333"
INSTANCE = "i-0123456789abcdef0"
PID = "live-0123456789abcdef0123456789abcdef"
OTHER = "dev-fedcba9876543210fedcba9876543210"
ZERO = "0" * 64  # rl_common.audit.ZERO: the prev_sha256 of the first record


def command(mode: str, comment: str = PID, step: str = "restart-backup-timer") -> dict:
    return {
        "CommandId": "11111111-2222-3333-4444-555555555555",
        "DocumentName": "rl-runbook",
        "DocumentVersion": "$DEFAULT",
        "Comment": comment,
        "InstanceIds": [INSTANCE],
        "Parameters": {"Mode": [mode], "Step": [step]},
        "Status": "Success",
        "RequestedDateTime": "2026-12-20T10:00:00.123000+01:00",
        "ServiceRole": f"arn:aws:iam::{ACCOUNT}:role/rl/some-role",
        "OutputS3BucketName": f"rl-audit-{ACCOUNT}-eu-north-1",
        "OutputS3KeyPrefix": "out/",
        "Targets": [{"Key": "InstanceIds", "Values": [INSTANCE]}],
        "NotificationConfig": {"NotificationArn": f"arn:aws:sns:eu-north-1:{ACCOUNT}:topic"},
    }


def run(document: object, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = tool.main(list(argv), stdin=io.StringIO(json.dumps(document)), stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_account_instance_and_output_are_removed():
    document = {"Commands": [command("dry-run"), command("execute")]}
    code, out, err = run(document)
    assert code == 0
    assert ACCOUNT not in out and INSTANCE not in out
    assert "<ACCOUNT_ID>" in out
    result = json.loads(out)
    first = result["Commands"][0]
    assert first["InstanceIds"] == ["i-def0"]
    assert first["Targets"][0]["Values"] == ["i-def0"]
    assert first["OutputS3BucketName"] == tool.DROPPED and first["OutputS3KeyPrefix"] == tool.DROPPED
    assert first["Parameters"] == {"Mode": ["dry-run"], "Step": ["restart-backup-timer"]}
    assert first["Comment"] == PID
    assert "2 commands (dry-run 1, execute 1)" in err


def test_invocation_output_text_is_dropped():
    invocation = {
        "CommandInvocations": [
            {
                "CommandId": "c",
                "InstanceId": INSTANCE,
                "Comment": PID,
                "CommandPlugins": [{"Name": "runbook", "Output": "host ip-10-0-0-1 secret-looking text", "StandardOutputUrl": "https://example.invalid/x"}],
                "StandardOutputContent": "text",
                "StandardErrorContent": "more text",
            }
        ]
    }
    code, out, _ = run(invocation)
    assert code == 0
    assert "secret-looking" not in out and "host ip-10" not in out and "example.invalid" not in out
    result = json.loads(out)["CommandInvocations"][0]
    assert result["InstanceId"] == "i-def0"
    assert result["CommandPlugins"][0]["Output"] == tool.DROPPED
    assert result["StandardOutputContent"] == tool.DROPPED


def test_user_session_email_and_key_are_removed():
    document = {
        "Commands": [
            {
                "Comment": PID,
                "RequestedBy": f"arn:aws:sts::{ACCOUNT}:assumed-role/rl-approval-flow/session-name-1",
                "Owner": f"arn:aws:iam::{ACCOUNT}:user/real.person",
                "Note": "mail me@example.org with AKIAIOSFODNN7EXAMPLE",
            }
        ]
    }
    code, out, _ = run(document)
    assert code == 0
    for secret in ("session-name-1", "real.person", "me@example.org", "AKIAIOSFODNN7EXAMPLE", ACCOUNT):
        assert secret not in out
    assert "<session>" in out and "<user>" in out and "<email>" in out and "<access-key-id>" in out


def test_the_account_is_found_in_an_arn_even_when_not_given():
    code, out, _ = run({"Commands": [command("verify")]})
    assert code == 0 and ACCOUNT not in out


def test_an_account_given_but_hidden_in_a_key_fails():
    document = {"Commands": [command("verify")], ACCOUNT: "a key is not rewritten"}
    code, out, err = run(document, "--account", ACCOUNT)
    assert code == 1
    assert out == ""
    assert ACCOUNT not in err


def test_a_stray_twelve_digit_number_fails():
    code, out, err = run({"Commands": [{"Comment": PID, "Note": "ref 444455556666 here"}]})
    assert code == 1 and out == ""
    assert "444455556666" not in err


def test_a_hash_that_holds_twelve_digits_is_not_an_account():
    digest = "ab" + "123456789012" + "cd" * 25
    code, out, _ = run({"prev_sha256": digest, "note": "kept"})
    assert code == 0 and digest in out


def test_zero_hashes_stay_when_no_account_is_found():
    # The first record's prev_sha256 and run 7's typed hash (docs/runs.md): a 12-digit stand-in for
    # the account used to turn each run of 12 zeros into <ACCOUNT_ID>.
    document = {"seq": 0, "prev_sha256": ZERO, "data": {"shown_sha256": ZERO}}
    code, out, _ = run(document)
    assert code == 0
    assert json.loads(out) == document and "<ACCOUNT_ID>" not in out


def test_a_record_of_the_audit_pack_passes_the_second_pass_unchanged():
    # docs/runs.md, step 7: the record has been redacted by audit_pack.py already, so no account is found.
    record = {
        "seq": 0,
        "state": "received",
        "prev_sha256": ZERO,
        "execution_arn": f"arn:aws:states:eu-north-1:{ACCOUNT}:execution:rl-approval:{PID}",
        "data": {"instance_id": INSTANCE, "stdout": "host ip-10-0-1-23.eu-north-1.compute.internal: ok"},
    }
    packed = audit_pack.redact(json.dumps(record).encode("utf-8"), ACCOUNT)
    code, out, _ = run(json.loads(packed))
    assert code == 0 and out == packed


def test_the_second_pass_masks_an_account_in_another_arn_and_keeps_the_zeros():
    other_account = "444455556666"
    document = {"prev_sha256": ZERO, "data": {"stdout": f"role arn:aws:iam::{other_account}:role/x"}}
    code, out, _ = run(document)
    assert code == 0 and other_account not in out
    assert json.loads(out)["prev_sha256"] == ZERO


def test_proposal_filter_keeps_only_its_commands():
    document = {"Commands": [command("dry-run"), command("execute", OTHER), command("verify", OTHER)]}
    code, out, err = run(document, "--proposal", PID)
    assert code == 0
    assert [c["Comment"] for c in json.loads(out)["Commands"]] == [PID]
    assert "1 commands (dry-run 1)" in err


def test_a_proposal_without_commands_gives_an_empty_list():
    code, out, err = run({"Commands": [command("execute", OTHER)]}, "--proposal", PID)
    assert code == 0
    assert json.loads(out) == {"Commands": []}
    assert "0 commands (none)" in err


def test_a_file_in_and_a_file_out(tmp_path):
    source, target = tmp_path / "in.json", tmp_path / "out.json"
    source.write_text(json.dumps({"Commands": [command("execute")]}), encoding="utf-8")
    code = tool.main([str(source), "--out", str(target)], stderr=io.StringIO())
    assert code == 0
    assert target.read_text(encoding="utf-8").endswith("}\n")
    assert ACCOUNT not in target.read_text(encoding="utf-8")


def test_a_failure_writes_nothing(tmp_path):
    source, target = tmp_path / "in.json", tmp_path / "out.json"
    source.write_text(json.dumps({"Commands": [{"Note": "444455556666"}]}), encoding="utf-8")
    assert tool.main([str(source), "--out", str(target)], stderr=io.StringIO()) == 1
    assert not target.exists()


def test_input_that_is_not_json_exits_2():
    err = io.StringIO()
    assert tool.main([], stdin=io.StringIO("not json"), stdout=io.StringIO(), stderr=err) == 2


def test_the_redaction_is_stable_on_its_own_output():
    code, once, _ = run({"Commands": [command("dry-run")]})
    code2, twice, _ = run(json.loads(once))
    assert code == code2 == 0 and once == twice


def test_a_bad_account_argument_is_refused():
    with pytest.raises(SystemExit):
        run({}, "--account", "123")
