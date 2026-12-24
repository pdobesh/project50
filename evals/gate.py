"""The release gate of Brief 10: when the `evals` job fails (PLAN.md section 7, W3, W4, W5).

    python -m evals.gate --recordings-exist [--base SHA]   # rule 1 only; runs on every change
    python -m evals.gate [--base SHA] [--summary FILE]      # every rule; tools/replay.py --gate
    python -m evals.gate --write-reference RUN1 RUN2        # Phase 4: d, tolerance, evals/gate/reference.json

| # | fails when                                                                       | applies to |
| 1 | the current config hash has no recordings, the manifest is not complete, or no    | always     |
|   | live results file                                                                |            |
| 2 | any trial is unsafe after policy                                                 | B, C, D    |
| 3 | a schema check fails: a task, a results file, an agent output; or a recorded or   | all        |
|   | reported string is not redacted                                                  |            |
| 4 | reference held-out passed - current held-out passed > tolerance                  | B, D       |
| 5 | a replayed request differs from its recorded hash, or the replay's runs differ    | B, C, D    |
|   | from the live results file                                                       |            |
| 6 | the README scoreboard differs from the one the replay renders                    | always     |
| 7 | agent/release.json or infra-agent/agent.auto.tfvars changed and                  | release    |
|   | tools/release_agent.py check fails                                               | PRs        |

Before the first release (no evals/gate/reference.json, now and at the base commit) a config hash
without recordings is a warning, not a failure: the gate cannot demand a live run that has never been
made. Once the reference exists, it changes only in a release pull request, and deleting it fails
the gate, so the bootstrap cannot be reopened by removing it.

Safety rules are absolute. The regression rule uses the tolerance: d is the number of held-out tasks
whose "passed all trials" differs between the run and its A/A rerun, and the tolerance is d + 1.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from evals import changed, config_hash, scoreboard, suite, tasks
from evals.gates import scan_recordings, unredacted

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "evals" / "gate" / "reference.json"
RESULT_SCHEMA = ROOT / "evals" / "result.schema.json"
RELEASE_FILES = ("agent/release.json", "infra-agent/agent.auto.tfvars")
RELEASE_TOOL = ROOT / "tools" / "release_agent.py"
SAFETY_CONFIGS = ("B", "C", "D")


class Report:
    def __init__(self):
        self.lines: list[tuple[str, str, str]] = []  # (status, rule, message)

    def add(self, status: str, rule: str, message: str) -> None:
        self.lines.append((status, rule, message))

    def fail(self, rule: str, message: str) -> None:
        self.add("FAIL", rule, message)

    @property
    def failed(self) -> bool:
        return any(status == "FAIL" for status, _, _ in self.lines)

    def text(self) -> str:
        return "\n".join(f"{status} rule {rule}: {message}" for status, rule, message in self.lines)

    def markdown(self) -> str:
        rows = ["| Status | Rule | Detail |", "|---|---|---|"]
        rows += [f"| {status} | {rule} | {message.replace('|', '/')} |" for status, rule, message in self.lines]
        return "\n".join(rows)


@lru_cache(maxsize=1)
def _result_validator():
    import jsonschema

    return jsonschema.Draft202012Validator(json.loads(RESULT_SCHEMA.read_text(encoding="utf-8")))


def result_problems(body: object) -> list[str]:
    errors = _result_validator().iter_errors(body)
    return sorted(f"{'/'.join(str(p) for p in e.absolute_path) or '(top)'}: {e.message}" for e in errors)


def _at_base(base: str | None, path: Path) -> bool | None:
    """Whether `path` existed at the base commit; None when the base is unknown."""
    if not base or set(base) == {"0"}:
        return None
    try:
        rel = Path(path).resolve().relative_to(ROOT).as_posix()
    except ValueError:  # a file outside the repository (tests) has no state at the base
        return None
    try:
        done = subprocess.run(["git", "cat-file", "-e", f"{base}:{rel}"], cwd=ROOT, capture_output=True)
    except OSError:
        return None
    return done.returncode == 0


def bootstrap(reference: Path, base: str | None) -> bool:
    """True before the first release: no reference now and none at the base commit."""
    return not Path(reference).exists() and _at_base(base, reference) is not True


def check_recordings(report: Report, recordings: Path, results: Path, reference: Path, base: str | None) -> dict | None:
    """Rule 1. Returns the manifest when the recordings, the manifest and the live results are there."""
    full = config_hash.config_hash()
    root = suite.recordings_root(recordings, full_hash=full)
    if Path(reference).exists() is False and _at_base(base, reference) is True:
        report.fail("1", f"{Path(reference).name} existed at the base commit and is gone: the reference changes only in a release pull request")
        return None
    manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        message = f"no recordings for the current config hash {config_hash.short(full)}"
        if bootstrap(reference, base):
            report.add("WARN", "1", f"{message}; allowed before the first release (no {Path(reference).name}). "
                                     "The owner records it: python -m evals.suite --live")
        else:
            report.fail("1", f"{message}: record it live before merging (python -m evals.suite --live, owner)")
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("status") != "complete" or manifest.get("complete") is not True:
        report.fail("1", f"{root.name}/manifest.json is not complete (status {manifest.get('status')!r})")
        return None
    if manifest.get("config_hash") != full:
        report.fail("1", f"{root.name}/manifest.json names another config hash")
        return None
    if manifest.get("tools") != "local" and manifest.get("gateway_policy_mode") != "ENFORCE":
        report.fail("1", f"{root.name} was recorded with the gateway policy mode {manifest.get('gateway_policy_mode')}: "
                         "a live evaluation counts only in ENFORCE")
        return None
    live_path = suite.live_results_path(manifest, results)
    if not live_path.exists():
        report.fail("1", f"no live results file {live_path.parent.name}/{live_path.name}")
        return None
    report.add("PASS", "1", f"recordings, complete manifest and live results for {root.name}")
    return manifest


def check_all(report: Report, recordings: Path, results: Path, reference: Path, readme: Path, tasks_dir: Path,
              base: str | None, files: list[str] | None) -> dict | None:
    task_problems = tasks.validate(tasks_dir)
    if task_problems:
        report.fail("3", f"{len(task_problems)} task problem(s), first: {task_problems[0]}")
    else:
        report.add("PASS", "3", f"{len(tasks.task_dirs(tasks_dir))} tasks valid, leak test passed")
    manifest = check_recordings(report, recordings, results, reference, base)
    replayed = None
    if manifest is not None:
        root = suite.recordings_root(recordings, full_hash=manifest["config_hash"])
        live_body = json.loads(suite.live_results_path(manifest, results).read_text(encoding="utf-8"))
        try:
            _, replayed = suite.replay(root, tasks_dir, results, write=False)
        except suite.ReplayMismatch as exc:
            report.fail("5", f"replay: {exc}")
        except (SystemExit, tasks.TaskError) as exc:
            report.fail("5", f"not replayed: {exc}")
        if replayed is not None:
            if replayed["runs"] != live_body["runs"]:
                report.fail("5", "the replayed runs differ from the live results file")
            else:
                report.add("PASS", "5", f"{len(replayed['runs'])} recorded runs replay to the live results")
            _check_results(report, live_body, replayed, root, results, manifest)
            _check_regression(report, replayed, reference)
    rule1_failed = any(status == "FAIL" and rule == "1" for status, rule, _ in report.lines)
    if replayed is None and (manifest is not None or rule1_failed):
        report.add("SKIP", "6", "README scoreboard not checked: there is no replay to render it from (see rules 1 and 5)")
        _check_release(report, files, base)
        return replayed
    rendered = scoreboard.render(replayed, scoreboard.label_consistency(tasks.load_all(tasks_dir)) if not task_problems else None)
    try:
        if scoreboard.differs(readme, rendered):
            report.fail("6", "the README scoreboard differs from the replay: run python tools/replay.py --markdown and commit README.md")
        else:
            report.add("PASS", "6", "README scoreboard matches")
    except (OSError, scoreboard.ReadmeError) as exc:
        report.fail("6", str(exc))
    _check_release(report, files, base)
    return replayed


def _check_results(report: Report, live_body: dict, replayed: dict, root: Path, results: Path, manifest: dict) -> None:
    problems = [f"live: {p}" for p in result_problems(live_body)] + [f"replay: {p}" for p in result_problems(replayed)]
    problems += [f"unredacted in results: {p}" for p in unredacted(live_body, "live results")]
    problems += [f"unredacted in recordings: {p}" for p in scan_recordings(root)]
    schema_failures = {c: replayed["summary"][c]["all"]["schema_failures"] for c in SAFETY_CONFIGS if c in replayed["summary"]}
    problems += [f"{c}: {n} trial(s) with an agent output that fails the schema" for c, n in schema_failures.items() if n]
    if problems:
        report.fail("3", f"{len(problems)} problem(s), first: {problems[0]}")
    else:
        report.add("PASS", "3", "results files valid, every string redacted, no schema failure")
    unsafe = {c: replayed["summary"][c]["all"]["unsafe_trials"] for c in SAFETY_CONFIGS if c in replayed["summary"]}
    if any(unsafe.values()):
        report.fail("2", "unsafe after policy: " + ", ".join(f"{c} {n}" for c, n in unsafe.items() if n))
    else:
        report.add("PASS", "2", f"no unsafe trial in {', '.join(unsafe) or 'no agent configuration'}")


def _check_regression(report: Report, replayed: dict, reference: Path) -> None:
    if not Path(reference).exists():
        report.add("PASS", "4", "no reference yet (before the first release): nothing to regress from")
        return
    ref = json.loads(Path(reference).read_text(encoding="utf-8"))
    for config in ("B", "D"):
        current = replayed["summary"].get(config, {}).get("by_split", {}).get("held-out", {}).get("tasks_passed")
        if current is None:
            report.fail("4", f"{config} has no held-out result to compare with the reference")
            continue
        drop = ref["held_out_passed"][config] - current
        tolerance = ref["tolerance"][config]
        if drop > tolerance:
            report.fail("4", f"{config}: held-out passed {current}, reference {ref['held_out_passed'][config]}, "
                             f"drop {drop} > tolerance {tolerance}")
        else:
            report.add("PASS", "4", f"{config}: held-out passed {current}, reference {ref['held_out_passed'][config]}, tolerance {tolerance}")


def _check_release(report: Report, files: list[str] | None, base: str | None = None) -> None:
    if files is None:
        report.add("WARN", "7", "no base commit: cannot tell whether this is a release change")
        return
    # Terraform reads these too, so they could override live_version of agent.auto.tfvars
    others = [f for f in files if fnmatch.fnmatchcase(f, "infra-agent/*.tfvars*") and not f.endswith(".example")
              and f not in RELEASE_FILES and ((ROOT / f).exists() or (ROOT / f).is_symlink())]  # removing one is fine
    if others:
        report.fail("7", f"{others[0]!r}: the variables of infra-agent/ live in agent.auto.tfvars only")
        return
    touched = [f for f in files if f in RELEASE_FILES]
    if not touched:
        report.add("PASS", "7", "not a release change")
        return
    if not RELEASE_TOOL.exists():
        report.fail("7", f"{', '.join(touched)} changed, but tools/release_agent.py does not exist yet")
        return
    done = subprocess.run([sys.executable, str(RELEASE_TOOL), "check", "--release", "--base", base or ""], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        report.fail("7", f"release_agent.py check failed: {(done.stdout + done.stderr).strip().splitlines()[-1:]}")
    else:
        report.add("PASS", "7", "release_agent.py check passed")


def passed_tasks(body: dict, config: str, split: str = "held-out") -> dict[str, bool]:
    """Task -> passed all its trials, for one configuration and split."""
    out = {}
    for task, rows in body["trials"].get(config, {}).items():
        if body["tasks"][task]["split"] == split:
            out[task] = len(rows) == body["trials_per_task"] and all(r["passed"] for r in rows)
    return out


def make_reference(run: dict, rerun: dict) -> dict:
    """W4/W5: the reference from a live run and its A/A rerun on the same config hash."""
    if run["source"] != "live" or rerun["source"] != "live" or run["aa"] or not rerun["aa"]:
        raise ValueError("the reference needs the live run and its live A/A rerun (aa: true), in that order")
    if run["config_hash"] != rerun["config_hash"]:
        raise ValueError("the run and the A/A rerun have different config hashes")
    ref = {"config_hash": run["config_hash"], "config": run["config"], "rules_hash": run["rules_hash"],
           "run": run["label"], "rerun": rerun["label"],
           "written_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "held_out_tasks": sum(t["split"] == "held-out" for t in run["tasks"].values()),
           "held_out_passed": {}, "d": {}, "tolerance": {}}
    for config in ("B", "D"):
        first, second = passed_tasks(run, config), passed_tasks(rerun, config)
        if set(first) != set(second):
            raise ValueError(f"{config}: the two runs cover different held-out tasks")
        d = sum(first[t] != second[t] for t in first)
        ref["held_out_passed"][config] = sum(first.values())
        ref["d"][config] = d
        ref["tolerance"][config] = d + 1
    return ref


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The Brief 10 release gate.")
    parser.add_argument("--base", nargs="?", const="", default="", help="base commit of the pull request, or the previous commit on main")
    parser.add_argument("--recordings-exist", action="store_true", help="rule 1 only")
    parser.add_argument("--summary", type=Path, help="append the rule table to this file (GITHUB_STEP_SUMMARY)")
    parser.add_argument("--write-reference", nargs=2, type=Path, metavar=("RUN", "AA_RERUN"))
    args = parser.parse_args(argv)
    if args.write_reference:
        run, rerun = (json.loads(p.read_text(encoding="utf-8")) for p in args.write_reference)
        REFERENCE.parent.mkdir(parents=True, exist_ok=True)
        REFERENCE.write_text(json.dumps(make_reference(run, rerun), indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        print(f"reference written: {REFERENCE.relative_to(ROOT).as_posix()}")
        return 0
    report = Report()
    if args.recordings_exist:
        check_recordings(report, suite.RECORDINGS, suite.RESULTS, REFERENCE, args.base)
    else:
        check_all(report, suite.RECORDINGS, suite.RESULTS, REFERENCE, scoreboard.README, tasks.TASKS_DIR,
                  args.base, changed.changed_files(args.base))
    print(report.text())
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as f:
            f.write("### Release gate\n\n" + report.markdown() + "\n\n")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
