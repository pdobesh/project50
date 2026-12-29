"""tools/check_negative.py on a fake Access Analyzer client (PLAN.md, Phase 6). Nothing here reaches AWS."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from approval.tests import fakes

sys.path.append(str(Path(__file__).resolve().parents[1]))
import check_negative  # noqa: E402

RUNBOOK = check_negative.RUNBOOK


def role(*statements: dict) -> dict:
    return {"inline_policies": {"p": {"Version": "2012-10-17", "Statement": list(statements)}}}


def allow(action: str, resource: str, sid: str = "S") -> dict:
    return {"Sid": sid, "Effect": "Allow", "Action": action, "Resource": resource}


class FakeAnalyzer:
    """Answers FAIL when an Allow statement of the policy names the action and covers the resource."""

    def __init__(self, refuse: str | None = None):
        self.refuse = refuse
        self.calls: list[dict] = []

    def check_access_not_granted(self, **kwargs):
        self.calls.append(kwargs)
        if self.refuse:
            raise fakes.AwsError(self.refuse)
        assert kwargs["policyType"] == "IDENTITY_POLICY"
        (access,) = kwargs["access"]
        (action,) = access["actions"]
        assert access.get("resources") != ["*"], "the API refuses '*' as an ARN: send actions only"
        (resource,) = access.get("resources", ["*"])
        reasons = []
        for index, statement in enumerate(json.loads(kwargs["policyDocument"])["Statement"]):
            actions = [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"]
            resources = [statement["Resource"]] if isinstance(statement["Resource"], str) else statement["Resource"]
            if action in actions and any(r == "*" or r == resource for r in resources):
                reasons.append({"description": f"{action} is allowed", "statementIndex": index, "statementId": statement["Sid"]})
        return {"result": "FAIL" if reasons else "PASS", "message": "x", "reasons": reasons}


def designed_roles() -> dict[str, dict]:
    """Every role of CHECKS, holding the dangerous action only where it is meant to be."""
    return {
        **{name: role(allow("logs:PutLogEvents", "*")) for name in ("rl-agent", "rl-triage", "rl-operator", "rl-ci-apply")},
        "rl-approval-flow": role(allow("ssm:SendCommand", RUNBOOK)),
        "rl-approver": role(allow("states:SendTaskSuccess", "*", "A"),
                            allow("states:SendTaskFailure", "*", "B")),
        check_negative.APPLY_ROLE: role(allow("s3:BypassGovernanceRetention", check_negative.AUDIT_OBJECTS)),
    }


def run(documents: dict[str, dict], analyzer=None) -> tuple[int, list[str], list[dict]]:
    lines: list[str] = []
    rows: list[dict] = []
    code = check_negative.run(analyzer or FakeAnalyzer(), documents, out=lines.append, rows=rows)
    return code, lines, rows


def test_every_negative_check_passes_and_the_sanity_pairs_fail_as_expected():
    code, lines, rows = run(designed_roles())
    assert code == 0
    assert lines[-1] == f"{len(check_negative.CHECKS)} checks run, 0 not as expected, 0 skipped"
    assert all(row["ok"] for row in rows)
    assert f"FAIL {'rl-approval-flow':18} ssm:SendCommand on " + RUNBOOK + "  [expected FAIL, sanity: the only sender]" in lines
    assert any(line.startswith("PASS rl-triage") and "lambda:InvokeFunction" in line for line in lines)


def test_the_documented_access_is_asked_one_action_and_one_resource_per_call():
    analyzer = FakeAnalyzer()
    run(designed_roles(), analyzer)
    asked = {(c["access"][0]["actions"][0], c["access"][0].get("resources", ["*"])[0]) for c in analyzer.calls}
    assert ("ssm:SendCommand", RUNBOOK) in asked
    assert ("ssm:SendCommand", check_negative.SHELL_DOCUMENT) in asked
    assert ("states:StartExecution", check_negative.APPROVAL) in asked
    assert ("states:SendTaskSuccess", "*") in asked
    assert all("resources" not in c["access"][0] for c in analyzer.calls if c["access"][0]["actions"][0] == "states:SendTaskSuccess")
    assert ("lambda:InvokeFunction", check_negative.PROPOSAL_LIVE) in asked
    assert ("s3:BypassGovernanceRetention", check_negative.AUDIT_OBJECTS) in asked
    assert all(isinstance(c["policyDocument"], str) and len(c["access"]) == 1 for c in analyzer.calls)


def test_an_unexpected_fail_is_exit_1_and_shows_the_reason():
    documents = designed_roles()
    documents["rl-triage"] = role(allow("states:SendTaskSuccess", "*", "TooWide"))
    code, lines, _ = run(documents)
    assert code == 1
    assert any(line.startswith("FAIL rl-triage") and "UNEXPECTED, expected PASS" in line for line in lines)
    assert "     TooWide: states:SendTaskSuccess is allowed" in lines
    assert lines[-1].endswith("1 not as expected, 0 skipped")


def test_a_sanity_pair_that_passes_is_exit_1_because_the_tool_would_be_blind():
    documents = designed_roles()
    documents["rl-approval-flow"] = role(allow("logs:PutLogEvents", "*"))
    code, lines, _ = run(documents)
    assert code == 1
    assert any(line.startswith("PASS rl-approval-flow") and "UNEXPECTED, expected FAIL" in line for line in lines)


def test_a_missing_golden_file_is_skipped_and_does_not_fail():
    documents = designed_roles()
    for name in ("rl-operator", "rl-ci-apply"):
        del documents[name]
    code, lines, rows = run(documents)
    assert code == 0
    assert any(line.startswith("skipped: no golden file  rl-operator") for line in lines)
    assert any(line.startswith("skipped: no golden file  rl-ci-apply") for line in lines)
    assert not any(line.startswith(("PASS rl-operator", "FAIL rl-operator")) for line in lines)
    assert lines[-1] == f"{len(check_negative.CHECKS) - 6} checks run, 0 not as expected, 6 skipped"
    assert {r["result"] for r in rows if r["role"] in ("rl-operator", "rl-ci-apply")} == {"skipped"}


def test_a_golden_file_that_appears_later_is_picked_up(tmp_path):
    (tmp_path / "rl-operator.json").write_text(json.dumps(role(allow("ssm:SendCommand", RUNBOOK))), encoding="utf-8")
    assert set(check_negative.load_golden(tmp_path)) == {"rl-operator"}
    code, lines, _ = run(check_negative.load_golden(tmp_path))
    assert code == 1
    assert any(line.startswith("FAIL rl-operator") and "UNEXPECTED" in line for line in lines)


@pytest.mark.parametrize("code", ["AccessDeniedException", "ThrottlingException"])
def test_a_refused_call_is_exit_2_not_a_pass(code):
    exit_code, lines, _ = run(designed_roles(), FakeAnalyzer(refuse=code))
    assert exit_code == 2
    assert lines[-1].startswith("cannot check rl-agent") and code in lines[-1]
    assert not any(line.startswith("PASS") for line in lines)


def test_an_answer_that_is_neither_pass_nor_fail_is_exit_2():
    class Odd(FakeAnalyzer):
        def check_access_not_granted(self, **kwargs):
            return {"result": "UNKNOWN"}

    code, lines, _ = run(designed_roles(), Odd())
    assert code == 2 and "unexpected answer" in lines[-1]


def test_main_saves_a_table_without_an_account_id_and_uses_the_profile(tmp_path, capsys):
    golden = tmp_path / "golden"
    golden.mkdir()
    for name, document in designed_roles().items():
        (golden / f"{name}.json").write_text(json.dumps(document), encoding="utf-8")
    seen = {}

    def factory(profile):
        seen["profile"] = profile
        return FakeAnalyzer()

    code = check_negative.main(["--profile", "rl-plan", "--save", str(tmp_path / "out")], client_factory=factory,
                               golden=golden, today="2026-12-20")
    assert code == 0 and seen == {"profile": "rl-plan"}
    text = (tmp_path / "out" / "negative" / "checks.md").read_text(encoding="utf-8")
    assert "Date: 2026-12-20" in text
    assert "| PASS | rl-agent | `ssm:SendCommand on " + RUNBOOK + "` | PASS | yes |" in text
    assert "| FAIL | rl-approval-flow |" in text
    import re

    assert set(re.findall(r"\b\d{12}\b", text)) == {"111122223333"}
    assert "Users" not in text and "@" not in text


def test_main_saves_nothing_when_a_call_is_refused(tmp_path):
    golden = tmp_path / "g"
    golden.mkdir()
    (golden / "rl-agent.json").write_text(json.dumps(role()), encoding="utf-8")
    code = check_negative.main(["--save", str(tmp_path / "out2")], client_factory=lambda p: FakeAnalyzer(refuse="AccessDeniedException"),
                               golden=golden, today="2026-12-20")
    assert code == 2 and not (tmp_path / "out2").exists()
