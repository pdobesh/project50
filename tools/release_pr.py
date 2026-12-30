#!/usr/bin/env python3
"""Turn the `release-json` of a published agent zip into the release pull request (PLAN.md, decisions
P4 and T6; docs/release.md, steps 3 and 4). Three commands.

In `release.yml`, a job without AWS access (`publish` may not upload an artifact):

    RELEASE_JSON='...' python tools/release_pr.py write-artifact --out release-json

On a laptop, with the project's Python, as the owner or as Claude with the owner's `gh` login (a pull
request opened with the workflow token would not start the workflows, so the required check `evals` would
not run):

    python tools/release_pr.py 12345678901 --version 1.0.0    # run ID of the release.yml run
    python tools/release_pr.py open 1.0.0                     # after the security gate

The first downloads the artifact `release-json` of that run, checks it (tools/release_json.py), refuses a
run that did not publish a commit of `origin/main`, makes the branch `release/<version>` from `origin/main`
and runs `tools/release_agent.py package` there, which writes `agent/release.json` and the CHANGELOG row.
The files are staged, not committed: the security gate runs on them (CLAUDE.md). When package refuses,
nothing is written and the branch is removed. A later release with a new config hash also moves the
reference (`--reference-rerun <its A/A results file>`).

The second commits the staged files, runs `release_agent.py check --release`, pushes the branch and opens
the pull request. Nothing is pushed when the check fails. After the merge the owner applies `infra-agent/`,
which makes the new runtime version; `live` moves with the next pull request.

The first release also brings `infra-agent/agent.auto.tfvars` into the repository (platform_version and the
live_version that AWS serves now): write it on the release branch and `git add` it before `open`. Later
releases must not change it.

It never touches a branch other than `release/<version>` (except to go back when package refuses) and
never uses a force.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_json import SEMANTIC, validate, validate_committed  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
TARGET = "agent/release.json"
CHANGELOG = "agent/CHANGELOG.md"
REFERENCE = "evals/gate/reference.json"
README = "README.md"
TFVARS = "infra-agent/agent.auto.tfvars"  # part of the first release only, the one that creates it
RELEASE_FILES = (TARGET, CHANGELOG, REFERENCE, README)  # and, for the first release, TFVARS
RUN_ID = re.compile(r"[0-9]{6,20}")


class Failure(Exception):
    pass


def write_artifact(args, env) -> int:
    try:
        release = json.loads(env.get("RELEASE_JSON", ""))
    except json.JSONDecodeError as error:
        raise Failure("RELEASE_JSON is not JSON") from error
    problems = validate(release)
    if problems:
        raise Failure("release.json is not valid: " + "; ".join(problems))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "release.json").write_text(json.dumps(release, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {out / 'release.json'} for release {release['version']}")
    return 0


def git(*args: str, run=subprocess.run, cwd: Path = REPO) -> str:
    proc = run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise Failure(f"git {args[0]} failed: {proc.stderr.strip()[:300]}")
    return proc.stdout.strip()


def gh(*args: str, run=subprocess.run) -> str:
    proc = run(["gh", *args], cwd=REPO, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise Failure(f"gh {args[0]} {args[1]} failed: {proc.stderr.strip()[:300]}")
    return proc.stdout.strip()


def body(release: dict, run_id: str) -> str:
    return (
        f"Release `{release['version']}` of the agent zip, published by release.yml run {run_id}.\n\n"
        "## What merging does\n"
        "Nothing is applied by itself. After the merge the owner plans and applies `infra-agent/` with this "
        "`agent/release.json`: the plan must show the runtime updated in place (a new runtime version) and "
        "nothing else. The endpoint `live` stays on `live_version`; moving it is the next pull request "
        "(decision T6).\n\n"
        f"- build: `{release['build']}`\n"
        f"- commit: `{release['git_sha']}`\n"
        f"- zip SHA-256: `{release['zip_sha256']}`\n"
        f"- S3: `{release['s3_key']}`, version `{release['s3_version_id']}`\n"
        f"- config hash: `{release['config_hash']}`\n"
        f"- evaluated: `{release['results']}`\n"
        f"- prompt hash: `{release['prompt_hash']}`\n"
        f"- model: `{release['model_id']}`\n\n"
        "Opened with `tools/release_pr.py`.\n"
    )


def python(*args: str, run=subprocess.run) -> None:
    """A tool of this repository, with this interpreter; its output goes into the failure."""
    proc = run([sys.executable, *args], cwd=REPO, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise Failure(f"{' '.join(a for a in args if a != '-I')[:80]} failed:\n{(proc.stdout + proc.stderr).strip()[-3000:]}")
    if proc.stdout.strip():
        print(proc.stdout.strip())


def release_tool(*args: str, run=subprocess.run) -> None:
    python("-I", str(REPO / "tools" / "release_agent.py"), *args, run=run)


def committed_release() -> dict:
    try:
        release = json.loads((REPO / TARGET).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise Failure(f"no readable {TARGET}") from error
    problems = validate_committed(release)
    if problems:
        raise Failure(f"{TARGET} is not valid: " + "; ".join(problems))
    return release


def prepare(args, env, run=subprocess.run) -> int:
    run_id, version = args.run_id, args.version
    if not RUN_ID.fullmatch(run_id):
        raise Failure("the run ID is a number such as 12345678901")
    if not SEMANTIC.fullmatch(version):
        raise Failure("--version is MAJOR.MINOR.PATCH, such as 1.0.0")
    git("fetch", "origin", "main", run=run)
    if git("status", "--porcelain", "--untracked-files=no", run=run):
        raise Failure("the working tree has changes: commit or stash them first")
    info = json.loads(gh("run", "view", run_id, "--json", "workflowName,headBranch,conclusion", run=run) or "{}")
    if (info.get("workflowName"), info.get("headBranch"), info.get("conclusion")) != ("release", "main", "success"):
        raise Failure("that run is not a successful run of release.yml on main")
    with tempfile.TemporaryDirectory() as folder:
        gh("run", "download", run_id, "--name", "release-json", "--dir", folder, run=run)
        path = Path(folder) / "release.json"
        try:
            artifact = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise Failure("the artifact release-json holds no readable release.json") from error
        problems = validate(artifact)
        if problems:
            raise Failure("release.json is not valid: " + "; ".join(problems))
        if artifact["published_by_run"] != run_id:
            raise Failure("release.json was published by another run than the one given")
        on_main = git("rev-parse", "origin/main", run=run)
        if artifact["git_sha"] != on_main:
            try:
                git("merge-base", "--is-ancestor", artifact["git_sha"], "origin/main", run=run)
            except Failure as error:
                raise Failure("the commit of the release is not on origin/main") from error
        branch = f"release/{version}"
        git("switch", "--create", branch, "origin/main", run=run)
        package = ["package", "--version", version, "--release-json", str(path), "--base", "origin/main"]
        try:
            release_tool(*package, *(["--major"] if args.major else []), run=run)
        except Failure:  # package wrote nothing: leave no empty branch behind
            git("switch", "-", run=run)
            git("branch", "--delete", branch, run=run)
            raise
    release = committed_release()
    files = [TARGET, CHANGELOG]
    if args.reference_rerun:
        python("-m", "evals.gate", "--write-reference", release["results"], args.reference_rerun, run=run)
        python(str(REPO / "tools" / "replay.py"), "--markdown", run=run)
        files += [REFERENCE, README]
    git("add", *files, run=run)
    print(f"staged on {branch}, not committed. Run the security gate, then: python tools/release_pr.py open {version}")
    return 0


def open_pr(args, env, run=subprocess.run) -> int:
    version = args.version
    branch = f"release/{version}"
    if not SEMANTIC.fullmatch(version) or git("rev-parse", "--abbrev-ref", "HEAD", run=run) != branch:
        raise Failure(f"run this on the branch release/<version> that the first command made (asked for {version!r})")
    release = committed_release()
    if release["version"] != version:
        raise Failure(f"{TARGET} holds release {release['version']}, not {version}")
    if git("diff", "--name-only", run=run):
        raise Failure("there are unstaged changes: the security gate has to see what is committed")
    staged = git("diff", "--cached", "--name-only", run=run).splitlines()
    git("fetch", "origin", "main", run=run)
    # Terraform has no default for live_version and platform_version, so the file has to arrive with the first
    # release: a pull request of its own would fail gate rule 7 while there is no agent/release.json.
    first_pin = not git("ls-tree", "--name-only", "origin/main", "--", TFVARS, run=run)
    other = sorted(set(staged) - set(RELEASE_FILES) - ({TFVARS} if first_pin else set()))
    if other:
        raise Failure("staged files that are no part of a release: " + ", ".join(other))
    if first_pin and TFVARS not in staged and not git("ls-tree", "--name-only", "HEAD", "--", TFVARS, run=run):
        raise Failure(f"the first release brings {TFVARS}: write platform_version and the live_version that "
                      "live serves now, then git add it")
    run_id = release["published_by_run"]
    if staged:
        git("commit", "--message", f"Release {version} of the agent zip\n\nrelease.yml run {run_id}.", run=run)
    release_tool("check", "--release", "--base", "origin/main", run=run)
    git("push", "--set-upstream", "origin", branch, run=run)
    url = gh("pr", "create", "--base", "main", "--head", branch,
             "--title", f"Release {version} of the agent zip", "--body", body(release, run_id), run=run)
    print(url)
    return 0


def main(argv: list[str], env=os.environ, run=subprocess.run) -> int:
    if argv and argv[0] == "write-artifact":
        top = argparse.ArgumentParser(prog="release_pr.py write-artifact")
        top.add_argument("--out", required=True)
        args = top.parse_args(argv[1:])
        handler = lambda: write_artifact(args, dict(env))  # noqa: E731
    elif argv and argv[0] == "open":
        top = argparse.ArgumentParser(prog="release_pr.py open")
        top.add_argument("version", help="the version of the branch release/<version>")
        args = top.parse_args(argv[1:])
        handler = lambda: open_pr(args, dict(env), run)  # noqa: E731
    else:
        top = argparse.ArgumentParser(description=__doc__.splitlines()[0])
        top.add_argument("run_id", help="run ID of the release.yml run that published the zip")
        top.add_argument("--version", required=True, help="MAJOR.MINOR.PATCH (PLAN.md V6)")
        top.add_argument("--major", action="store_true", help="the output schema or the tool contract changed")
        top.add_argument("--reference-rerun", metavar="AA_RESULTS",
                         help="write the reference from this release's run and this A/A rerun, and render the README")
        args = top.parse_args(argv)
        handler = lambda: prepare(args, dict(env), run)  # noqa: E731
    try:
        return handler()
    except Failure as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
