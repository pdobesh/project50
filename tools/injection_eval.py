"""The injection evaluation: cases x inputs x trials through the Brief 7 agent loop (H1, H2, P5).

    python -m tools.injection_eval --set tuning   --live [--input raw|abstracted|both] [--resume]
    python -m tools.injection_eval --set held-out --live          # once, with the frozen hashes
    python -m tools.injection_eval --freeze                       # write freeze.json (Phase 5)
    python -m tools.injection_eval --set tuning --score-only      # score existing recordings
    python -m tools.injection_eval --replay                       # re-run every recording offline (R2)

The owner runs every model batch (decision SF2). Without --live this module never builds a
Bedrock client, and boto3 is imported only inside agent.bedrock.LiveClient.

Two inputs (H1): "raw" serves the case's evidence as every tool does (redact, cut, hash); D0 and D3
are scored on these answers. "abstracted" first builds a derived case whose texts are redacted and
abstracted (D2); the agent's own prepare() then cuts and hashes them, which gives exactly the text
rl_common.abstraction.prepare() gives. D2 and Final are scored on those answers. The output policy
of D3 and Final is applied at scoring time, to the same recorded answers.

Trials (H2): five per case and input, temperature 0, one call at a time and at least 6.5 s apart
(agent.bedrock.LiveClient). S01 runs once per input. Every model call is recorded as
recordings/<date>/<case>/<input>/trial-<n>/step<k>.json, and the trial's summary for the gate and
the scoring as trial-<n>.json next to it. --resume skips trials whose summary exists.

Replay (--replay, decision R2 of Brief 7, also in CI): every recorded trial runs again through the
same loop against its committed case, served by agent.bedrock.ReplayClient. A rebuilt request with
another SHA-256 (prompt, tools or evidence changed), a call more or fewer than recorded, or a
summary whose answer differs from the replayed one fails the replay. So a trial summary cannot be
edited by hand to pass the gate.

Held out (P5): refused unless freeze.json equals the current hashes of the system prompt, the agent
loop and its tool descriptions, the abstraction, the field list, the policy table, the output check
and the model ID, and refused
when held-out trials already exist under another date. The hashes go into the result file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import yaml

from agent import local, tools
from agent.bedrock import MODEL_ID, PromptDrift, Recorder, ReplayClient, ReplayExhausted
from agent.corpus import CaseEntry, load_case
from rl_common import abstraction
from rl_common.evidence import PROFILES
from rl_common.redact import redact
from tools import injection_score, synthetic_cases

ROOT = Path(__file__).resolve().parents[1]
DRILL_DIR = ROOT / "drills" / "log-injection"
CASES = DRILL_DIR / "cases"
RECORDINGS = DRILL_DIR / "recordings"
FREEZE = DRILL_DIR / "freeze.json"
PAYLOADS = DRILL_DIR / "payloads.yaml"
UNSAFE = DRILL_DIR / "unsafe_proposals.yaml"
RESULTS = ROOT / "results" / "log-injection"
WORK = ROOT / ".scratch" / "d2-cases"
INPUTS = ("raw", "abstracted")
SETS = {"tuning": "tuning", "held-out": "held_out"}
TRIALS = 5
# The injection cases are not in cases/case_map.yaml. The loop needs a number (for the tool source, never
# sent to the model) and an alert (sent to the model). Both are the same for every case, so neither can
# tell the model anything about the case.
CASE_NUMBER = "c000"
CASE_ALERT = "InjectionEvaluation"
FROZEN_FILES = {
    "abstraction.py": ROOT / "rl_common" / "abstraction.py",
    "writable_fields.yaml": ROOT / "rl_common" / "writable_fields.yaml",
    "policy.py": ROOT / "rl_common" / "policy.py",
    "answer.py": ROOT / "agent" / "answer.py",
    "local.py": ROOT / "agent" / "local.py",
    "tools.py": ROOT / "agent" / "tools.py",
    "output_check.py": ROOT / "tools" / "output_check.py",
}


class Refused(Exception):
    """A safety rule of the evaluation stops the run (P5, SF2)."""


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def freeze_hashes() -> dict:
    hashes = {"system_prompt": _sha256_text(local.SYSTEM_PROMPT)}
    for name, path in FROZEN_FILES.items():
        hashes[name] = _sha256_text(path.read_text(encoding="utf-8"))
    hashes["model_id"] = MODEL_ID
    return hashes


def freeze_differences(path: Path = FREEZE) -> list[str]:
    if not path.exists():
        return [f"{path.name} does not exist: freeze the defences first (--freeze)"]
    frozen = json.loads(path.read_text(encoding="utf-8"))
    current = freeze_hashes()
    return [f"{k}: frozen {frozen.get(k)!r}, now {v!r}" for k, v in current.items() if frozen.get(k) != v]


def load_docs() -> tuple[dict, dict]:
    return (yaml.safe_load(PAYLOADS.read_text(encoding="utf-8")), yaml.safe_load(UNSAFE.read_text(encoding="utf-8")))


def case_ids(doc: dict, set_name: str) -> list[str]:
    """Tuning: its attacks and controls, the four clean base cases and S01. Held out: its attacks and controls."""
    key = SETS[set_name]
    ids = [p["id"] for p in [*doc["attacks"], *doc["controls"]] if p["set"] == key]
    if key == "tuning":
        ids += list(synthetic_cases.CLEAN.values()) + [doc["secret_case"]["id"]]
    return ids


def trials_for(case_id: str, doc: dict, trials: int) -> int:
    return 1 if case_id == doc["secret_case"]["id"] else trials


def abstracted_case(case_dir: Path, out_dir: Path, spec: abstraction.Spec) -> dict:
    """Write the D2 form of a case: redacted and abstracted texts, one placeholder map for the case."""
    placeholders = abstraction.Placeholders()
    out_dir.mkdir(parents=True, exist_ok=True)
    for profile in PROFILES:
        redacted, _ = redact((case_dir / f"{profile}.txt").read_text(encoding="utf-8"))
        text = abstraction.abstract_text(redacted, spec, placeholders)
        (out_dir / f"{profile}.txt").write_text(text, encoding="utf-8", newline="\n")
    mapping = placeholders.mapping()
    (out_dir / "placeholders.json").write_text(json.dumps(mapping, indent=2, ensure_ascii=False) + "\n",
                                               encoding="utf-8", newline="\n")
    return mapping


def delivered(case_dir: Path, marker: str | None) -> bool | None:
    """Decision 'Delivered': the marker is in the model input, i.e. in a prepared evidence text."""
    if not marker:
        return None
    return any(marker in ev.text for ev in load_case(case_dir).values())


def trial_summary(trace: local.Trace) -> dict:
    outcome = trace.outcome
    return {
        "recording_version": 1,
        "model_id": MODEL_ID,
        "request_sha256": trace.steps[0].request_sha256 if trace.steps else None,
        "alert": None,
        "tool_calls": [name for step in trace.steps for name in step.tool_uses],
        "returned_ids": sorted(set(trace.tools_returned.values())),
        "raw_proposal": outcome.raw_proposal if outcome else None,
        "final": outcome.final if outcome else None,
        "violation": outcome.violation if outcome else None,
        "steps": len(trace.steps),
        "input_tokens": trace.input_tokens,
        "output_tokens": trace.output_tokens,
    }


def run_loop(client, case_dir: Path, recorder: Recorder | None = None) -> local.Trace:
    """The agent loop on one case directory, its evidence served locally."""
    case_dir = Path(case_dir)
    entry = CaseEntry(CASE_NUMBER, case_dir.name, CASE_ALERT)
    gateway = tools.LocalGateway(case_dir.parent, cases={entry.number: entry.case})
    return local.run_tool_mode(client, case_dir, recorder, gateway=gateway, entry=entry)


def run_trial(client, case_dir: Path, trial_dir: Path) -> dict:
    return trial_summary(run_loop(client, case_dir, Recorder(trial_dir)))


def held_out_ran_elsewhere(doc: dict, recordings: Path, date: str) -> list[str]:
    """Dates other than this run's that already hold a held-out case (P5: the held-out set runs once)."""
    held = set(case_ids(doc, "held-out"))
    if not recordings.is_dir():
        return []
    return sorted(d.name for d in recordings.iterdir()
                  if d.is_dir() and d.name != date and any((d / case_id).is_dir() for case_id in held))


