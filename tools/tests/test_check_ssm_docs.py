"""tools/check_ssm_docs.py on a fake SSM client (PLAN.md, Phase 2). Nothing here reaches AWS."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from approval import ssm_rules
from approval.tests import fakes

sys.path.append(str(Path(__file__).resolve().parents[1]))
import check_ssm_docs  # noqa: E402

RUNBOOK = ssm_rules.load(ssm_rules.repository_documents()["rl-runbook"])


class FakeSSM:
    def __init__(self, documents: dict[str, dict], refuse: str | None = None):
        self.documents = {
            name: {"content": json.dumps(content), "default": "1", "latest": "1", "shared": [], "status": "Active"}
            for name, content in documents.items()
        }
        self.refuse = refuse
        self.calls: list[str] = []

    def _gate(self, operation: str) -> None:
        self.calls.append(operation)
        if self.refuse == operation:
            raise fakes.AwsError("AccessDeniedException")

    def list_documents(self, **kwargs):
        self._gate("list_documents")
        assert kwargs["Filters"] == [{"Key": "Owner", "Values": ["Self"]}]
        names = sorted(self.documents) + ["AWS-ignored-by-prefix"]
        if "NextToken" not in kwargs:
            return {"DocumentIdentifiers": [{"Name": n} for n in names[:1]], "NextToken": "page-2"}
        return {"DocumentIdentifiers": [{"Name": n} for n in names[1:]]}

    def describe_document(self, Name):
        self._gate("describe_document")
        d = self.documents[Name]
        return {"Document": {"Name": Name, "DefaultVersion": d["default"], "LatestVersion": d["latest"], "Status": d["status"]}}

    def get_document(self, Name, DocumentFormat):
        self._gate("get_document")
        assert DocumentFormat == "JSON"
        return {"Content": self.documents[Name]["content"]}

    def describe_document_permission(self, Name, PermissionType):
        self._gate("describe_document_permission")
        assert PermissionType == "Share"
        return {"AccountIds": self.documents[Name]["shared"], "AccountSharingInfoList": []}


def run(ssm, local=None, require_all=False) -> tuple[int, list[str]]:
    lines: list[str] = []
    code = check_ssm_docs.run(ssm, {"rl-runbook": RUNBOOK} if local is None else local, require_all, out=lines.append)
    return code, lines


def test_the_deployed_runbook_equal_to_the_file_passes():
    code, lines = run(FakeSSM({"rl-runbook": RUNBOOK}))
    assert (code, lines) == (0, ["ok   rl-runbook"])


def test_an_open_parameter_in_the_deployed_document_fails_even_if_the_file_is_safe():
    deployed = copy.deepcopy(RUNBOOK)
    del deployed["parameters"]["Step"]["allowedValues"]
    code, lines = run(FakeSSM({"rl-runbook": deployed}))
    assert code == 1
    assert any("Step" in line for line in lines)
    assert "FAIL rl-runbook: the deployed content differs from the repository file" in lines


def test_a_changed_script_fails_as_a_difference():
    deployed = copy.deepcopy(RUNBOOK)
    deployed["mainSteps"][0]["inputs"]["runCommand"].append("echo extra")
    code, lines = run(FakeSSM({"rl-runbook": deployed}))
    assert code == 1 and lines == ["FAIL rl-runbook: the deployed content differs from the repository file"]


def test_an_older_default_version_fails():
    ssm = FakeSSM({"rl-runbook": RUNBOOK})
    ssm.documents["rl-runbook"].update(default="1", latest="2")
    code, lines = run(ssm)
    assert code == 1 and lines == ["FAIL rl-runbook: default version 1 is not the latest version 2"]


@pytest.mark.parametrize("shared, word", [(["all"], "everybody"), (["123456789012"], "another account")])
def test_a_shared_document_fails(shared, word):
    ssm = FakeSSM({"rl-runbook": RUNBOOK})
    ssm.documents["rl-runbook"]["shared"] = shared
    code, lines = run(ssm)
    assert code == 1 and lines == [f"FAIL rl-runbook: shared with {word}"]


def test_a_deployed_rl_document_missing_from_the_repository_fails():
    code, lines = run(FakeSSM({"rl-runbook": RUNBOOK, "rl-handmade": RUNBOOK}))
    assert code == 1
    assert "FAIL rl-handmade: deployed, but this repository has no ssm/rl-handmade.yaml, so nothing tested it" in lines


def test_a_repository_document_that_is_not_deployed_is_a_note_unless_required():
    assert run(FakeSSM({})) == (0, ["note rl-runbook: in this repository, not deployed"])
    assert run(FakeSSM({}), require_all=True) == (1, ["FAIL rl-runbook: in this repository, not deployed"])


@pytest.mark.parametrize("operation", ["list_documents", "describe_document", "get_document", "describe_document_permission"])
def test_a_refused_call_is_exit_2_not_a_pass(operation):
    code, lines = run(FakeSSM({"rl-runbook": RUNBOOK}, refuse=operation))
    assert code == 2 and "AccessDeniedException" in lines[-1]


def test_main_reads_the_repository_files_and_uses_the_profile():
    seen = {}

    def factory(profile):
        seen["profile"] = profile
        return FakeSSM({"rl-runbook": RUNBOOK})

    assert check_ssm_docs.main(["--profile", "rl-plan"], client_factory=factory) == 0
    assert seen == {"profile": "rl-plan"}
