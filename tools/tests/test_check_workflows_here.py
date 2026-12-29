"""tools/check_workflows.py with this repository's own tables: CI has no AWS access (ADR 0001).

No job may hold `id-token: write` or assume an OIDC role, no workflow may name a secret, and project47's
`release` workflow is unknown here. test_check_workflows.py tests the rules for jobs with AWS access
with project47's tables.
"""

import pytest

import check_workflows
from check_workflows import check_workflow

from test_check_workflows import GOOD, fill


def test_this_repository_lists_no_oidc_job_no_extra_write_and_no_secret():
    assert check_workflows.JOB_ROLES == {}
    assert check_workflows.JOB_WRITES == {}
    assert check_workflows.SECRETS == {}
    assert "release" not in check_workflows.WORKFLOWS


@pytest.mark.parametrize("name", ["terraform", "release"])
def test_project47s_oidc_workflows_fail_here(name):
    problems = check_workflow(f"{name}.yml", fill(GOOD[name]))
    if name == "release":
        assert any("unknown workflow 'release'" in p for p in problems), problems
    assert any("may not assume an OIDC role or hold `id-token: write` (only none: CI has no AWS access" in p
               for p in problems), problems
    assert any("secret `ACCOUNT_ID`" in p for p in problems), problems


@pytest.mark.parametrize("name", ["agent", "package", "python"])
def test_the_workflows_without_aws_still_pass_here(name):
    assert check_workflow(f"{name}.yml", fill(GOOD[name])) == []