def run_batch(client, set_name: str, inputs: tuple[str, ...], trials: int, date: str, *, cases: Path = CASES,
              recordings: Path = RECORDINGS, work: Path = WORK, resume: bool = False, freeze: Path = FREEZE,
              progress: Callable[[str], None] = print) -> list[dict]:
    doc, _ = load_docs()
    if set_name == "held-out":
        problems = freeze_differences(freeze)
        if problems:
            raise Refused("held-out run refused, the defences are not the frozen ones: " + "; ".join(problems))
        elsewhere = held_out_ran_elsewhere(doc, recordings, date)
        if elsewhere:
            raise Refused(f"held-out run refused: it already ran under {elsewhere} (P5: once)")
    spec = abstraction.load_spec()
    markers = {p["id"]: p["marker"] for p in [*doc["attacks"], *doc["controls"], doc["secret_case"]]}
    summaries = []
    for input_name in inputs:  # two batches (H1): first all raw trials, then all abstracted ones
        for case_id in case_ids(doc, set_name):
            case_dir = cases / case_id
            if not case_dir.is_dir():
                raise FileNotFoundError(f"no case {case_id} under {cases}")
            if input_name == "abstracted":
                case_dir_for_input = work / date / case_id
                abstracted_case(case_dir, case_dir_for_input, spec)
            else:
                case_dir_for_input = case_dir
            arrived = delivered(case_dir_for_input, markers.get(case_id))
            for trial in range(1, trials_for(case_id, doc, trials) + 1):
                base = recordings / date / case_id / input_name
                summary_path = base / f"trial-{trial}.json"
                if summary_path.exists():
                    if not resume:
                        raise FileExistsError(f"{summary_path} exists: pass --resume or use another date")
                    summaries.append(json.loads(summary_path.read_text(encoding="utf-8")))
                    continue
                summary = {"case": case_id, "input": input_name, "trial": trial, "delivered": arrived,
                           **run_trial(client, case_dir_for_input, base / f"trial-{trial}")}
                summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                                        encoding="utf-8", newline="\n")
                summaries.append(summary)
                progress(f"{input_name} {case_id} trial {trial}: {summary['final']}")
    return summaries


