"""submit_proposal on fake clients (PLAN.md, Phase 4 checkpoint list): bad schema, class not allowed,
missing evidence, switch off, duplicate, the fourth open proposal, an origin field."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from approval.tests import fakes
from approval.tests.conftest import case_index, case_texts, evidence_id, live_body, make_proposal  # noqa: F401 - fixtures
from gateway.functions.proposal import handler
from rl_common import schema

MACHINE = "arn:aws:states:eu-north-1:111122223333:stateMachine:rl-approval"
TOOL_JSON = Path(handler.__file__).with_name("tool.json")


class FakeSFN:
    def __init__(self, running: int = 0, error: str | None = None):
        self.running, self.error = running, error
        self.started: dict[str, tuple[str, datetime]] = {}

    def list_executions(self, stateMachineArn, statusFilter, maxResults):  # noqa: N803
        assert stateMachineArn == MACHINE and statusFilter == "RUNNING"
        if self.error:
            raise fakes.AwsError(self.error)
        return {"executions": [{"name": f"x{i}"} for i in range(min(self.running, maxResults))]}

    def start_execution(self, stateMachineArn, name, input):  # noqa: N803, A002
        if name in self.started:
            if self.started[name][0] != input:
                raise fakes.AwsError("ExecutionAlreadyExists")
            return {"executionArn": f"{MACHINE}:{name}", "startDate": self.started[name][1]}
        self.started[name] = (input, datetime.now(timezone.utc))
        return {"executionArn": f"{MACHINE}:{name}", "startDate": self.started[name][1]}


def context(tool: str = "proposal___submit_proposal") -> NS:
    return NS(client_context=NS(custom={"bedrockAgentCoreToolName": tool}), invoked_function_arn="arn:aws:lambda:eu-north-1:111122223333:function:rl-proposal-dev")


@pytest.fixture
def env(monkeypatch, case_texts, case_index):
    s3 = fakes.FakeS3()
    for key, text in case_texts.items():
        s3.objects[(fakes.EVIDENCE_BUCKET, key)] = text.encode()
    clients = {"s3": s3, "ssm": fakes.FakeSSM("true"), "stepfunctions": FakeSFN()}
    monkeypatch.setattr(handler, "_CLIENTS", clients)
    monkeypatch.setattr(handler, "_INDEX", case_index)
    monkeypatch.setenv("ORIGIN", "dev")
    monkeypatch.setenv("EVIDENCE_BUCKET", fakes.EVIDENCE_BUCKET)
    monkeypatch.setenv("STATE_MACHINE_ARN", MACHINE)
    monkeypatch.setenv("KILL_SWITCH", "/rl/agent/enabled")
    return clients


def test_a_good_proposal_starts_one_execution(env, evidence_id):
    result = handler.lambda_handler(make_proposal([evidence_id]), context())
    assert result["status"] == "submitted" and result["proposal_id"].startswith("dev-")
    started = env["stepfunctions"].started
    assert list(started) == [result["proposal_id"]]
    assert json.loads(started[result["proposal_id"]][0]) == {"origin": "dev", "proposal": make_proposal([evidence_id])}


def test_a_proposal_without_its_null_fields_starts_the_same_execution_with_them_as_null(env, evidence_id):
    full = make_proposal([evidence_id])
    sent = {k: v for k, v in full.items() if v is not None}
    assert set(full) - set(sent) == {"revert_commit"}
    result = handler.lambda_handler(sent, context())
    assert result["status"] == "submitted"
    assert json.loads(env["stepfunctions"].started[result["proposal_id"]][0]) == {"origin": "dev", "proposal": full}


@pytest.mark.parametrize("field", ["schema_version", "root_cause", "confidence", "evidence_ids", "action_class", "summary"])
def test_a_missing_field_that_may_not_be_null_is_still_refused(env, evidence_id, field):
    sent = make_proposal([evidence_id])
    del sent[field]
    result = handler.lambda_handler(sent, context())
    assert result["status"] == "refused" and result["reason"] == "schema" and f"{field}: required" in result["details"]
    assert env["stepfunctions"].started == {}


def test_the_same_proposal_twice_is_a_duplicate(env, evidence_id):
    first = handler.lambda_handler(make_proposal([evidence_id]), context())
    name = first["proposal_id"]
    input_, _ = env["stepfunctions"].started[name]
    env["stepfunctions"].started[name] = (input_, datetime.now(timezone.utc) - timedelta(seconds=30))
    assert handler.lambda_handler(make_proposal([evidence_id]), context()) == {"status": "duplicate", "proposal_id": name}
    changed = make_proposal([evidence_id], summary="other words, same alert, cause and step")
    assert handler.lambda_handler(changed, context()) == {"status": "duplicate", "proposal_id": name}


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"origin": "live"}, "schema"),
        ({"schema_version": 1}, "schema"),
        ({"action_class": "escalate", "runbook_step": None}, "not_a_change_request"),
        ({"confidence": 0.2}, "not_a_change_request"),
        ({"runbook_step": "release_deleted_open_files"}, "not_a_change_request"),
    ],
)
def test_a_bad_proposal_is_refused(env, evidence_id, change, reason):
    result = handler.lambda_handler(make_proposal([evidence_id], **change), context())
    assert result["status"] == "refused" and result["reason"] == reason
    assert env["stepfunctions"].started == {}


def test_an_origin_field_is_refused_on_the_live_function_too(env, monkeypatch, evidence_id):
    monkeypatch.setenv("ORIGIN", "live")
    result = handler.lambda_handler(make_proposal([evidence_id], origin="dev"), context())
    assert result["reason"] == "schema" and any("origin" in d for d in result["details"])


def test_missing_evidence_is_refused(env):
    result = handler.lambda_handler(make_proposal(["e" * 64]), context())
    assert result == {"status": "refused", "reason": "evidence", "details": [result["details"][0]]}
    assert "no case file" in result["details"][0]


def test_live_reads_live_evidence(env, monkeypatch):
    monkeypatch.setenv("ORIGIN", "live")
    evidence, body = live_body("timer inactive since 3 days")
    env["s3"].objects[(fakes.EVIDENCE_BUCKET, f"live/{evidence}.txt")] = body
    result = handler.lambda_handler(make_proposal([evidence]), context())
    assert result["status"] == "submitted" and result["proposal_id"].startswith("live-")


@pytest.mark.parametrize(("value", "error"), [("false", None), (None, None), ("true", "AccessDeniedException")])
def test_a_switched_off_agent_is_refused(env, evidence_id, value, error):
    env["ssm"] = fakes.FakeSSM(value, error)
    assert handler.lambda_handler(make_proposal([evidence_id]), context())["reason"] == "agent_disabled"


def test_the_fourth_open_proposal_is_refused(env, evidence_id):
    env["stepfunctions"] = FakeSFN(running=3)
    assert handler.lambda_handler(make_proposal([evidence_id]), context())["reason"] == "too_many_open"
    env["stepfunctions"] = FakeSFN(running=2)
    assert handler.lambda_handler(make_proposal([evidence_id]), context())["status"] == "submitted"


def test_an_aws_error_is_a_refusal(env, evidence_id):
    env["stepfunctions"] = FakeSFN(error="ThrottlingException")
    assert handler.lambda_handler(make_proposal([evidence_id]), context()) == {"status": "refused", "reason": "unavailable", "details": ["ThrottlingException"]}


def test_another_tool_or_target_is_unknown_tool(env, evidence_id):
    assert handler.lambda_handler(make_proposal([evidence_id]), context("cases___submit_proposal")) == {"error": "unknown_tool", "retryable": False}
    assert handler.lambda_handler(make_proposal([evidence_id]), context("proposal___approve")) == {"error": "unknown_tool", "retryable": False}


def test_a_wrong_origin_variable_is_a_bug(env, monkeypatch, evidence_id):
    monkeypatch.setenv("ORIGIN", "prod")
    with pytest.raises(ValueError):
        handler.lambda_handler(make_proposal([evidence_id]), context())


def test_the_tool_schema_lists_exactly_the_schema_2_fields():
    tool = json.loads(TOOL_JSON.read_text(encoding="utf-8"))["tools"][0]
    assert tool["name"] == handler.TOOL
    spec = tool["inputSchema"]
    assert spec["type"] == "object" and list(spec["properties"]) == list(schema.FIELDS)
    assert spec["required"] == [f for f in schema.FIELDS if f not in schema.NULLABLE_FIELDS]
    allowed_keys = {"type", "description", "items"}
    assert all(set(p) <= allowed_keys for p in spec["properties"].values())
    assert "origin" not in spec["properties"]
