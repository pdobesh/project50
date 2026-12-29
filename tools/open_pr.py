"""Prepare the revert a propose_pr asked for, in a local checkout of the GitOps repository (brief OPTIONAL).

Owner only, after the workflow recorded the proposal for a human:

    python tools/open_pr.py <proposal id> --repo <path to the GitOps checkout>

It does exactly one kind of change: `git revert` of the commit in the proposal's revert_commit, and
only if all of these hold:
  - the proposal ended as recorded_for_human after an approval (status DONE in rl-proposals);
  - its action class is propose_pr and revert_commit is a full 40-character SHA;
  - that SHA appears, as a whole word, in a k8s_release evidence item of the proposal, read again
    from the evidence bucket and checked against its ID;
  - the checkout is clean, the commit is an ancestor of HEAD and is not a merge commit;
  - the revert applies without a conflict.

The revert goes onto a new branch revert/<proposal id> with a fixed commit message. Nothing the
model wrote (summary, patch, message) reaches the repository. Nothing is pushed: the tool prints the
commands for the owner to push and open the pull request.

The profile comes from --profile (default rl-approver: it reads the table and the evidence).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import approve  # noqa: E402
from approve import ApproveError, Clients  # noqa: E402

from rl_common import evidence_store  # noqa: E402
from rl_common.sanitize import sanitize  # noqa: E402

SHA = re.compile(r"[0-9a-f]{40}")
CHANGE_PROFILES = {"k8s_release"}  # the evidence that lists commits of the GitOps repository
HEADER = re.compile(r"# evidence profile=([a-z0-9_]+)\b")


class OpenPrError(Exception):
    """A refusal: printed, exit 1. The checkout is left as it was."""


def checked_commit(clients: Clients, proposal_id: str) -> str:
    """The SHA to revert, after every check against the table and the evidence."""
    try:
        item = approve.item_of(clients, proposal_id)
        record = approve._record(item)
    except ApproveError as exc:
        raise OpenPrError(str(exc)) from None
    status = item.get("status", {}).get("S")
    outcome = _json(item, "outcome")
    decision = _json(item, "decision")
    if status != "DONE" or outcome.get("action") != "recorded_for_human" or decision.get("decision") != "approved":
        raise OpenPrError(f"the proposal was not approved and recorded for a human (status {sanitize(str(status))})")
    if record.get("action_class") != "propose_pr":
        raise OpenPrError("the proposal is not a propose_pr")
    sha = record.get("revert_commit")
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise OpenPrError("revert_commit is not a full 40-character SHA")
    try:
        texts = evidence_store.read(record.get("origin"), record.get("evidence", []), approve._s3_reader(clients))
    except evidence_store.EvidenceError as exc:
        raise OpenPrError(f"the evidence cannot be read: {sanitize(exc.reason)}") from None
    word = re.compile(rf"(?<![0-9a-f]){sha}(?![0-9a-f])")
    if not any(_profile(text) in CHANGE_PROFILES and word.search(text) for text in texts):
        raise OpenPrError(f"{sha[:12]} does not appear in the proposal's {'/'.join(sorted(CHANGE_PROFILES))} evidence")
    return sha


def prepare_revert(repo: Path, sha: str, proposal_id: str, git=None) -> str:
    """Create revert/<proposal id> with the revert of sha. Returns the branch name."""
    git = git or _git(repo)
    if git("status", "--porcelain").strip():
        raise OpenPrError("the checkout has uncommitted changes")
    if git("cat-file", "-t", sha, check=False).strip() != "commit":
        raise OpenPrError(f"{sha[:12]} is not a commit in this checkout")
    if len(git("rev-list", "--parents", "-n", "1", sha).split()) != 2:
        raise OpenPrError(f"{sha[:12]} is a merge commit or a root commit; revert it by hand")
    if git("merge-base", "--is-ancestor", sha, "HEAD", check=False, returncode=True) != 0:
        raise OpenPrError(f"{sha[:12]} is not an ancestor of HEAD")
    branch = f"revert/{proposal_id}"
    if git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).strip():
        raise OpenPrError(f"the branch {branch} already exists")
    start = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    if start == "HEAD":
        raise OpenPrError("the checkout is on a detached HEAD; switch to the branch the pull request will target")
    git("switch", "-c", branch)
    if git("revert", "--no-commit", sha, check=False, returncode=True) != 0:
        git("revert", "--abort", check=False)
        git("switch", start)
        git("branch", "-D", branch)
        raise OpenPrError(f"the revert of {sha[:12]} conflicts; nothing was changed")
    message = f"Revert {sha[:12]}\n\nThis reverts commit {sha}.\n\nProposal {proposal_id}: approved in rl-approval and recorded for a human.\n"
    git("commit", "--quiet", "-m", message)
    return branch


def _json(item: dict, name: str) -> dict:
    try:
        value = json.loads(item.get(name, {}).get("S", "{}"))
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _profile(text: str) -> str | None:
    match = HEADER.match(text)
    return match.group(1) if match else None


def _git(repo: Path):
    def run(*args: str, check: bool = True, returncode: bool = False):
        result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
        if returncode:
            return result.returncode
        if check and result.returncode != 0:
            raise OpenPrError(f"git {args[0]} failed: {sanitize(result.stderr.strip())[:300]}")
        return result.stdout

    return run


def main(argv: list[str] | None = None, connect=Clients.connect) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("proposal_id")
    parser.add_argument("--repo", required=True, type=Path, help="a local checkout of the GitOps repository")
    parser.add_argument("--profile", default=approve.DEFAULT_PROFILE)
    args = parser.parse_args(argv)
    try:
        sha = checked_commit(connect(args.profile), args.proposal_id)
        branch = prepare_revert(args.repo, sha, args.proposal_id)
    except OpenPrError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    print(f"created {branch} with the revert of {sha}. Review it, then:")
    print(f"  git -C {args.repo} push -u origin {branch}")
    print(f"  gh pr create --head {branch} --title \"Revert {sha[:12]}\" --body \"Proposal {args.proposal_id}\"")
    return 0


if __name__ == "__main__":
    sys.exit(main())
