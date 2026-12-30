"""This repository's release.yml (ADR 0009): the gate stands before the package, one job has AWS access."""

from pathlib import Path

import yaml

from check_workflows import check_workflow

REPO = Path(__file__).resolve().parents[2]
TEXT = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
JOBS = yaml.safe_load(TEXT)["jobs"]


def test_it_passes_this_repositorys_checker():
    assert check_workflow("release.yml", TEXT) == []


def test_nothing_is_packaged_or_published_past_a_failed_release_check():
    assert JOBS["package"]["needs"] == "gate" and JOBS["publish"]["needs"] == "package"
    gate = JOBS["gate"]
    assert gate["steps"][-1]["run"] == "python tools/release_agent.py check --base origin/main"
    # no way around the check: no condition on the job or a step, nothing that ignores a failure
    assert "if" not in gate and not any("if" in step for step in gate["steps"])
    assert "continue-on-error" not in TEXT and "|| true" not in TEXT
    assert "if" not in JOBS["package"]


def test_only_publish_has_aws_access_and_it_waits_for_prod_on_main():
    with_token = [name for name, job in JOBS.items() if "id-token" in job.get("permissions", {})]
    assert with_token == ["publish"]
    publish = JOBS["publish"]
    assert publish["environment"] == "prod" and publish["if"] == "github.ref == 'refs/heads/main'"


def test_the_accepted_adr_names_the_job():
    adr = (REPO / "docs" / "adr" / "0009-publish-of-release-yml.md").read_text(encoding="utf-8")
    assert "Status: accepted" in adr and "`publish` of `.github/workflows/release.yml`" in adr
