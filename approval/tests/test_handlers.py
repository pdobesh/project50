"""The four workflow functions on fake AWS clients, one by one and as the workflow chains them."""

from __future__ import annotations

import json

import pytest

from approval import check, record, register, validate
from approval.tests import fakes
from approval.tests.conftest import NOW, live_body, make_proposal, validate_event
from rl_common import audit, render

CTX = fakes.Context()


def valid_record(cloud, evidence_id) -> dict:
    result = validate.lambda_handler(validate_event(make_proposal([evidence_id])), CTX)
    assert result["valid"], result["problems"]
    return result["record"]


# --- validate ------------------------------------------------------------------------------------


def test_validate_accepts_a_dev_proposal(cloud, evidence_id, case_texts):
    result = validate.lambda_handler(validate_event(make_proposal([evidence_id])), CTX)
    assert result["valid"] and result["problems"] == []
    rec = result["record"]
    assert rec["origin"] == "dev" and rec["action_class"] == "runbook_step"
    assert rec["runbook_step"] == "rerun_backup_job" and rec["ssm_step"] == "restart-backup-timer"
    assert rec["evidence"] == [{"id": evidence_id, "key": "cases/c001/backup_status.txt"}]
    from rl_common.evidence import prepare

    text = prepare(case_texts["cases/c001/backup_status.txt"]).text
    assert rec["shown_sha256"] == render.sha256(render.render(rec, [text]))


def test_validate_accepts_a_live_proposal(cloud):
    evidence_id, body = live_body("backup job rl-backup failed at 02:00\n")
    cloud["s3"].objects[(fakes.EVIDENCE_BUCKET, f"live/{evidence_id}.txt")] = body
    result = validate.lambda_handler(validate_event(make_proposal([evidence_id]), origin="live"), CTX)
    assert result["valid"], result["problems"]
    assert result["record"]["origin"] == "live"
    assert result["record"]["evidence"] == [{"id": evidence_id, "key": f"live/{evidence_id}.txt"}]


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"origin": "dev"}, "origin: not allowed"),
        ({"action_class": "escalate", "runbook_step": None}, "needs no change request"),
        ({"runbook_step": "release_deleted_open_files"}, "is not the step for backup_stale"),
        ({"confidence": 0.3}, "policy: low_confidence"),
        ({"root_cause": "oom_kill"}, "policy: policy"),
        ({"alert": None}, "names its alert"),
        ({"runbook_step": None}, "names its step"),
        ({"summary": "x" * 601}, "summary"),
    ],
)
def test_validate_refuses_a_bad_proposal(cloud, evidence_id, change, expected):
    result = validate.lambda_handler(validate_event(make_proposal([evidence_id], **change)), CTX)
    assert not result["valid"]
    assert any(expected in p for p in result["problems"]), result["problems"]
    assert result["record"]["action_class"] == "unknown" and result["record"]["ssm_step"] == ""


def test_validate_refuses_an_unknown_origin(cloud, evidence_id):
    event = validate_event(make_proposal([evidence_id]))
    event["input"]["origin"] = "prod"
    result = validate.lambda_handler(event, CTX)
    assert not result["valid"] and result["record"]["origin"] == "unknown"


def test_validate_refuses_extra_input(cloud, evidence_id):
    event = validate_event(make_proposal([evidence_id]))
    event["input"]["timeout"] = 1
    assert not validate.lambda_handler(event, CTX)["valid"]


def test_validate_refuses_a_name_that_does_not_match(cloud, evidence_id):
    event = validate_event(make_proposal([evidence_id]), name="dev-" + "0" * 32)
    result = validate.lambda_handler(event, CTX)
    assert not result["valid"] and any("execution name" in p for p in result["problems"])


def test_validate_refuses_a_live_proposal_under_a_dev_name(cloud, evidence_id):
    p = make_proposal([evidence_id])
    dev = validate_event(p)
    event = validate_event(p, origin="live", name=dev["proposal_id"])
    assert not validate.lambda_handler(event, CTX)["valid"]


