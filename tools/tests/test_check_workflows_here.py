"""tools/check_workflows.py with this repository's own tables: one job with AWS access (ADR 0009).

Only `publish` of `release.yml` may hold `id-token: write` and assume an OIDC role, only `release.yml`
may name a secret (ACCOUNT_ID), and it starts by hand only. Everything else has no AWS access (ADR 0001).
test_check_workflows.py tests the rules for jobs with AWS access with project47's tables.
"""

import pytest

import check_workflows
from check_workflows import check_workflow

from test_check_workflows import GOOD, fill


def test_this_repository_lists_one_oidc_job_no_extra_write_and_one_secret():
    assert check_workflows.JOB_ROLES == {("release", "publish"): {check_workflows.DEPLOY_ROLE}}
    assert check_workflows.JOB_WRITES == {}
    assert check_workflows.SECRETS == {"release": {"ACCOUNT_ID"}}
    assert check_workflows.WORKFLOWS["release"] == {"workflow_dispatch"}


def test_project47s_terraform_workflow_fails_here():
    problems = check_workflow("terraform.yml", fill(GOOD["terraform"]))
    assert any("may not assume an OIDC role or hold `id-token: write` (only release.yml: publish)" in p
               for p in problems), problems
    assert any("secret `ACCOUNT_ID`" in p for p in problems), problems


def test_a_release_on_push_fails_here_and_the_same_started_by_hand_passes():
    text = fill(GOOD["release"])  # project47's: on push and by hand
    assert any("trigger `push` is not allowed" in p for p in check_workflow("release.yml", text))
    by_hand = text.replace('  push:\n    branches: [main]\n    paths: ["agent/**"]\n', "")
    assert by_hand != text and check_workflow("release.yml", by_hand) == []


def test_a_release_with_only_package_and_publish_fails():
    text = fill(GOOD["release"]).replace('  push:\n    branches: [main]\n    paths: ["agent/**"]\n', "")
    head, rest = text.split("  gate:\n")
    without_gate = head + "  package:\n" + rest.split("  package:\n")[1].replace("    needs: gate\n", "")
    assert "release_agent" not in without_gate and "  publish:\n    needs: package\n" in without_gate
    problems = check_workflow("release.yml", without_gate)
    assert len(problems) == 1 and "job publish: must depend" in problems[0], problems


@pytest.mark.parametrize("job", ["upload", "release-json"])
def test_no_other_job_of_the_release_may_hold_the_token(job):
    text = fill(GOOD["release"]).replace('  push:\n    branches: [main]\n    paths: ["agent/**"]\n', "")
    text = text.replace("  publish:\n    needs", f"  {job}:\n    needs")
    assert any("may not assume an OIDC role" in p for p in check_workflow("release.yml", text))


@pytest.mark.parametrize("name", ["agent", "package", "python"])
def test_the_workflows_without_aws_still_pass_here(name):
    assert check_workflow(f"{name}.yml", fill(GOOD[name])) == []
