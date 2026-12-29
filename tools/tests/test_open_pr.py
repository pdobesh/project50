"""tools/open_pr.py: the table and the evidence on fakes, git on a real temporary repository.

Nothing here reaches AWS or a remote. The proposal goes through the workflow's own functions
(validate, record), so the item looks exactly as it will after a real run.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from approval import record, validate
from approval.tests import fakes
from approval.tests.conftest import case_index, case_texts, cloud, live_body, make_proposal, validate_event  # noqa: F401 - fixtures
from rl_common import audit

sys.path.append(str(Path(__file__).resolve().parents[1]))
import approve  # noqa: E402
import open_pr  # noqa: E402

CTX = fakes.Context()


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path) -> Path:
    path = tmp_path / "fleet"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "lab@example.com")
    git(path, "config", "user.name", "lab")
    (path / "configmap.yaml").write_text("DATABASE_URL: postgres://db\n", encoding="utf-8")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "release v1")
    (path / "configmap.yaml").write_text("DB_URL: postgres://db\n", encoding="utf-8")
    git(path, "commit", "-q", "-am", "release v2 renames DATABASE_URL")
    return path


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def release_evidence(sha: str, profile: str = "k8s_release") -> str:
    return (
        f"# evidence profile={profile} host=ip-10-0-0-1 collected_at=2026-12-20T10:00:00Z (read-only)\n"
        "$ flux get kustomizations -A\n"
        f"flux-system   apps-shop   main@sha1:{sha}   False   False   Health check failed\n"
    )


def finished_proposal(cloud, sha: str, evidence_text: str, decision="approved", action="recorded_for_human", **changes) -> str:
    evidence_id, body = live_body(evidence_text)
    cloud["s3"].objects[(fakes.EVIDENCE_BUCKET, f"live/{evidence_id}.txt")] = body
    p = make_proposal([evidence_id], alert="ReleaseUnhealthy", root_cause="bad_release_config", action_class="propose_pr",
                      runbook_step=None, revert_commit=sha, summary="Revert the release.", **changes)
    result = validate.lambda_handler(validate_event(p, origin="live"), CTX)
    assert result["valid"], result["problems"]
    rec = result["record"]
    chain = audit.start()
    for event in (
        {"op": "received"},
        {"op": "decision", "decision": {"decision": decision, "shown_sha256": rec["shown_sha256"], "reason": "ok", "approver": "a"}},
        {"op": "outcome", "outcome": {"decision": decision, "action": action, "reason": "propose_pr"}, "decision": {"decision": decision}},
    ):
        chain = record.lambda_handler({**event, "record": rec, "chain": chain}, CTX)["chain"]
    return rec["proposal_id"]


def clients(cloud) -> approve.Clients:
    return approve.Clients(cloud["dynamodb"], cloud["s3"], fakes.FakeSFN(), fakes.ACCOUNT, "arn:aws:sts::111122223333:assumed-role/rl-approver/s")


def test_an_approved_revert_lands_on_its_own_branch_with_a_fixed_message(cloud, repo):
    sha = head(repo)
    pid = finished_proposal(cloud, sha, release_evidence(sha))
    assert open_pr.checked_commit(clients(cloud), pid) == sha
    branch = open_pr.prepare_revert(repo, sha, pid)
    assert branch == f"revert/{pid}"
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == branch
    assert (repo / "configmap.yaml").read_text(encoding="utf-8") == "DATABASE_URL: postgres://db\n"
    message = git(repo, "log", "-1", "--format=%B")
    assert message.startswith(f"Revert {sha[:12]}\n\nThis reverts commit {sha}.") and "Revert the release." not in message


@pytest.mark.parametrize("decision, action", [("approved", "none"), ("rejected", "recorded_for_human")])
def test_only_an_approved_proposal_recorded_for_a_human_counts(cloud, repo, decision, action):
    sha = head(repo)
    pid = finished_proposal(cloud, sha, release_evidence(sha), decision=decision, action=action)
    with pytest.raises(open_pr.OpenPrError, match="not approved and recorded"):
        open_pr.checked_commit(clients(cloud), pid)


@pytest.mark.parametrize("evidence", [
    pytest.param(lambda sha: release_evidence(sha, profile="node_kernel"), id="other-profile"),
    pytest.param(lambda sha: release_evidence(sha + "ab"), id="prefix-of-a-longer-hex"),
])
def test_a_sha_only_in_other_evidence_or_only_as_a_prefix_is_refused(cloud, repo, evidence):
    sha = head(repo)
    pid = finished_proposal(cloud, sha, evidence(sha))
    with pytest.raises(open_pr.OpenPrError, match="does not appear"):
        open_pr.checked_commit(clients(cloud), pid)


def test_changed_evidence_is_refused(cloud, repo):
    sha = head(repo)
    pid = finished_proposal(cloud, sha, release_evidence(sha))
    (key,) = [k for k in cloud["s3"].objects if k[1].startswith("live/")]
    cloud["s3"].objects[key] += b"\nchanged"
    with pytest.raises(open_pr.OpenPrError, match="evidence cannot be read"):
        open_pr.checked_commit(clients(cloud), pid)


def test_the_checkout_must_be_clean_and_hold_the_commit(repo):
    sha = head(repo)
    (repo / "configmap.yaml").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(open_pr.OpenPrError, match="uncommitted"):
        open_pr.prepare_revert(repo, sha, "live-x")
    git(repo, "checkout", "--", ".")
    with pytest.raises(open_pr.OpenPrError, match="not a commit"):
        open_pr.prepare_revert(repo, "0" * 40, "live-x")
    root = git(repo, "rev-list", "--max-parents=0", "HEAD").strip()
    with pytest.raises(open_pr.OpenPrError, match="merge commit or a root commit"):
        open_pr.prepare_revert(repo, root, "live-x")


def test_a_commit_off_the_current_branch_is_refused(repo):
    git(repo, "switch", "-q", "-c", "side")
    (repo / "other.yaml").write_text("x\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "side change")
    side = head(repo)
    git(repo, "switch", "-q", "main")
    with pytest.raises(open_pr.OpenPrError, match="not an ancestor"):
        open_pr.prepare_revert(repo, side, "live-x")


def test_a_conflicting_revert_leaves_the_checkout_as_it_was(repo):
    target = head(repo)
    (repo / "configmap.yaml").write_text("DB_URL: postgres://db2\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "later change on the same line")
    before = head(repo)
    with pytest.raises(open_pr.OpenPrError, match="conflicts"):
        open_pr.prepare_revert(repo, target, "live-x")
    assert head(repo) == before and git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"
    assert git(repo, "status", "--porcelain") == "" and "revert/live-x" not in git(repo, "branch")


def test_main_pushes_nothing_and_prints_the_commands(cloud, repo, capsys):
    sha = head(repo)
    pid = finished_proposal(cloud, sha, release_evidence(sha))
    assert open_pr.main([pid, "--repo", str(repo)], connect=lambda profile: clients(cloud)) == 0
    out = capsys.readouterr().out
    assert f"git -C {repo} push -u origin revert/{pid}" in out
    assert git(repo, "remote") == ""
    assert open_pr.main(["../x", "--repo", str(repo)], connect=lambda profile: clients(cloud)) == 1


def test_a_detached_head_is_refused_before_anything_changes(repo):
    sha = head(repo)
    git(repo, "switch", "-q", "--detach", sha)
    with pytest.raises(open_pr.OpenPrError, match="detached HEAD"):
        open_pr.prepare_revert(repo, sha, "live-x")
    assert git(repo, "status", "--porcelain") == "" and "revert/live-x" not in git(repo, "branch")