def test_validate_refuses_unknown_and_changed_evidence(cloud, evidence_id):
    result = validate.lambda_handler(validate_event(make_proposal(["f" * 64])), CTX)
    assert not result["valid"] and any("no case file" in p for p in result["problems"])
    cloud["s3"].objects[(fakes.EVIDENCE_BUCKET, "cases/c001/backup_status.txt")] += b"\nchanged"
    result = validate.lambda_handler(validate_event(make_proposal([evidence_id])), CTX)
    assert not result["valid"] and any("no longer gives this ID" in p for p in result["problems"])


def test_validate_refuses_missing_and_wrong_live_evidence(cloud):
    evidence_id, body = live_body("text")
    result = validate.lambda_handler(validate_event(make_proposal([evidence_id]), origin="live"), CTX)
    assert not result["valid"] and any("not found" in p for p in result["problems"])
    cloud["s3"].objects[(fakes.EVIDENCE_BUCKET, f"live/{evidence_id}.txt")] = body + b"!"
    result = validate.lambda_handler(validate_event(make_proposal([evidence_id]), origin="live"), CTX)
    assert not result["valid"] and any("does not match its ID" in p for p in result["problems"])


def test_validate_refuses_a_case_id_as_live_evidence(cloud, evidence_id):
    result = validate.lambda_handler(validate_event(make_proposal([evidence_id]), origin="live"), CTX)
    assert not result["valid"]


def test_validate_refuses_too_much_evidence(cloud, evidence_id):
    result = validate.lambda_handler(validate_event(make_proposal([evidence_id] * 2)), CTX)
    assert not result["valid"] and any("listed twice" in p for p in result["problems"])


def test_validate_survives_garbage(cloud):
    for event in (None, [], {"input": "x"}, {"input": {"origin": "dev", "proposal": []}}):
        result = validate.lambda_handler(event, CTX)
        assert result["valid"] is False and result["record"]["action_class"] == "unknown"


# --- register ------------------------------------------------------------------------------------


def test_register_stores_the_token_only_for_a_received_proposal(cloud, evidence_id):
    rec = valid_record(cloud, evidence_id)
    with pytest.raises(fakes.AwsError):
        register.lambda_handler({"task_token": "tok", "proposal_id": rec["proposal_id"]}, CTX)
    record.lambda_handler({"op": "received", "record": rec, "chain": audit.start()}, CTX)
    register.lambda_handler({"task_token": "tok", "proposal_id": rec["proposal_id"]}, CTX)
    item = cloud["dynamodb"].items[rec["proposal_id"]]
    assert item["status"]["S"] == "WAITING" and item["task_token"]["S"] == "tok"
    with pytest.raises(fakes.AwsError):  # a second register finds WAITING, not RECEIVED
        register.lambda_handler({"task_token": "tok2", "proposal_id": rec["proposal_id"]}, CTX)


TOPIC = "arn:aws:sns:eu-north-1:111122223333:rl-approval-waiting"


def waiting_record(cloud, evidence_id, **changes) -> dict:
    """A received proposal, ready for register."""
    result = validate.lambda_handler(validate_event(make_proposal([evidence_id], **changes)), CTX)
    assert result["valid"], result["problems"]
    record.lambda_handler({"op": "received", "record": result["record"], "chain": audit.start()}, CTX)
    return result["record"]


def test_register_sends_a_short_mail_without_evidence_or_token(cloud, evidence_id, monkeypatch):
    sns = fakes.FakeSNS()
    cloud["sns"] = sns
    monkeypatch.setenv("NOTIFY_TOPIC", TOPIC)
    rec = waiting_record(cloud, evidence_id)
    register.lambda_handler({"task_token": "secret-looking-token", "proposal_id": rec["proposal_id"]}, CTX)
    (sent,) = sns.published
    assert sent["TopicArn"] == TOPIC and f"python tools/approve.py show {rec['proposal_id']}" in sent["Message"]
    for absent in ("secret-looking-token", rec["summary"], rec["shown_sha256"]):
        assert absent not in sent["Message"] + sent["Subject"]


