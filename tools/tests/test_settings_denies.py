"""The owner-only commands of CLAUDE.md ("AWS") stay denied in .claude/settings.json, in every spelling
the tools accept, for Bash and PowerShell alike. A deny pattern is a glob: "*" matches any text."""

from __future__ import annotations

import json
import re
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

SETTINGS = Path(__file__).resolve().parents[2] / ".claude" / "settings.json"
PY = "python.exe"


def denies() -> dict[str, list[str]]:
    rules = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]["deny"]
    out: dict[str, list[str]] = {"Bash": [], "PowerShell": []}
    for rule in rules:
        m = re.fullmatch(r"(Bash|PowerShell)\((.*)\)", rule)
        if m:
            out[m.group(1)].append(m.group(2))
    return out


def denied(shell: str, command: str) -> bool:
    return any(fnmatchcase(command, pattern) for pattern in denies()[shell])


OWNER_ONLY = [
    f"{PY} tools/approve.py --profile rl-approver approve live-1 --shown x --reason y",
    f"{PY} tools/approve.py --profile=rl-approver list",
    f"{PY} tools/approve.py --prof rl-approver list",
    f"{PY} tools/approve.py --profile default approve live-1 --shown x --reason y",
    f"{PY} tools/approve.py --profile default reject live-1 --reason y",
    f"{PY} -m tools.approve --profile default approve live-1 --shown x --reason y",
    "aws.exe sts get-caller-identity --profile=rl-operator",
    "aws.exe sts get-caller-identity --profile=rl-apply",
    "AWS_DEFAULT_PROFILE=rl-approver aws.exe sts get-caller-identity",
    f"{PY} -c \"import boto3; boto3.Session(profile_name='rl-approver')\"",
    f"{PY} tools/open_pr.py live-1 --repo ../gitops",
    f"{PY} -m agent.propose c001",
    f"{PY} agent/propose.py c001",
    f"{PY} tools/kill_switch.py on",
    f"{PY} tools/kill_switch.py off --profile default",
    f"{PY} tools/kill_switch.py --profile default off",
    f'{PY} "tools/approve.py" approve live-1 --shown x --reason y',
    f'{PY} tools/approve.py "reject" live-1 --reason y',
    f'{PY} "tools/kill_switch.py" on',
    f"{PY} -m tools.apply infra-approval",
    f"{PY} tools/upload_evidence.py",
    "terraform.exe apply tfplan",
    "terraform -chdir=infra-approval apply",
    "terraform.exe -chdir=bootstrap destroy",
]

READ_ONLY = [
    f"{PY} tools/kill_switch.py status --profile default",
    "aws.exe sts get-caller-identity --profile default",
    f"{PY} tools/check_golden.py",
    f"{PY} -m pytest -q approval",
    f"{PY} -m pytest -q tools",
    "terraform.exe plan -lock=false",
]


@pytest.mark.parametrize("shell", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", OWNER_ONLY)
def test_owner_only_commands_are_denied(shell, command):
    assert denied(shell, command), f"{shell} would run: {command}"


@pytest.mark.parametrize("shell", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", READ_ONLY)
def test_read_only_checks_stay_allowed(shell, command):
    assert not denied(shell, command), f"{shell} denies a read-only check: {command}"


def test_every_bash_deny_has_a_powershell_twin():
    rules = denies()
    assert set(rules["Bash"]) - set(rules["PowerShell"]) <= {
        # spellings only Bash needs: PowerShell has its own for these paths
        "*.aws\\credentials*",
    } | {p for p in rules["Bash"] if p.startswith(("terraform ",))}
