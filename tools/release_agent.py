"""The release tool of Brief 10 (PLAN.md V1, V5, V6, Phase 6). Today: `check` only.

    python tools/release_agent.py check             # may the current tree be packaged? exit 0 yes, 1 no
    python tools/release_agent.py check --release   # is this a complete release? (gate rule 7)

`check` is offline: no AWS, no network, boto3 blocked. It passes only when all of these hold:
  1. the tracked files have no uncommitted change (the hash is the hash of a commit);
  2. the current config hash has recordings with a complete manifest and a live results file, and
     every gate rule passes on them (evals.gate; rule 7 is this check, so it is not run again);
     the bootstrap warning of rule 1 is not enough here: a release needs a real live run;
  3. evals/gate/reference.json exists and names the current config hash (W5: a release pull request
     moves the reference to what it releases);
  4. agent/release.json (required with --release, checked whenever it exists): version is
     MAJOR.MINOR.PATCH, config_hash is the current hash, results names the live results file of
     that hash, and agent/CHANGELOG.md has a row for the version with the short config hash;
  5. with --release or a release.json: if infra-agent/agent.auto.tfvars sets live_version,
     release.json must have the same runtime_version (V2: `live` moves only to a released version).

Without --release a pass only says that the current hash may be packaged; it is not a release. The
gate runs `check --release` on every pull request that changes agent/release.json or
infra-agent/agent.auto.tfvars (rule 7), so neither can change without a complete release.

`package` (the deterministic arm64 zip and agent/release.json) and `verify` (one control task on the
endpoint `live`, comparing the config hash it reports) need Brief 7's agent package and Runtime;
they come in Phase 6.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE_FILE = ROOT / "agent" / "release.json"
CHANGELOG = ROOT / "agent" / "CHANGELOG.md"
TFVARS = ROOT / "infra-agent" / "agent.auto.tfvars"
VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
LIVE_VERSION = re.compile(r'^\s*live_version\s*=\s*"([^"]*)"\s*$', re.M)


def block_aws_sdk() -> None:
    for name in ("boto3", "botocore"):
        sys.modules[name] = None


def tracked_changes(cwd: Path = ROOT) -> list[str] | None:
    """Tracked files with uncommitted changes; None when git cannot tell."""
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=cwd,
                             capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return [line[3:] for line in out.splitlines() if line.strip()]


def changelog_rows(path: Path) -> list[list[str]]:
    if not Path(path).exists():
        return []
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.startswith("|") and not set(line) <= set("|-: "):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    return rows


def check(recordings: Path, results: Path, reference: Path, readme: Path, tasks_dir: Path,
          release_file: Path = RELEASE_FILE, changelog: Path = CHANGELOG, tfvars: Path = TFVARS,
          changes=tracked_changes, require_release: bool = False) -> list[str]:
    """Every reason not to release; empty when the release may go ahead."""
    from evals import config_hash, gate, suite

    problems = []
    dirty = changes()
    if dirty is None:
        problems.append("git cannot tell whether the tracked files are committed")
    elif dirty:
        problems.append(f"uncommitted changes in {len(dirty)} tracked file(s), first: {dirty[0]}")
    report = gate.Report()
    gate.check_all(report, recordings, results, reference, readme, tasks_dir, None, [])
    for status, rule, message in report.lines:
        if status == "FAIL" or (rule == "1" and status != "PASS"):
            problems.append(f"gate rule {rule}: {message}")
    full = config_hash.config_hash()
    short = config_hash.short(full)
    if not Path(reference).exists():
        problems.append(f"no {Path(reference).name}: write it from the run and its A/A rerun (python -m evals.gate --write-reference)")
    elif json.loads(Path(reference).read_text(encoding="utf-8")).get("config_hash") != full:
        problems.append(f"{Path(reference).name} names another config hash than {short}")
    release = None
    if require_release and not Path(release_file).exists():
        problems.append(f"no {Path(release_file).name}: a release change needs it (python tools/release_agent.py package, Phase 6)")
    if Path(release_file).exists():
        release = json.loads(Path(release_file).read_text(encoding="utf-8"))
        version = str(release.get("version", ""))
        if not VERSION.match(version):
            problems.append(f"release.json: version {version!r} is not MAJOR.MINOR.PATCH")
        if release.get("config_hash") != full:
            problems.append(f"release.json: config_hash is not the current hash {short}")
        manifest_path = suite.recordings_root(recordings, full_hash=full) / "manifest.json"
        if manifest_path.exists():
            live = suite.live_results_path(json.loads(manifest_path.read_text(encoding="utf-8")), results)
            if release.get("results") != f"evals/results/{live.parent.name}/{live.name}":
                problems.append(f"release.json: results is not evals/results/{live.parent.name}/{live.name}")
        rows = [r for r in changelog_rows(changelog) if r and r[0] == version]
        if not rows:
            problems.append(f"{Path(changelog).name}: no row for version {version}")
        elif len(rows[0]) < 3 or rows[0][2] != short:
            problems.append(f"{Path(changelog).name}: the row of {version} does not name {short}")
    if (require_release or release is not None) and Path(tfvars).exists():
        match = LIVE_VERSION.search(Path(tfvars).read_text(encoding="utf-8"))
        runtime = (release or {}).get("runtime_version")
        if match and (runtime is None or match.group(1) != str(runtime)):
            problems.append(f"{Path(tfvars).name}: live_version {match.group(1)!r} is not the released runtime_version {runtime!r}")
    return problems


def main(argv: list[str] | None = None) -> int:
    block_aws_sdk()
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from evals import config_hash, gate, scoreboard, suite, tasks

    parser = argparse.ArgumentParser(description="Release checks for the triage agent. Offline.")
    parser.add_argument("command", choices=["check"])
    parser.add_argument("--release", action="store_true", help="require agent/release.json and its agreement with live_version")
    args = parser.parse_args(argv)
    problems = check(suite.RECORDINGS, suite.RESULTS, gate.REFERENCE, scoreboard.README, tasks.TASKS_DIR,
                     require_release=args.release)
    short = config_hash.short(config_hash.config_hash())
    if problems:
        print(f"release check FAILED for {short}:")
        print("\n".join(f"- {p}" for p in problems))
        return 1
    print(f"release check passed for {short}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