def test_register_waits_even_when_the_mail_fails_or_no_topic_is_set(cloud, evidence_id, monkeypatch):
    cloud["sns"] = fakes.FakeSNS(error="AuthorizationError")
    monkeypatch.setenv("NOTIFY_TOPIC", TOPIC)
    rec = waiting_record(cloud, evidence_id)
    assert register.lambda_handler({"task_token": "tok", "proposal_id": rec["proposal_id"]}, CTX) == {"registered": True}
    assert cloud["dynamodb"].items[rec["proposal_id"]]["status"]["S"] == "WAITING"
    monkeypatch.delenv("NOTIFY_TOPIC")
    sns = fakes.FakeSNS()
    cloud["sns"] = sns
    rec2 = waiting_record(cloud, evidence_id, alert="OtherAlert")
    register.lambda_handler({"task_token": "tok", "proposal_id": rec2["proposal_id"]}, CTX)
    assert sns.published == []


def test_register_needs_a_token(cloud):
    with pytest.raises(ValueError):
        register.lambda_handler({"task_token": "", "proposal_id": "dev-x"}, CTX)


# --- check ---------------------------------------------------------------------------------------


def test_compare_hash_matches_only_three_equal_hashes(cloud, evidence_id):
    rec = valid_record(cloud, evidence_id)
    ask = lambda r, shown: check.lambda_handler({"op": "compare_hash", "record": r, "shown_sha256": shown}, CTX)  # noqa: E731
    assert ask(rec, rec["shown_sha256"]) == {"match": True, "reason": "match"}
    assert ask(rec, "0" * 64)["reason"] == "shown_differs"
    assert ask(rec, rec["shown_sha256"].upper())["reason"] == "no_valid_shown_hash"
    assert ask(rec, "")["match"] is False
    assert ask({**rec, "summary": "something else"}, rec["shown_sha256"])["reason"] == "record_changed"
    cloud["s3"].objects[(fakes.EVIDENCE_BUCKET, "cases/c001/backup_status.txt")] += b"\nchanged"
    assert ask(rec, rec["shown_sha256"])["reason"] == "evidence_changed"


@pytest.mark.parametrize(("value", "error", "enabled"), [("true", None, True), ("false", None, False), ("TRUE", None, False), ("true ", None, False), (None, None, False), ("true", "ThrottlingException", False)])
def test_kill_switch_is_on_only_for_exactly_true(cloud, value, error, enabled):
    cloud["ssm"] = fakes.FakeSSM(value, error)
    assert check.lambda_handler({"op": "kill_switch"}, CTX)["enabled"] is enabled


@pytest.mark.parametrize(("ids", "error", "found"), [(["i-0123456789abcdef0"], None, True), ([], None, False), (["i-0123456789abcdef0", "i-0fedcba9876543210"], None, False), (["i-0123456789abcdef0"], "UnauthorizedOperation", False)])
def test_resolve_target_needs_exactly_one_instance(cloud, ids, error, found):
    cloud["ec2"] = fakes.FakeEC2(ids, error)
    result = check.lambda_handler({"op": "resolve_target"}, CTX)
    assert result["found"] is found
    if found:
        assert result["instance_id"] == ids[0]


@pytest.mark.parametrize("value", [None, "", "Project44", "project44 ", "aws-reliability-lab,project43"])
def test_resolve_target_without_a_valid_node_tag_finds_nothing(cloud, monkeypatch, value):
    # Fail closed: without the tag of Brief 4's node there is no target, and EC2 is not asked.
    if value is None:
        monkeypatch.delenv("NODE_TAG")
    else:
        monkeypatch.setenv("NODE_TAG", value)
    calls: list[str] = []

    class NoEC2:
        def get_paginator(self, name):
            calls.append(name)
            raise AssertionError("EC2 must not be asked")

    cloud["ec2"] = NoEC2()
    assert check.lambda_handler({"op": "resolve_target"}, CTX) == {"found": False, "count": 0, "reason": "no_node_tag"}
    assert calls == []


def test_check_refuses_an_unknown_op(cloud):
    with pytest.raises(ValueError):
        check.lambda_handler({"op": "execute"}, CTX)


