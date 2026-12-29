"""tools/check_state_machine.py on a fake Step Functions client. Nothing here reaches AWS."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from approval.tests import fakes

sys.path.append(str(Path(__file__).resolve().parents[1]))
import check_state_machine  # noqa: E402


class FakeStepFunctions:
    def __init__(self, result="OK", diagnostics=(), truncated=False, refuse=False):
        self.response = {"result": result, "diagnostics": list(diagnostics), "truncated": truncated}
        self.refuse = refuse
        self.calls = []

    def validate_state_machine_definition(self, **kwargs):
        self.calls.append(kwargs)
        if self.refuse:
            raise fakes.AwsError("AccessDeniedException")
        return self.response


def run(client):
    lines = []
    return check_state_machine.check(client, out=lines.append), lines


def test_the_rendered_definition_is_sent_as_a_standard_workflow_with_warnings():
    client = FakeStepFunctions()
    code, lines = run(client)
    assert code == 0 and lines == ["rl-approval: OK, 0 diagnostics"]
    (call,) = client.calls
    assert call["type"] == "STANDARD" and call["severity"] == "WARNING"
    definition = json.loads(call["definition"])
    assert "WaitForDecision" in definition["States"] and "${" not in call["definition"]


@pytest.mark.parametrize("result, severity", [("FAIL", "ERROR"), ("OK", "WARNING")])
def test_any_diagnostic_fails(result, severity):
    diagnostic = {"severity": severity, "code": "SCHEMA_VALIDATION_FAILED", "location": "/States/Validate", "message": "x"}
    code, lines = run(FakeStepFunctions(result, [diagnostic]))
    assert code == 1 and lines[0] == f"{severity} SCHEMA_VALIDATION_FAILED /States/Validate: x"


def test_a_truncated_answer_fails():
    assert run(FakeStepFunctions(truncated=True))[0] == 1


def test_a_refused_call_exits_2():
    assert run(FakeStepFunctions(refuse=True)) == (2, ["cannot validate: AccessDeniedException"])


def test_main_uses_the_default_profile():
    seen = []
    assert check_state_machine.main([], client_factory=lambda p: seen.append(p) or FakeStepFunctions()) == 0
    assert seen == ["default"]
