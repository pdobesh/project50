"""agent/propose.py without AWS, network, boto3 or the MCP SDK: connect() is replaced by a fake."""

from __future__ import annotations

import asyncio

import pytest

from agent import mcp_client, propose
from agent.tests.test_mcp_client import CALLER, URL, FakeClient, text_result, use_client
from tools.dev_proposal import build

pytest.importorskip("yaml")

EPOCH = 1766224800.0
SERVED = mcp_client.expected_tools() + [propose.TOOL]
NAME, BODY = build("c001", EPOCH)


def run(monkeypatch, client, case="c001"):
    use_client(monkeypatch, client)
    return asyncio.run(propose.submit(URL, "rl-triage", CALLER, case, EPOCH))


@pytest.mark.parametrize("status", ["submitted", "duplicate"])
def test_a_submitted_or_duplicate_dev_proposal_passes(monkeypatch, status):
    client = FakeClient(SERVED, text_result({"status": status, "proposal_id": NAME}))
    report = run(monkeypatch, client)
    assert report["passed"] is True and report["same_id_as_computed"] is True
    assert report["answer"] == {"status": status, "proposal_id": NAME}
    assert report["caller"] == "arn:aws:sts::<account>:assumed-role/rl-triage/botocore-session-1"


def test_the_call_is_one_submit_proposal_with_the_dev_proposal_and_no_origin(monkeypatch):
    client = FakeClient(SERVED, text_result({"status": "submitted", "proposal_id": NAME}))
    run(monkeypatch, client)
    sent = client.calls[0][1]
    assert client.calls == [(propose.TOOL, sent)] and None not in sent.values()
    assert "origin" not in sent and "revert_commit" not in sent and NAME.startswith("dev-")
    assert {**sent, "revert_commit": None} == BODY["proposal"]


def test_a_refusal_does_not_pass_and_its_details_are_masked(monkeypatch):
    answer = {"status": "refused", "reason": "evidence", "details": ["missing in arn:aws:s3:::rl-evidence-111122223333-eu-north-1"]}
    report = run(monkeypatch, FakeClient(SERVED, text_result(answer)))
    assert report["passed"] is False and report["answer"]["reason"] == "evidence"
    assert "111122223333" not in str(report)


def test_a_proposal_id_that_is_not_dev_does_not_pass(monkeypatch):
    report = run(monkeypatch, FakeClient(SERVED, text_result({"status": "submitted", "proposal_id": "live-" + NAME[4:]})))
    assert report["passed"] is False


@pytest.mark.parametrize(
    "served",
    [mcp_client.expected_tools(), SERVED + ["cases___run_command"], [propose.TOOL], SERVED + ["proposal___apply_patch"]],
)
def test_without_exactly_the_tools_and_the_proposal_tool_nothing_is_called(monkeypatch, served):
    client = FakeClient(served, text_result({"status": "submitted", "proposal_id": NAME}))
    with pytest.raises(mcp_client.CheckFailed):
        run(monkeypatch, client)
    assert client.calls == []


def test_main_refuses_the_live_gateway_before_anything_is_signed(monkeypatch, capsys):
    monkeypatch.setattr(mcp_client, "caller_of", lambda profile: pytest.fail("no AWS call for a bad endpoint"))
    live = URL.replace("rl-tools-cases-", "rl-tools-live-")
    assert propose.main(["c001", "--endpoint", live]) == 2
    assert "endpoint must be" in capsys.readouterr().err


@pytest.mark.parametrize("case", ["c999", "c002"])
def test_main_refuses_a_case_without_a_runbook_step_before_anything_is_signed(monkeypatch, capsys, case):
    monkeypatch.setattr(mcp_client, "caller_of", lambda profile: pytest.fail("no AWS call for a bad case"))
    assert propose.main([case, "--endpoint", URL]) == 2
    assert "error:" in capsys.readouterr().err


def test_main_prints_a_transport_error_masked_and_returns_1(monkeypatch, capsys):
    monkeypatch.setattr(mcp_client, "caller_of", lambda profile: CALLER)
    leak = ConnectionError("refused by https://rl-tools-cases-abcde12345.gateway for 111122223333")
    use_client(monkeypatch, error=leak)
    assert propose.main(["c001", "--endpoint", URL]) == 1
    err = capsys.readouterr().err
    assert err.startswith("FAILED: ConnectionError") and "111122223333" not in err and "abcde12345" not in err


def test_main_returns_1_for_a_refusal(monkeypatch, capsys):
    monkeypatch.setattr(mcp_client, "caller_of", lambda profile: CALLER)
    use_client(monkeypatch, FakeClient(SERVED, text_result({"status": "refused", "reason": "agent_disabled", "details": []})))
    assert propose.main(["c001", "--endpoint", URL]) == 1
    assert '"agent_disabled"' in capsys.readouterr().out