# --- record --------------------------------------------------------------------------------------


def test_record_writes_each_key_once_and_continues_after_a_retry(cloud, evidence_id):
    rec = valid_record(cloud, evidence_id)
    first = record.lambda_handler({"op": "received", "record": rec, "chain": audit.start()}, CTX)
    assert first["key"].startswith(f"audit/2026-12-16/{rec['proposal_id']}/000-received")
    with pytest.raises(fakes.AwsError):  # the table item exists already
        record.lambda_handler({"op": "received", "record": rec, "chain": audit.start()}, CTX)
    # the audit object was found and its body continued the chain, before the table refused
    stored = cloud["s3"].objects[(fakes.AUDIT_BUCKET, first["key"])]
    assert first["chain"] == audit.after(audit.start(), stored)


def test_record_keeps_only_the_decision_fields_and_drops_the_token(cloud, evidence_id):
    rec = valid_record(cloud, evidence_id)
    chain = record.lambda_handler({"op": "received", "record": rec, "chain": audit.start()}, CTX)["chain"]
    register.lambda_handler({"task_token": "tok", "proposal_id": rec["proposal_id"]}, CTX)
    decision = {"decision": "approved", "shown_sha256": rec["shown_sha256"], "reason": "ok \x1b[2J", "approver": "arn", "execute": True}
    out = record.lambda_handler({"op": "decision", "record": rec, "chain": chain, "decision": decision}, CTX)
    body = json.loads(cloud["s3"].objects[(fakes.AUDIT_BUCKET, out["key"])])
    assert set(body["data"]["decision"]) == {"decision", "shown_sha256", "reason", "approver"}
    assert body["data"]["decision"]["reason"] == "ok <U+001B>[2J"
    item = cloud["dynamodb"].items[rec["proposal_id"]]
    assert item["status"]["S"] == "DECIDED" and "task_token" not in item


def test_record_ssm_output_is_redacted_sanitized_and_cut(cloud, evidence_id):
    rec = valid_record(cloud, evidence_id)
    chain = record.lambda_handler({"op": "received", "record": rec, "chain": audit.start()}, CTX)["chain"]
    ssm = {"Status": "Success", "ResponseCode": 0, "StandardOutputContent": "mail ops@example.com\x1b]0;x\x07\n" + "y" * 5000}
    out = record.lambda_handler({"op": "ssm", "mode": "dry-run", "record": rec, "chain": chain, "command_id": "c-1", "ssm": ssm}, CTX)
    data = json.loads(cloud["s3"].objects[(fakes.AUDIT_BUCKET, out["key"])])["data"]
    assert "ops@example.com" not in data["stdout"] and "[REDACTED:email]" in data["stdout"]
    assert "\x1b" not in data["stdout"] and "<U+001B>" in data["stdout"]
    assert "characters cut" in data["stdout"] and out["key"].endswith("001-dry-run.json")


def test_record_refuses_an_unknown_op_or_mode(cloud, evidence_id):
    rec = valid_record(cloud, evidence_id)
    with pytest.raises(ValueError):
        record.lambda_handler({"op": "ssm", "mode": "rm -rf", "record": rec, "chain": audit.start()}, CTX)
    with pytest.raises(ValueError):
        record.lambda_handler({"op": "apply_patch", "record": rec, "chain": audit.start()}, CTX)
    with pytest.raises(ValueError):
        record.lambda_handler({"op": "received", "record": rec, "chain": {"seq": -1, "prev_sha256": "0"}}, CTX)


def test_an_invalid_proposal_still_gets_its_outcome(cloud):
    result = validate.lambda_handler(validate_event(make_proposal(["f" * 64]), origin="live"), CTX)
    outcome = {"decision": "none", "action": "none", "reason": "invalid", "problems": result["problems"]}
    out = record.lambda_handler({"op": "outcome", "record": result["record"], "chain": audit.start(), "outcome": outcome, "decision": {}}, CTX)
    body = json.loads(cloud["s3"].objects[(fakes.AUDIT_BUCKET, out["key"])])
    assert body["count"] == 1 and body["data"]["outcome"]["reason"] == "invalid"
    assert cloud["dynamodb"].items[result["record"]["proposal_id"]]["status"]["S"] == "DONE"