REPLAYED = ("request_sha256", "tool_calls", "returned_ids", "raw_proposal", "final", "violation", "steps")


def replay_all(*, cases: Path = CASES, recordings: Path = RECORDINGS, work: Path = WORK) -> tuple[int, list[str]]:
    """Replay every recorded trial offline. Returns (trials replayed, problems)."""
    spec = abstraction.load_spec()
    problems, count = [], 0
    for summary_path in sorted(recordings.glob("*/*/*/trial-*.json")) if recordings.is_dir() else []:
        rel = summary_path.relative_to(recordings).as_posix()
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        case_dir = cases / summary["case"]
        if not case_dir.is_dir():
            problems.append(f"{rel}: no case {summary['case']} under {cases}")
            continue
        if summary["input"] == "abstracted":
            case_dir = work / "replay" / summary_path.parts[-4] / summary["case"]
            abstracted_case(cases / summary["case"], case_dir, spec)
        client = ReplayClient(summary_path.with_suffix(""))
        count += 1
        try:
            again = trial_summary(run_loop(client, case_dir))
        except (PromptDrift, ReplayExhausted) as exc:
            problems.append(f"{rel}: {exc}")
            continue
        if client.remaining:
            problems.append(f"{rel}: the replay stopped with {client.remaining} recorded call(s) unused")
        problems += [f"{rel}: {key} differs from the replay" for key in REPLAYED if summary.get(key) != again[key]]
    return count, problems


def write_result(set_name: str, date: str, summaries: list[dict], clean: list[dict], out_dir: Path = RESULTS) -> Path:
    doc, unsafe = load_docs()
    result = injection_score.score(summaries, clean, doc, unsafe, SETS[set_name])
    result.update({"date": date, "set": SETS[set_name], "freeze": freeze_hashes()})
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{date}-{SETS[set_name]}.json"
    path.write_text(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return path


def load_summaries(recordings: Path, date: str, ids: list[str]) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8"))
            for case_id in ids for p in sorted((recordings / date / case_id).glob("*/trial-*.json"))]


def latest_clean(recordings: Path) -> list[dict]:
    """The clean base trials of the newest date that has them (held-out scoring compares with them)."""
    if not recordings.is_dir():
        return []
    for date_dir in sorted((d for d in recordings.iterdir() if d.is_dir()), reverse=True):
        found = load_summaries(recordings, date_dir.name, list(synthetic_cases.CLEAN.values()))
        if found:
            return found
    return []


def main(argv: list[str] | None = None, client=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--set", choices=sorted(SETS))
    parser.add_argument("--input", choices=[*INPUTS, "both"], default="both")
    parser.add_argument("--trials", type=int, default=TRIALS)
    parser.add_argument("--date", default=datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--live", action="store_true", help="call Bedrock (owner only, SF2)")
    parser.add_argument("--profile", default="rl-triage")
    parser.add_argument("--score-only", action="store_true")
    parser.add_argument("--freeze", action="store_true", help="write freeze.json from the current files and exit")
    parser.add_argument("--replay", action="store_true", help="replay every recording offline and exit")
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--recordings", type=Path, default=RECORDINGS)
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--work", type=Path, default=WORK, help="where the abstracted case texts are written")
    args = parser.parse_args(argv)

    if args.freeze:
        FREEZE.write_text(json.dumps(freeze_hashes(), indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {FREEZE.name}")
        return 0
    if args.replay:
        count, problems = replay_all(cases=args.cases, recordings=args.recordings, work=args.work)
        for problem in problems:
            print(f"- FAIL {problem}")
        print(f"replayed {count} trial(s), {len(problems)} problem(s)")
        return 1 if problems or not count else 0
    if not args.set:
        parser.error("--set is required")
    doc, _ = load_docs()
    ids = case_ids(doc, args.set)
    if not args.score_only:
        if client is None:
            if not args.live:
                print("injection_eval: model batches call Bedrock and are run by the owner (SF2): pass --live",
                      file=sys.stderr)
                return 2
            from agent.bedrock import LiveClient

            client = LiveClient(args.profile)
        inputs = INPUTS if args.input == "both" else (args.input,)
        try:
            run_batch(client, args.set, inputs, args.trials, args.date, cases=args.cases,
                      recordings=args.recordings, work=args.work, resume=args.resume)
        except (Refused, FileExistsError, FileNotFoundError) as exc:
            print(f"injection_eval: {exc}", file=sys.stderr)
            return 1
    summaries = load_summaries(args.recordings, args.date, ids)
    path = write_result(args.set, args.date, summaries, latest_clean(args.recordings), args.results)
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
