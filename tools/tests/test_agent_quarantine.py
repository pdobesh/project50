"""agent_quarantine with a fake AWS CLI: what it attaches, what it refuses, what it records."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from tools import agent_quarantine as aq
from tools import canary_sweep as cs

ACCOUNT = "111122223333"
ENV = {"RL_ACCOUNT_ID": ACCOUNT, "RL_REGION": "eu-north-1", "RL_PROJECT_TAG_KEY": "Project",
       "RL_PROJECT_TAG_VALUE": "project43"}
QUARANTINE = f"arn:aws:iam::{ACCOUNT}:policy/rl/rl-quarantine"
OTHER = f"arn:aws:iam::{ACCOUNT}:policy/rl-agent-runtime"
NOW = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)


class FakeIam:
    def __init__(self, account=ACCOUNT, arn=f"arn:aws:sts::{ACCOUNT}:assumed-role/rl-breakglass/owner", attached=(OTHER,),
                 sticky=False):
        self.account, self.arn, self.attached, self.sticky = account, arn, list(attached), sticky
        self.writes: list[list[str]] = []

    def __call__(self, cmd: list[str]) -> str:
        assert cmd[cmd.index("--profile") + 1] == aq.PROFILE
        op = tuple(cmd[1:3])
        if op == ("sts", "get-caller-identity"):
            return json.dumps({"Account": self.account, "Arn": self.arn})
        if op == ("iam", "list-attached-role-policies"):
            return json.dumps({"AttachedPolicies": [{"PolicyArn": a, "PolicyName": a.rsplit("/", 1)[1]} for a in self.attached]})
        if op in (("iam", "attach-role-policy"), ("iam", "detach-role-policy")):
            self.writes.append(cmd[1:])
            arn = cmd[cmd.index("--policy-arn") + 1]
            if not self.sticky:
                if op[1] == "attach-role-policy":
                    self.attached.append(arn)
                else:
                    self.attached.remove(arn)
            return "{}"
        raise AssertionError(op)


def quarantine(iam: FakeIam, role: str = "rl-agent") -> aq.Quarantine:
    return aq.Quarantine(cs.Aws(aq.PROFILE, "eu-north-1", runner=iam), ENV, role, now=lambda: NOW)


def test_on_attaches_exactly_the_quarantine_to_the_agent_role():
    iam = FakeIam()
    result = quarantine(iam).change("on")
    assert iam.writes == [["iam", "attach-role-policy", "--role-name", "rl-agent", "--policy-arn", QUARANTINE,
                           "--profile", "rl-breakglass", "--region", "eu-north-1", "--output", "json"]]
    assert result["quarantine_attached_after"] is True and result["other_policies_on_role"] == 1
    assert OTHER in iam.attached


def test_off_detaches_only_the_quarantine():
    iam = FakeIam(attached=(OTHER, QUARANTINE))
    quarantine(iam).change("off")
    assert iam.attached == [OTHER] and len(iam.writes) == 1


def test_on_twice_changes_nothing_the_second_time():
    iam = FakeIam()
    q = quarantine(iam)
    q.change("on")
    again = q.change("on")
    assert again["was_already"] is True and len(iam.writes) == 1


@pytest.mark.parametrize("iam", [
    FakeIam(account="123456789012"),
    FakeIam(arn=f"arn:aws:sts::{ACCOUNT}:assumed-role/rl-operator/owner"),
    FakeIam(arn=f"arn:aws:iam::{ACCOUNT}:user/tf-admin"),
])
def test_refuses_any_other_account_or_identity_before_changing_anything(iam):
    with pytest.raises(aq.QuarantineError, match="nothing changed"):
        quarantine(iam).change("on")
    assert iam.writes == []


def test_fails_when_the_attachment_is_not_there_afterwards():
    iam = FakeIam(sticky=True)
    with pytest.raises(aq.QuarantineError, match="not attached"):
        quarantine(iam).change("on")


@pytest.mark.parametrize("role", ["rl-agent/../admin", "role*", "/rl/rl-agent", ""])
def test_the_role_must_be_a_plain_name(role):
    with pytest.raises(aq.QuarantineError, match="plain IAM role name"):
        quarantine(FakeIam(), role)


@pytest.mark.parametrize("argv", [["on"], ["off", "--profile", "default"], ["on", "--profile", "rl-operator"]])
def test_the_profile_must_be_named(argv, tmp_path, capsys):
    env = tmp_path / "local.env"
    env.write_text("\n".join(f"{k}={v}" for k, v in ENV.items()) + "\n", encoding="utf-8")
    iam = FakeIam()
    aws = cs.Aws(aq.PROFILE, "eu-north-1", runner=iam)
    assert aq.main(argv + ["--local-env", str(env)], aws=aws) == 1
    assert "needs --profile rl-breakglass" in capsys.readouterr().err and iam.writes == []


def test_record_has_seconds_and_no_account_or_arn(tmp_path):
    env = tmp_path / "local.env"
    env.write_text("\n".join(f"{k}={v}" for k, v in ENV.items()) + "\n", encoding="utf-8")
    iam = FakeIam()
    aws = cs.Aws(aq.PROFILE, "eu-north-1", runner=iam)
    code = aq.main(["on", "--profile", "rl-breakglass", "--record", "--local-env", str(env), "--results", str(tmp_path / "r"),
                    "--first-model-failure-at", "2026-12-17T10:00:06Z", "--first-gateway-failure-at", "2026-12-17T10:00:08.5Z",
                    "--note", f"account {ACCOUNT} saw it"], aws=aws, now=lambda: NOW)
    assert code == 0
    [path] = list((tmp_path / "r").glob("*.json"))
    assert path.name == "2026-12-17T10-00-00Z-on.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["seconds_to_first_model_failure"] == 6.0 and doc["seconds_to_first_gateway_failure"] == 8.5
    assert ACCOUNT not in path.read_text(encoding="utf-8") and "arn:" not in path.read_text(encoding="utf-8")


def test_times_are_added_to_the_record_of_on_afterwards(tmp_path, capsys):
    env = tmp_path / "local.env"
    env.write_text("\n".join(f"{k}={v}" for k, v in ENV.items()) + "\n", encoding="utf-8")
    aws = cs.Aws(aq.PROFILE, "eu-north-1", runner=FakeIam())
    assert aq.main(["on", "--profile", "rl-breakglass", "--record", "--local-env", str(env), "--results", str(tmp_path / "r")],
                   aws=aws, now=lambda: NOW) == 0
    [path] = list((tmp_path / "r").glob("*.json"))
    assert "seconds_to_first_model_failure" not in json.loads(path.read_text(encoding="utf-8"))
    code = aq.main(["times", "--record-file", str(path), "--first-model-failure-at", "2026-12-17T10:00:06Z",
                    "--first-gateway-failure-at", "2026-12-17T10:00:08.5Z"])
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert code == 0 and doc["seconds_to_first_model_failure"] == 6.0 and doc["seconds_to_first_gateway_failure"] == 8.5
    assert doc["action"] == "on" and doc["quarantine_attached_after"] is True


def test_times_needs_a_record_of_on(tmp_path, capsys):
    assert aq.main(["times", "--record-file", str(tmp_path / "missing.json")]) == 1
    off = tmp_path / "off.json"
    off.write_text(json.dumps({"action": "off", "at": "2026-12-17T10:00:00Z"}), encoding="utf-8")
    assert aq.main(["times", "--record-file", str(off), "--first-model-failure-at", "2026-12-17T10:00:06Z"]) == 1
    assert "belong to the record of `on`" in capsys.readouterr().err


def test_a_failure_before_the_change_or_without_a_zone_is_refused():
    ns = type("A", (), {"first_model_failure_at": "2026-12-17T09:59:00Z", "first_gateway_failure_at": None, "note": None})
    with pytest.raises(aq.QuarantineError, match="before the change"):
        aq.record({"at": "2026-12-17T10:00:00Z"}, ns)
    ns.first_model_failure_at = "2026-12-17T10:00:06"
    with pytest.raises(aq.QuarantineError, match="no time zone"):
        aq.record({"at": "2026-12-17T10:00:00Z"}, ns)


def test_the_policy_arn_matches_the_terraform():
    main = (aq.ROOT / "infra" / "drills" / "main.tf").read_text(encoding="utf-8")
    assert f'quarantine_name = "{aq.POLICY_NAME}"' in main and f'quarantine_path = "{aq.POLICY_PATH}"' in main