# --- a rejection: RecordOutcome writes its decision record (PLAN.md, open point 2) ---------------

APPROVER = "arn:aws:sts::111122223333:assumed-role/rl-approver/s"


def rejected_outcome(cause: object) -> dict:
    """$outcome as the Rejected Catch of WaitForDecision assigns it."""
    return {"decision": "rejected", "action": "none", "reason": "rejected", "cause": cause}


def waiting(cloud, evidence_id) -> tuple[dict, dict]:
    """A proposal recorded and waiting for its decision: the record and the chain after 000-received."""
    rec = valid_record(cloud, evidence_id)
    chain = record.lambda_handler({"op": "received", "record": rec, "chain": audit.start()}, CTX)["chain"]
    register.lambda_handler({"task_token": "tok", "proposal_id": rec["proposal_id"]}, CTX)
    return rec, chain


def stored(cloud, key: str) -> list[bytes]:
    """The audit bodies of the proposal that key belongs to, in seq order."""
    prefix = key.rsplit("/", 1)[0] + "/"
    return [body for (bucket, k), body in sorted(cloud["s3"].objects.items()) if bucket == fakes.AUDIT_BUCKET and k.startswith(prefix)]


def test_the_rejected_catch_hands_record_the_decision_and_the_cause():
    from approval.tests.test_state_machine_graph import definition

    catch = definition()["States"]["WaitForDecision"]["Catch"][0]
    assert catch["ErrorEquals"] == ["Rejected"] and catch["Next"] == "RecordOutcome"
    assert catch["Assign"]["outcome"] == rejected_outcome("{% $states.errorOutput.Cause %}")


def test_a_rejection_writes_its_decision_record_before_the_outcome(cloud, evidence_id):
    rec, chain = waiting(cloud, evidence_id)
    cause = json.dumps({"reason": "wrong cause \x1b[2J", "approver": APPROVER})
    out = record.lambda_handler({"op": "outcome", "record": rec, "chain": chain, "outcome": rejected_outcome(cause), "decision": {}}, CTX)
    bodies = stored(cloud, out["key"])
    assert audit.verify(bodies) == [] and out["key"].endswith("002-outcome.json")
    docs = [json.loads(b) for b in bodies]
    assert [d["state"] for d in docs] == ["received", "decision", "outcome"] and docs[-1]["count"] == 3
    decision = {"decision": "rejected", "reason": "wrong cause <U+001B>[2J", "approver": APPROVER}
    assert docs[1]["data"] == {"decision": decision}
    assert docs[2]["data"] == {"outcome": {"decision": "rejected", "action": "none", "reason": "rejected"}, "decision": decision}
    assert out["chain"] == audit.after(audit.after(chain, bodies[1]), bodies[2])
    item = cloud["dynamodb"].items[rec["proposal_id"]]
    assert item["status"]["S"] == "DONE" and "task_token" not in item
    assert json.loads(item["decision"]["S"]) == decision


def test_a_retried_rejection_keeps_one_decision_record_and_the_chain(cloud, evidence_id):
    rec, chain = waiting(cloud, evidence_id)
    cause = json.dumps({"reason": "no", "approver": APPROVER})
    event = {"op": "outcome", "record": rec, "chain": chain, "outcome": rejected_outcome(cause), "decision": {}}
    first = record.lambda_handler(event, CTX)
    # The first attempt ended after the decision record: the retry finds it and writes the outcome.
    del cloud["s3"].objects[(fakes.AUDIT_BUCKET, first["key"])]
    assert record.lambda_handler(event, CTX) == first
    # A retry after both records changes nothing.
    assert record.lambda_handler(event, CTX) == first
    bodies = stored(cloud, first["key"])
    assert [json.loads(b)["state"] for b in bodies] == ["received", "decision", "outcome"] and audit.verify(bodies) == []


