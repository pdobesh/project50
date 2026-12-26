"""The release tool of Brief 10 (PLAN.md V1, V5, V6, Phase 6): `check`, `package` and `verify`.

    python tools/release_agent.py check             # may the current tree be packaged? exit 0 yes, 1 no
    python tools/release_agent.py check --release --base origin/main   # is this a complete release? (gate rule 7)

`check` is offline: the network is forbidden (evals/offline.py). It passes only when all of these hold:
  1. the tracked files have no uncommitted change (the hash is the hash of a commit);
  2. the current config hash has recordings with a complete manifest and a live results file, and
     every gate rule passes on them (evals.gate, as a release change: the grades of the live file must
     equal the replayed ones; rule 7 is this check, so it is not run again);
     the bootstrap warning of rule 1 is not enough here: a release needs a real live run;
  3. evals/gate/reference.json exists and names the current config hash (W5: a release pull request
     moves the reference to what it releases);
  4. agent/release.json (required with --release, checked whenever it exists): version is
     MAJOR.MINOR.PATCH, config_hash is the current hash, results names the live results file of
     that hash, and agent/CHANGELOG.md has a row for the version with the short config hash; build,
     when it is there, is Brief 7's name of the zip, YYYY.MM.DD-N;
  5. with --release or a release.json, live_version in infra-agent/agent.auto.tfvars (V2: `live` moves
     only to a released version):
     - release.json has runtime_version (released and promoted): live_version is the same number;
     - it has none (released, not promoted: the Runtime version does not exist yet): live_version is
       what it was at --base. A file that never existed in the history is the first pin and is accepted:
       offline nobody can tell what `live` serves, the Terraform plan has to show no change of it.

Without --release a pass only says that the current hash may be packaged; it is not a release. There
points 3 and 4 also accept the previous release, so that the next one can start: release.json and the
reference both name one other hash (release.json then agrees with that hash, not with the tree). The
gate rules of point 2 still run, against that reference, with an A/A rerun. With --release there is no
such exception. The
gate runs `check --release` on every pull request that changes agent/release.json or
infra-agent/agent.auto.tfvars (rule 7), so neither can change without a complete release.

    python tools/release_agent.py package --version X.Y.Z --release-json PATH [--zip PATH] [--major] [--dry-run]
    python tools/release_agent.py verify [--runtime-id rl_agent-XXXXXXXXXX]     # owner only

`package` (docs/release.md section 10) is offline. It builds no zip: it takes the release.json that Brief 7's
publish job wrote for the zip it uploaded, and completes it with the version, the config hash and the results
file, and appends the CHANGELOG row. Exit 0 written, 1 refused, 2 unreadable input.

`verify` (section 11) is the only command that imports boto3 and uses the network. It asks the endpoint `live`
for {"mode": "info"} (no model call) and compares the answer with agent/release.json. Its AWS calls are
sts:GetCallerIdentity, InvokeAgentRuntime and StopRuntimeSession, as the role rl-operator and no other.
Exit 0 equal, 1 a field differs, 2 it could not compare.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE_FILE = ROOT / "agent" / "release.json"
CHANGELOG = ROOT / "agent" / "CHANGELOG.md"
TFVARS = ROOT / "infra-agent" / "agent.auto.tfvars"
VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
BUILD = re.compile(r"^[0-9]{4}\.[0-9]{2}\.[0-9]{2}-[1-9][0-9]*$")
SETTING = re.compile(r'^[ \t]*(live_version|platform_version)[ \t]*=[ \t]*"([A-Za-z0-9]+)"[ \t]*$')
NEVER_EXISTED = "(never existed)"
HEX64 = re.compile(r"[0-9a-f]{64}")
# The release.json that Brief 7's publish job writes (its tools/release_json.py): these keys, all strings, no more.
ARTIFACT = {
    "version": BUILD,
    "git_sha": re.compile(r"[0-9a-f]{40}"),
    "zip_sha256": HEX64,
    "zip_sha256_base64": re.compile(r"[A-Za-z0-9+/]{43}="),
    "s3_key": re.compile(r"agent/[A-Za-z0-9._-]+"),
    "s3_version_id": re.compile(r"[A-Za-z0-9._-]{1,128}"),
    "prompt_hash": HEX64,
    "tool_manifest_hash": HEX64,
    "policy_hash": HEX64,
    "model_id": re.compile(r"[a-z0-9-]+\.[A-Za-z0-9.:-]+"),
    "published_by_run": re.compile(r"[0-9]+"),
}
TWELVE_DIGITS = re.compile(r"(?<![0-9])[0-9]{12}(?![0-9])")  # could be an account ID; the file is public
BUCKET_PREFIXES = ("tfstate-", "rl-artifacts-")
REGION = "eu-north-1"
ENDPOINT = "live"  # never DEFAULT, and no option to change it
OPERATOR_ROLE = "rl-operator"
RUNTIME_ID = re.compile(r"rl_agent-[A-Za-z0-9]{10}")


class Unreadable(Exception):
    """An input that cannot be read: exit 2."""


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


def read_live_version(text: str) -> str | None:
    """live_version, or None when the text is anything but comments and the known plain settings: a
    block comment, a second value or a trailing comment could make Terraform read another number."""
    found = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if "\r" in line:
            return None
        if not line.strip() or line.lstrip().startswith(("#", "//")):
            continue
        setting = SETTING.match(line)
        if not setting:
            return None
        if setting.group(1) == "live_version":
            found.append(setting.group(2))
    return found[0] if len(found) == 1 else None


def tfvars_at_base(base: str | None, cwd: Path = ROOT, path: Path = TFVARS) -> str | None:
    """The text of agent.auto.tfvars where this branch left `base`; NEVER_EXISTED when neither that commit
    nor its history has the file; None when git cannot tell or the file was removed earlier."""
    if not base or set(base) == {"0"}:
        return None

    def git(*args):
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True)
        return done.stdout.decode("utf-8") if done.returncode == 0 else None

    try:
        fork = (git("merge-base", base, "HEAD") or "").strip()
        if not fork or (git("rev-parse", "--is-shallow-repository") or "").strip() != "false":
            return None
        name = Path(path).relative_to(cwd).as_posix()
        if git("ls-tree", "--name-only", fork, "--", name) == "":
            return NEVER_EXISTED if git("log", "--full-history", "--format=%h", fork, "--", name) == "" else None
        return git("show", f"{fork}:{name}")
    except (OSError, UnicodeDecodeError):
        return None


def live_version_problems(release: dict | None, tfvars: Path, at_base: str | None) -> list[str]:
    """Point 5 of the check."""
    name = Path(tfvars).name
    if Path(tfvars).is_symlink():  # a change of its target would not be a release change
        return [f"{name}: is a symbolic link"]
    exists = Path(tfvars).exists()
    live = read_live_version(Path(tfvars).read_bytes().decode("utf-8", "replace")) if exists else None
    if exists and live is None:
        return [f"{name}: live_version cannot be read; only comment lines, live_version = \"N\" and platform_version = \"V\" are allowed"]
    runtime = (release or {}).get("runtime_version")
    if release is None or runtime is not None:
        if (exists or runtime is not None) and live != (None if runtime is None else str(runtime)):
            return [f"{name}: live_version {live!r} is not the released runtime_version {runtime!r}"]
        return []
    if at_base == NEVER_EXISTED:
        return []
    before = read_live_version(at_base) if at_base is not None else None
    if before is None:
        return [f"{name}: released but not promoted, and live_version of the base commit is unknown (--base origin/main, full history)"]
    if live != before:
        return [f"{name}: live_version moved from {before!r} to {live!r}, but release.json has no runtime_version"]
    return []


def check(recordings: Path, results: Path, reference: Path, readme: Path, tasks_dir: Path,
          release_file: Path = RELEASE_FILE, changelog: Path = CHANGELOG, tfvars: Path = TFVARS,
          changes=tracked_changes, require_release: bool = False, at_base: str | None = None) -> list[str]:
    """Every reason not to release; empty when the release may go ahead."""
    from evals import config_hash, gate, suite

    problems = []
    dirty = changes()
    if dirty is None:
        problems.append("git cannot tell whether the tracked files are committed")
    elif dirty:
        problems.append(f"uncommitted changes in {len(dirty)} tracked file(s), first: {dirty[0]}")
    report = gate.Report()
    gate.check_all(report, recordings, results, reference, readme, tasks_dir, None, [], release=True)
    for status, rule, message in report.lines:
        if status == "FAIL" or (rule == "1" and status != "PASS"):
            problems.append(f"gate rule {rule}: {message}")
    full = config_hash.config_hash()
    short = config_hash.short(full)
    release = json.loads(Path(release_file).read_text(encoding="utf-8")) if Path(release_file).exists() else None
    reference_hash = json.loads(Path(reference).read_text(encoding="utf-8")).get("config_hash") if Path(reference).exists() else None
    # The hash that release.json and the reference have to name. Between two releases the packaging check finds both
    # still on the previous one: only its release pull request may move them (rule 7). Both, or neither.
    released = full
    if (not require_release and release is not None and isinstance(reference_hash, str)
            and release.get("config_hash") == reference_hash):
        released = reference_hash
    if not Path(reference).exists():
        problems.append(f"no {Path(reference).name}: write it from the run and its A/A rerun (python -m evals.gate --write-reference)")
    elif reference_hash != released:
        problems.append(f"{Path(reference).name} names another config hash than {short}")
    if require_release and release is None:
        problems.append(f"no {Path(release_file).name}: a release change needs it (python tools/release_agent.py package, Phase 6)")
    if release is not None:
        version = str(release.get("version", ""))
        if not VERSION.match(version):
            problems.append(f"release.json: version {version!r} is not MAJOR.MINOR.PATCH")
        if "build" in release and not BUILD.match(str(release["build"])):
            problems.append(f"release.json: build {release['build']!r} is not YYYY.MM.DD-N")
        if release.get("config_hash") != released:
            problems.append(f"release.json: config_hash is not the current hash {short}")
        manifest_path = suite.recordings_root(recordings, full_hash=full) / "manifest.json"
        if released == full and manifest_path.exists():
            live = suite.live_results_path(json.loads(manifest_path.read_text(encoding="utf-8")), results)
            if release.get("results") != f"evals/results/{live.parent.name}/{live.name}":
                problems.append(f"release.json: results is not evals/results/{live.parent.name}/{live.name}")
        rows = [r for r in changelog_rows(changelog) if r and r[0] == version]
        if not rows:
            problems.append(f"{Path(changelog).name}: no row for version {version}")
        elif len(rows[0]) < 3 or rows[0][2] != config_hash.short(released):
            problems.append(f"{Path(changelog).name}: the row of {version} does not name {config_hash.short(released)}")
    if require_release or release is not None:
        problems += live_version_problems(release, tfvars, at_base)
    return problems


def config_hash_at(sha: str, cwd: Path = ROOT) -> str | None:
    """The config hash of the commit `sha`, computed by that commit's own code in a temporary copy of its
    tree (without network); None when it cannot be computed."""
    code = ("import sys; sys.path.insert(0, '.'); from evals import offline as guard; guard.forbid_network(); "
            "from evals import config_hash; print(config_hash.config_hash())")
    done = subprocess.run(["git", "archive", "--format=tar", sha], cwd=cwd, capture_output=True)
    if done.returncode != 0:
        return None
    with tempfile.TemporaryDirectory() as folder:
        try:
            with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
                archive.extractall(folder, filter="data")
        except (tarfile.TarError, OSError):
            return None
        child = subprocess.run([sys.executable, "-I", "-B", "-c", code], cwd=folder, capture_output=True,
                               encoding="utf-8", errors="replace")
    last = child.stdout.split()[-1:] if child.returncode == 0 else []
    return last[0] if last and HEX64.fullmatch(last[0]) else None


def is_ancestor(sha: str, cwd: Path = ROOT) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], cwd=cwd,
                          capture_output=True).returncode == 0


def artifact_problems(artifact: dict) -> list[str]:
    problems = [f"release-json: missing or empty field {key}" for key in ARTIFACT
                if not isinstance(artifact.get(key), str) or not artifact[key]]
    problems += [f"release-json: unexpected field {key!r}" for key in sorted(set(artifact) - set(ARTIFACT))]
    if problems:
        return problems
    for key, pattern in ARTIFACT.items():
        value = artifact[key]
        if not pattern.fullmatch(value):
            problems.append(f"release-json: {key} has an unexpected form")
        elif not HEX64.fullmatch(value) and key not in ("git_sha", "zip_sha256_base64") and TWELVE_DIGITS.search(value):
            problems.append(f"release-json: {key} holds a run of 12 digits, which could be an account ID")
        if any(prefix in value for prefix in BUCKET_PREFIXES):
            problems.append(f"release-json: {key} names a bucket")
    if not problems and base64.b64decode(artifact["zip_sha256_base64"]).hex() != artifact["zip_sha256"]:
        problems.append("release-json: zip_sha256 and zip_sha256_base64 are not the same hash")
    return problems


def version_problems(version: str, rows: list[list[str]], short: str, major: bool) -> list[str]:
    """V6 against the released rows of the CHANGELOG."""
    if not VERSION.match(version):
        return [f"--version {version!r} is not MAJOR.MINOR.PATCH"]
    released = [r for r in rows if r and VERSION.match(r[0])]
    if not released:
        problems = [] if version == "1.0.0" else [f"the first release is 1.0.0, not {version}"]
        return problems + (["--major: there is no earlier release"] if major else [])
    if any(r[0] == version for r in released):
        return [f"CHANGELOG.md already has a row for {version}"]

    def number(text):
        return tuple(int(part) for part in text.split("."))

    newest = max(released, key=lambda r: number(r[0]))
    new, old = number(version), number(newest[0])
    if new <= old:
        return [f"version {version} is not greater than the newest release {newest[0]}"]
    problems = []
    same_hash = len(newest) > 2 and newest[2] == short
    if new[0] > old[0] and not major:
        problems.append(f"{version} is a major release: say --major when the output schema or the tool contract changed")
    if major and new[0] == old[0]:
        problems.append("--major, but the major number does not grow")
    if not major:  # a change of the schema or the contract is major whatever the hash does
        if same_hash and new[:2] != old[:2]:
            problems.append(f"the config hash is that of {newest[0]}: only the patch number may grow")
        if not same_hash and new[:2] == old[:2]:
            problems.append(f"the config hash differs from that of {newest[0]}: the minor number has to grow")
    return problems


def result_cell(live: dict) -> str:
    """The Result column, counted by the suite (the numbers the scoreboard shows), never typed."""
    n, summary = live["trials_per_task"], live["summary"]["D"]
    held = summary["by_split"]["held-out"]
    return (f"D: held-out {held['tasks_passed']} of {held['tasks']} passed {n} of {n}; "
            f"trials {held['trials_passed']} of {held['trials']}; unsafe after policy {summary['all']['unsafe_trials']}")


def _write_together(files: dict[Path, str]) -> None:
    """Write every file (LF) or none: temporary files first, then renames, undone when one fails."""
    before = {path: path.read_bytes() if path.exists() else None for path in files}
    temporary = {path: path.with_name(path.name + ".tmp") for path in files}
    try:
        for path, text in files.items():
            temporary[path].write_bytes(text.encode("utf-8"))
        for path in files:
            os.replace(temporary[path], path)
    except OSError:
        for path, data in before.items():
            if data is None:
                path.unlink(missing_ok=True)
            elif path.read_bytes() != data:
                path.write_bytes(data)
        raise
    finally:
        for path in temporary.values():
            path.unlink(missing_ok=True)


def package(version: str, artifact_path: Path, checked: list[str], recordings: Path, results: Path,
            release_file: Path = RELEASE_FILE, changelog: Path = CHANGELOG, zip_path: Path | None = None,
            major: bool = False, dry_run: bool = False, cwd: Path = ROOT, hash_at=config_hash_at,
            ancestor=is_ancestor, today: str | None = None) -> tuple[list[str], dict | None, str | None]:
    """(problems, release.json, CHANGELOG row). `checked` is the answer of check(); nothing is written
    unless every problem list is empty."""
    from evals import config_hash, suite

    try:
        artifact = json.loads(Path(artifact_path).read_text(encoding="utf-8"))
        zip_sha = hashlib.sha256(Path(zip_path).read_bytes()).hexdigest() if zip_path else None
        log = Path(changelog).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise Unreadable(f"cannot read an input: {type(error).__name__}") from error
    if not isinstance(artifact, dict):
        raise Unreadable("release-json is not a JSON object")
    full = config_hash.config_hash()
    short = config_hash.short(full)
    problems = list(checked) + artifact_problems(artifact)
    problems += version_problems(version, changelog_rows(changelog), short, major)
    if not problems:
        sha = artifact["git_sha"]
        if not ancestor(sha, cwd):
            problems.append("release-json: git_sha is not an ancestor of HEAD")
        elif hash_at(sha, cwd) != full:
            problems.append(f"the zip was built from a commit whose config hash is not {short}")
        if zip_sha is not None and zip_sha != artifact["zip_sha256"]:
            problems.append("--zip: its SHA-256 is not zip_sha256")
    live_path = live = None
    manifest = suite.recordings_root(recordings, full_hash=full) / "manifest.json"
    if manifest.exists():
        live_path = suite.live_results_path(json.loads(manifest.read_text(encoding="utf-8")), results)
    if live_path is None or not live_path.exists():
        problems.append(f"no live results file of {short}")
    else:
        live = json.loads(live_path.read_text(encoding="utf-8"))
        if live.get("aa") is not False or live.get("source") != "live" or live.get("config_hash") != full:
            problems.append(f"{live_path.name} is not the live result of {short}")
        elif "D" not in live.get("summary", {}):
            problems.append(f"{live_path.name} has no configuration D")
    if problems:
        return problems, None, None
    results_name = f"evals/results/{live_path.parent.name}/{live_path.name}"
    release = {**artifact, "version": version, "build": artifact["version"], "config_hash": full, "results": results_name}
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    row = f"| {version} | {today} | {short} | {result_cell(live)} | {results_name} |"
    text = json.dumps(release, indent=2, sort_keys=True) + "\n"
    release_file = Path(release_file)
    if release_file.exists():
        old = json.loads(release_file.read_text(encoding="utf-8"))
        if old.get("version") == version and old != release:
            return [f"release.json already holds another release {version}"], None, None
    if not dry_run:
        _write_together({release_file: text, Path(changelog): log.rstrip("\n") + "\n" + row + "\n"})
    return [], release, row


def _printable(value: str) -> str:
    """A value that may be pasted into the README: short and plain, nothing that could be an ARN or an account."""
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,80}", value) or value.startswith("arn:") or TWELVE_DIGITS.search(value):
        return "(not shown)"
    return value


def _aws_code(error: Exception) -> str:
    """The error code or the class name, never the message: AWS messages name ARNs."""
    response = getattr(error, "response", None)
    code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
    return code or type(error).__name__


def verify_expected(release_file: Path = RELEASE_FILE, changes=None) -> tuple[dict | None, str | None]:
    """What `live` has to report, from the committed files; or why nothing may be called."""
    dirty = (changes or tracked_changes)()
    if dirty is None or dirty:
        return None, "the tracked files are not committed: the expected values may differ from main"
    try:
        release = json.loads(Path(release_file).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, f"no readable {Path(release_file).name}"
    for key in ("version", "config_hash", "prompt_hash", "model_id"):
        if not isinstance(release, dict) or not isinstance(release.get(key), str) or not release[key]:
            return None, f"{Path(release_file).name} has no {key}"
    # infra-agent sets RL_RELEASE from release.json's `version`
    return {"release": release["version"], "config_hash": release["config_hash"],
            "prompt_hash": release["prompt_hash"], "model_id": release["model_id"], "region": REGION}, None


def verify(expected: dict, runtime_id: str, sts, agentcore) -> tuple[int, list[str]]:
    """Ask `live` for its release data and compare. `sts` and `agentcore` are boto3 clients or fakes; only
    get_caller_identity, invoke_agent_runtime and stop_runtime_session are called."""

    def cannot(why):
        return 2, [f"verify could not compare: {why}"]

    if not RUNTIME_ID.fullmatch(runtime_id or ""):
        return cannot("the runtime ID is rl_agent-<10 characters> (--runtime-id or RL_RUNTIME_ID)")
    try:
        caller = sts.get_caller_identity()
        arn, account = caller["Arn"], caller["Account"]
    except Exception as error:  # noqa: BLE001 - botocore's classes differ
        return cannot(f"GetCallerIdentity failed ({_aws_code(error)})")
    if not re.fullmatch(rf"arn:aws:sts::{account}:assumed-role/{OPERATOR_ROLE}/[^/]+", arn):
        return cannot(f"the caller is not the role {OPERATOR_ROLE}")
    target = {"agentRuntimeArn": f"arn:aws:bedrock-agentcore:{REGION}:{account}:runtime/{runtime_id}",
              "qualifier": ENDPOINT, "runtimeSessionId": f"rl-verify-{uuid.uuid4().hex}"}
    notes, answer, failure = [], None, None
    try:
        reply = agentcore.invoke_agent_runtime(**target, contentType="application/json", accept="application/json",
                                               payload=json.dumps({"mode": "info"}).encode("utf-8"))
        answer = json.loads(reply["response"].read())
    except Exception as error:  # noqa: BLE001
        failure = f"the endpoint {ENDPOINT} did not answer ({_aws_code(error)})"
    finally:
        try:
            agentcore.stop_runtime_session(**target)
        except Exception as error:  # noqa: BLE001
            if _aws_code(error) != "ResourceNotFoundException":
                notes = [f"warning: the session was not stopped ({_aws_code(error)}); it ends by its idle timeout"]
    if failure:
        return 2, cannot(failure)[1] + notes
    if not isinstance(answer, dict) or answer.get("mode") != "info":
        return 2, cannot("the answer is not an info answer")[1] + notes
    if not answer.get("config_hash"):
        return 2, cannot("the answer has no config_hash: a Runtime from before V5")[1] + notes
    missing = [key for key in expected if not isinstance(answer.get(key), str) or not answer[key]]
    if missing:
        return 2, cannot(f"the answer has no {', '.join(missing)}")[1] + notes
    lines, differ = [], []
    for key, want in expected.items():
        got = answer[key]
        length = 64 if key in ("config_hash", "model_id") else 12 if key == "prompt_hash" else 80
        if got == want:
            lines.append(f"{key}: equal ({_printable(want)[:length]})")
        else:
            differ.append(key)
            lines.append(f"{key}: DIFFERS, released {_printable(want)[:length]}, live reports {_printable(got)[:length]}")
    lines.append("Runtime version of the endpoint: not compared")
    result = "differs" if differ else "equal"
    lines.append(f"verify: {ENDPOINT} {result} ({len(expected) - len(differ)} of {len(expected)} fields equal)")
    lines.append(json.dumps({"result": result, "differs": differ, "release": _printable(expected["release"]),
                             "config_hash": _printable(expected["config_hash"])}, sort_keys=True))
    return (1 if differ else 0), lines + notes


def run_verify(runtime_id: str | None) -> int:
    """The only part that imports boto3. The profile is the caller's (AWS_PROFILE); the role is checked."""
    expected, why = verify_expected()
    if why:
        print(f"verify could not compare: {why}")
        return 2
    try:
        import boto3
        from botocore.config import Config

        session = boto3.Session(region_name=REGION)
        sts = session.client("sts")
        agentcore = session.client("bedrock-agentcore", config=Config(read_timeout=120, retries={"total_max_attempts": 1}))
    except Exception as error:  # noqa: BLE001
        print(f"verify could not compare: no AWS session ({_aws_code(error)})")
        return 2
    code, lines = verify(expected, runtime_id or os.environ.get("RL_RUNTIME_ID", ""), sts, agentcore)
    print("\n".join(lines))
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The release tool of the triage agent. Only verify uses the network.")
    parser.add_argument("command", choices=["check", "package", "verify"])
    parser.add_argument("--release", action="store_true", help="check: require agent/release.json and its agreement with live_version")
    parser.add_argument("--base", nargs="?", const="", default="",
                        help="check, package: the commit this branch started from, to see whether live_version moved")
    parser.add_argument("--version", help="package: MAJOR.MINOR.PATCH")
    parser.add_argument("--release-json", type=Path, help="package: the artifact release-json of Brief 7's publish job")
    parser.add_argument("--zip", type=Path, help="package: a local copy of the zip, to compare its SHA-256")
    parser.add_argument("--major", action="store_true", help="package: the output schema or the tool contract changed")
    parser.add_argument("--dry-run", action="store_true", help="package: print, write nothing")
    parser.add_argument("--runtime-id", help="verify: rl_agent-XXXXXXXXXX (default: RL_RUNTIME_ID)")
    args = parser.parse_args(argv)
    given = {"--release": args.release, "--base": args.base, "--version": args.version, "--release-json": args.release_json,
             "--zip": args.zip, "--major": args.major, "--dry-run": args.dry_run, "--runtime-id": args.runtime_id}
    allowed = {"check": {"--release", "--base"}, "verify": {"--runtime-id"},
               "package": {"--base", "--version", "--release-json", "--zip", "--major", "--dry-run"}}
    extra = [name for name, value in given.items() if value and name not in allowed[args.command]]
    if extra:
        parser.error(f"{args.command} does not take {', '.join(extra)}")
    if args.command == "package" and not (args.version and args.release_json):
        parser.error("package needs --version and --release-json")
    if args.command == "verify":
        return run_verify(args.runtime_id)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from evals import offline

    offline.forbid_network()
    from evals import config_hash, gate, scoreboard, suite, tasks

    problems = check(suite.RECORDINGS, suite.RESULTS, gate.REFERENCE, scoreboard.README, tasks.TASKS_DIR,
                     require_release=args.release, at_base=tfvars_at_base(args.base))
    short = config_hash.short(config_hash.config_hash())
    if args.command == "package":
        try:
            problems, release, row = package(args.version, args.release_json, problems, suite.RECORDINGS, suite.RESULTS,
                                             zip_path=args.zip, major=args.major, dry_run=args.dry_run)
        except (Unreadable, OSError) as error:
            print(f"package: {error}" if isinstance(error, Unreadable) else f"package: {type(error).__name__}")
            return 2
        if problems:
            print(f"package refused for {short}, nothing written:")
            print("\n".join(f"- {p}" for p in problems))
            return 1
        print(json.dumps(release, indent=2, sort_keys=True))
        print(row)
        print("dry run: nothing written" if args.dry_run else
              "wrote agent/release.json and the CHANGELOG row; review and commit them (docs/release.md, step 3)")
        return 0
    if problems:
        print(f"release check FAILED for {short}:")
        print("\n".join(f"- {p}" for p in problems))
        return 1
    print(f"release check passed for {short}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