@pytest.mark.parametrize("cause", ["not json", json.dumps(["no", "object"]), json.dumps("text"), None, "[" * 100000])
def test_a_cause_that_is_not_an_object_gives_a_bare_rejection(cloud, evidence_id, cause):
    rec, chain = waiting(cloud, evidence_id)
    out = record.lambda_handler({"op": "outcome", "record": rec, "chain": chain, "outcome": rejected_outcome(cause), "decision": {}}, CTX)
    docs = [json.loads(b) for b in stored(cloud, out["key"])]
    assert docs[1]["data"] == {"decision": {"decision": "rejected"}}
    kept = docs[2]["data"]["outcome"]["cause"]
    assert kept == cause if cause is None or len(cause) <= 1000 else kept.endswith("characters cut]")


def test_the_cause_cannot_turn_a_rejection_into_an_approval(cloud, evidence_id):
    rec, chain = waiting(cloud, evidence_id)
    cause = json.dumps({"decision": "approved", "shown_sha256": rec["shown_sha256"], "reason": "x", "approver": APPROVER, "execute": True})
    out = record.lambda_handler({"op": "outcome", "record": rec, "chain": chain, "outcome": rejected_outcome(cause), "decision": {}}, CTX)
    docs = [json.loads(b) for b in stored(cloud, out["key"])]
    assert docs[1]["data"]["decision"] == {"decision": "rejected", "reason": "x", "approver": APPROVER}
    assert docs[2]["data"]["outcome"]["action"] == "none"


def test_only_the_rejected_catch_makes_a_rejection(cloud, evidence_id):
    rec, chain = waiting(cloud, evidence_id)
    # A hand-made SendTaskSuccess saying "rejected", then RecordDecision failed: an error, not a rejection.
    decision = {"decision": "rejected", "shown_sha256": "0" * 64, "reason": "by hand", "approver": APPROVER}
    outcome = {"decision": "rejected", "action": "none", "reason": "error", "state": "RecordDecision", "error": "States.TaskFailed"}
    out = record.lambda_handler({"op": "outcome", "record": rec, "chain": chain, "outcome": outcome, "decision": decision}, CTX)
    docs = [json.loads(b) for b in stored(cloud, out["key"])]
    assert [d["state"] for d in docs] == ["received", "outcome"]
    assert docs[-1]["data"] == {"outcome": outcome, "decision": decision}


def test_a_huge_number_in_the_cause_is_stored_as_text(cloud, evidence_id):
    rec, chain = waiting(cloud, evidence_id)
    cause = json.dumps({"reason": 10**400, "approver": APPROVER})
    out = record.lambda_handler({"op": "outcome", "record": rec, "chain": chain, "outcome": rejected_outcome(cause), "decision": {}}, CTX)
    docs = [json.loads(b) for b in stored(cloud, out["key"])]
    assert docs[1]["data"]["decision"] == {"decision": "rejected", "reason": "<integer too large>", "approver": APPROVER}


@pytest.mark.parametrize(("value", "kept"), [(42, 42), (2**63 - 1, 2**63 - 1), (2**63, "<integer too large>"), (10**400, "<integer too large>"), (1.5, 1.5), (float("inf"), "inf"), (True, True)])
def test_clean_bounds_numbers(value, kept):
    assert record.clean(value) == kept


@pytest.mark.parametrize("outcome", [
    {"decision": "timeout", "action": "none", "reason": "timeout"},
    {"decision": "none", "action": "none", "reason": "error", "state": "WaitForDecision", "error": "States.TaskFailed"},
])
def test_a_timeout_or_an_error_writes_no_decision_record(cloud, evidence_id, outcome):
    rec, chain = waiting(cloud, evidence_id)
    out = record.lambda_handler({"op": "outcome", "record": rec, "chain": chain, "outcome": outcome, "decision": {}}, CTX)
    assert [json.loads(b)["state"] for b in stored(cloud, out["key"])] == ["received", "outcome"]
    item = cloud["dynamodb"].items[rec["proposal_id"]]
    assert item["status"]["S"] == "DONE" and "decision" not in item


# --- the whole path, as the workflow runs it ------------------------------------------------------


def run_workflow(cloud, rec: dict, shown: str, origin_live: bool) -> tuple[dict, list[str]]:
    """The states of rl-approval after the decision, with the functions called as the workflow does."""
    chain = record.lambda_handler({"op": "received", "record": rec, "chain": audit.start()}, CTX)["chain"]
    register.lambda_handler({"task_token": "tok", "proposal_id": rec["proposal_id"]}, CTX)
    decision = {"decision": "approved", "shown_sha256": shown, "reason": "looks right", "approver": "arn:aws:sts::111122223333:assumed-role/rl-approver/s"}
    chain = record.lambda_handler({"op": "decision", "record": rec, "chain": chain, "decision": decision}, CTX)["chain"]
    sent: list[str] = []
    if not check.lambda_handler({"op": "compare_hash", "record": rec, "shown_sha256": shown}, CTX)["match"]:
        outcome = {"decision": "approved", "action": "none", "reason": "hash_mismatch"}
    elif not check.lambda_handler({"op": "kill_switch"}, CTX)["enabled"]:
        outcome = {"decision": "approved", "action": "none", "reason": "agent_disabled"}
    else:
        target = check.lambda_handler({"op": "resolve_target"}, CTX)
        assert target["found"]
        modes = ["dry-run", "execute", "verify"] if origin_live else ["dry-run"]
        for mode in modes:
            sent.append(mode)
            ssm = {"Status": "Success", "ResponseCode": 0, "StandardOutputContent": "OK"}
            chain = record.lambda_handler({"op": "ssm", "mode": mode, "record": rec, "chain": chain, "command_id": f"c-{mode}", "ssm": ssm}, CTX)["chain"]
        outcome = {"decision": "approved", "action": "executed" if origin_live else "dry_run_only", "reason": "verified" if origin_live else "origin_not_live"}
    record.lambda_handler({"op": "outcome", "record": rec, "chain": chain, "outcome": outcome, "decision": decision}, CTX)
    return outcome, sent


def audit_bodies(cloud, rec) -> list[bytes]:
    prefix = f"audit/2026-12-16/{rec['proposal_id']}/"
    return [cloud["s3"].objects[(fakes.AUDIT_BUCKET, k)] for k in cloud["s3"].keys(fakes.AUDIT_BUCKET, prefix)]


def test_an_approved_dev_proposal_stops_after_the_dry_run(cloud, evidence_id):
    rec = valid_record(cloud, evidence_id)
    outcome, sent = run_workflow(cloud, rec, rec["shown_sha256"], origin_live=rec["origin"] == "live")
    assert sent == ["dry-run"] and outcome["action"] == "dry_run_only"
    bodies = audit_bodies(cloud, rec)
    assert audit.verify(bodies) == [] and len(bodies) == 4
    assert [json.loads(b)["state"] for b in bodies] == ["received", "decision", "dry-run", "outcome"]


def test_a_wrong_hash_executes_nothing(cloud, evidence_id):
    rec = valid_record(cloud, evidence_id)
    outcome, sent = run_workflow(cloud, rec, "0" * 64, origin_live=True)
    assert sent == [] and outcome == {"decision": "approved", "action": "none", "reason": "hash_mismatch"}
    assert audit.verify(audit_bodies(cloud, rec)) == []


def test_a_disabled_switch_executes_nothing(cloud, evidence_id):
    rec = valid_record(cloud, evidence_id)
    cloud["ssm"] = fakes.FakeSSM("false")
    outcome, sent = run_workflow(cloud, rec, rec["shown_sha256"], origin_live=True)
    assert sent == [] and outcome["reason"] == "agent_disabled"


def test_audit_times_come_from_the_clock(cloud, evidence_id):
    rec = valid_record(cloud, evidence_id)
    out = record.lambda_handler({"op": "received", "record": rec, "chain": audit.start()}, CTX)
    assert json.loads(cloud["s3"].objects[(fakes.AUDIT_BUCKET, out["key"])])["time"] == NOW
