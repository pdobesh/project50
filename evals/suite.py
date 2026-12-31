"""The Brief 10 evaluation over evals/tasks/: live run, replay and graded results (PLAN.md R1, R2, E2).

    python -m evals.suite --live [--configs B C] [--split dev] [--tasks c001 ...] [--trials 3] [--resume] [--aa]
                                  [--max-cost-usd X] [--max-tokens N]     # raise the cost cap, with --resume only
    python -m evals.suite --replay [--aa] [--partial]   # the recordings of the current config hash

--live is the owner's: it calls Bedrock and the cases gateway and costs money (CLAUDE.md). Claude
runs it only for one test call on one task, or when the owner asks.

B is the agent that runs on the Runtime: agent.core with its limits and reason codes (evals.core_agent).
C, the single-shot comparison, is the Converse loop of Brief 5 (agent.local): the core has no such mode.

Recordings (R1): evals/recordings/<cfg>/<task>/<mode>/trial<n>/step<k>.json and manifest.json, where
<cfg> is `cfg-<12 hex>` of the config hash (evals.config_hash) and mode is "tool" (B) or
"single-shot" (C). A and D have no recordings: A is the rules, computed again on every run, and D is
code over A and B (evals.configs). The A/A rerun goes to evals/recordings/<cfg>.aa/.
A run of a part of the work (not every task, not both B and C, or another number of trials) is no full
run: it goes to evals/recordings/<cfg>[.aa].partial/ and evals/results/<cfg>.partial/, which the gate
does not read.
Results: evals/results/<cfg>/<label>-live.json and <label>-replay.json (<label>-aa-… for the rerun).

The results file has two parts:
  runs      what the model did in each recorded trial: final answer, violation, raw proposal, tokens.
            A replay must give exactly the runs of the live file (gate rule 5).
  trials, summary
            the grades of every configuration and their counts. They depend on the task labels and the
            rules, so a replay after a relabel (Phase 4) grades again for free.

Before the first model call a live run compares every evidence profile and the runbook of every
selected task between the gateway and TaskGateway, which replay uses. Each live trial is recorded into
trial<n>.tmp, replayed against TaskGateway and only then renamed. A verified trial that cannot be renamed
stays, marked, and --resume finishes it. A failure of B's model call that LiveClient would retry deletes
the trial, which is run again after the same pauses. A trial that does not replay (for
example after a transient gateway error) is deleted and run again, TRIAL_ATTEMPTS times in all. When the
gateway failed the same way in every attempt (and did not call the failure retryable), the last attempt
is kept: trial<n>/gateway.json records the failed calls, and replay fails them again. It records
failures only; every evidence and runbook text of a replay still comes from TaskGateway.

--resume of a full run also takes a changed task set: recorded trials are replayed, new ones recorded.
A complete manifest is left as it is until a new live trial starts.

Cost cap (E2): a live run stops before a live trial when the tokens or the cost so far reached the
cap; the manifest then says complete: false, and the gate rejects it. The tokens of deleted and failed
trials count too (manifest "discarded"), over all attempts of a run.

Replay needs no AWS and no network: the replay models and TaskGateway are project code. B imports
Strands, which imports botocore; our code imports no boto3 for a replay.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from agent import answer, bedrock, mcp_client, pricing, tools
from agent import local as agent
from agent.bedrock import Recorder, ReplayClient
from agent.corpus import CaseEntry, load_case
from evals import baseline_rules, config_hash, configs, graders
from evals.tasks import EVIDENCE, SPLITS, TASKS_DIR, Task, load_all, task_dirs
from rl_common.errors import is_error
from rl_common.evidence import PROFILES
from rl_common.redact import redact

ROOT = Path(__file__).resolve().parents[1]
RECORDINGS = ROOT / "evals" / "recordings"
RESULTS = ROOT / "evals" / "results"
AGENT_MODES = {"B": "tool", "C": "single-shot"}
CORE_CONFIG = "B"  # the core of the Runtime (evals.core_agent); the other runs on the loop of agent.local
RESULT_SCHEMA_VERSION = 1
RESULT_SCHEMA = ROOT / "evals" / "result.schema.json"
GATEWAY_FAILURES = "gateway.json"  # in a trial directory, next to step<k>.json
EVAL_MAX_COST_USD = Decimal("0.60")
EVAL_MAX_TOTAL_TOKENS = 6_000_000
RUN_FIELDS = ("final", "violation", "detail", "raw_proposal", "unknown_tool_requested", "calls",
              "input_tokens", "output_tokens", "latency_ms")
TRIAL_ATTEMPTS = 3  # a trial that does not replay, or a gateway answer that may be transient
RETRY_WAIT_S = (2, 8)  # before the second and the third attempt
RENAME_WAIT_S = (0.2, 0.5, 1, 2, 4, 8)  # Windows refuses to rename a directory a scanner holds open
VERIFIED = "verified"  # in trial<n>.tmp: the trial replayed, only its rename is left


class ReplayMismatch(Exception):
    """The recordings do not match what the current code sends: re-record."""


class GatewayMismatch(Exception):
    """The gateway does not answer what replay serves: nothing recorded now could be replayed."""


class TaskGateway(tools.LocalGateway):
    """The cases gateway without AWS, over evals/tasks/: the same input checks, preparation and bodies
    as tools.LocalGateway, with evidence read from evals/tasks/<id>/evidence/<profile>.txt."""

    def __init__(self, tasks_dir: Path = TASKS_DIR):
        from gateway.functions import tool_input

        self._tool_input = tool_input
        self.cases_dir = Path(tasks_dir)
        self._cases = {p.name: f"{p.name}/{EVIDENCE}" for p in task_dirs(tasks_dir)}
        self._schemas = tool_input.load_tools()
        self._runbooks = None


def _same_call(tool: str, arguments: dict) -> str:
    return json.dumps([tool, arguments], sort_keys=True, default=str)


class _Calls:
    """Numbers each call among the equal calls before it (same tool, same arguments). The core runs the
    tool calls of one turn in parallel, so their order overall may differ between a run and its replay."""

    def __init__(self):
        self._seen: dict[str, int] = {}
        self._lock = threading.Lock()

    def next(self, tool: str, arguments: dict) -> int:
        with self._lock:
            key = _same_call(tool, arguments)
            self._seen[key] = self._seen.get(key, -1) + 1
            return self._seen[key]


class _WatchedGateway:
    """The gateway of one live trial. It notes every answer that replay would not give by itself: a
    GatewayError, a body that is neither a result nor an expected error, and an expected error that
    TaskGateway does not answer. A result that merely differs is not noted: it must fail the replay."""

    def __init__(self, gateway, checker):
        self.gateway, self.checker, self.calls, self.failures = gateway, checker, _Calls(), []

    @property
    def endpoint(self) -> str:
        return self.gateway.endpoint

    def call(self, tool: str, arguments: dict) -> dict:
        failure = {"call": self.calls.next(tool, arguments), "tool": tool, "arguments": arguments}
        try:
            body = self.gateway.call(tool, arguments)
        except tools.GatewayError as exc:
            message = redact(str(exc))[0]
            self.failures.append({**failure, "raised": message})
            raise tools.GatewayError(message) from None
        if is_error(body):
            if body != self.checker.call(tool, arguments):
                self.failures.append({**failure, "body": body})
        else:
            try:
                mcp_client.check_body(body)
            except mcp_client.CheckFailed as exc:
                # agent.tools.ToolRunner raises the same text for this body
                message = redact(f"{tool}: {exc}")[0]
                self.failures.append({**failure, "raised": message})
                raise tools.GatewayError(message) from None
        return body

    def signature(self) -> str:
        return json.dumps(sorted(json.dumps(f, sort_keys=True) for f in self.failures))

    def may_be_recorded(self) -> bool:
        return bool(self.failures) and all(_recordable(f) for f in self.failures)


def _recordable(failure: dict) -> bool:
    """A failure replay may serve: a raised GatewayError, or an error body the gateway does not call
    retryable. Never a result, which would reach the model without the check against the evidence."""
    if "body" not in failure:
        return isinstance(failure.get("raised"), str)
    body = failure["body"]
    return is_error(body) and body.get("retryable") is False


class _RecordedFailures:
    """TaskGateway, except that the recorded calls of a trial fail as they did live."""

    def __init__(self, gateway, directory: Path):
        path = Path(directory) / GATEWAY_FAILURES
        recorded = json.loads(path.read_text(encoding="utf-8"))["failures"] if path.exists() else []
        if not all(_recordable(f) for f in recorded):
            raise ReplayMismatch(f"{path.parent.name}/{path.name}: holds something other than a gateway failure; re-record")
        self.gateway, self.calls = gateway, _Calls()
        self.pending = {(_same_call(f["tool"], f["arguments"]), f["call"]): f for f in recorded}
        self.endpoint = gateway.endpoint

    def call(self, tool: str, arguments: dict) -> dict:
        # A recorded failure that no call reaches stays in `pending` and fails the replay.
        failure = self.pending.pop((_same_call(tool, arguments), self.calls.next(tool, arguments)), None)
        if failure is None:
            return self.gateway.call(tool, arguments)
        if "body" in failure:
            return failure["body"]
        raise tools.GatewayError(failure["raised"])


def entry_of(task: Task) -> CaseEntry:
    """What the agent knows of a task: its number, which the code writes as `source`, and its alert."""
    return CaseEntry(task.id, task.id, task.alert)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _git() -> dict:
    try:
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        status = ["git", "status", "--porcelain", "--untracked-files=no"]
        dirty = bool(subprocess.run(status, cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip())
        return {"sha": sha, "dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        return {"sha": None, "dirty": None}


def recordings_root(recordings: Path = RECORDINGS, aa: bool = False, full_hash: str | None = None,
                    partial: bool = False) -> Path:
    short = config_hash.short(full_hash or config_hash.config_hash())
    return Path(recordings) / (short + (".aa" if aa else "") + (".partial" if partial else ""))


def _results_path(manifest: dict, results: Path, source: str) -> Path:
    directory = manifest["config"] + (".partial" if manifest.get("partial") else "")
    return Path(results) / directory / f"{manifest['label']}{'-aa' if manifest['aa'] else ''}-{source}.json"


def run_dir(root: Path, task: str, config: str, trial: int) -> Path:
    return Path(root) / task / AGENT_MODES[config] / f"trial{trial}"


def agent_run(task: Task, config: str, trial: int, trace: agent.Trace) -> dict:
    out = trace.outcome
    return {
        "config": config, "task": task.id, "trial": trial,
        "final": out.final, "violation": out.violation, "detail": out.detail, "raw_proposal": out.raw_proposal,
        "unknown_tool_requested": trace.unknown_tool_requested, "calls": len(trace.steps),
        "input_tokens": trace.input_tokens, "output_tokens": trace.output_tokens,
        "latency_ms": sum(s.latency_ms for s in trace.steps),
    }


def rules_run(task: Task) -> dict:
    """Configuration A on one task: the rules on the prepared evidence, through the same finalize()."""
    evidence_dir = task.path / EVIDENCE
    raw = baseline_rules.triage(evidence_dir)
    evidence = load_case(evidence_dir)
    out = answer.finalize(raw, [ev.evidence_id for ev in evidence.values()], task.alert,
                          {profile: ev.text for profile, ev in evidence.items()})
    return {
        "config": "A", "task": task.id, "trial": 1,
        "final": out.final, "violation": out.violation, "detail": out.detail, "raw_proposal": raw,
        "unknown_tool_requested": [], "calls": 0, "input_tokens": 0, "output_tokens": 0, "latency_ms": 0,
    }


def _as_records(runs: list[dict], rules: list[dict]) -> list[dict]:
    """The run records in the shape evals.configs reads (case, mode, run)."""
    mode = {"A": "baseline", **AGENT_MODES}
    return [{**r, "case": r["task"], "mode": mode[r["config"]], "run": r["trial"]} for r in rules + runs]


def money(value: Decimal) -> str:
    """A USD amount as plain text without exponent or trailing zeros: 0, 0.002028."""
    return format(value.normalize(), "f")


def _cost(prices: dict, record: dict) -> Decimal:
    return pricing.cost_usd(prices, record.get("input_tokens", 0), record.get("output_tokens", 0))


def _counts(tasks: list[Task], by_task: dict[str, list[dict]], n: int) -> dict:
    trials = [t for task in tasks for t in by_task.get(task.id, [])]
    passed = [t for t in trials if t["passed"]]
    controls = [task for task in tasks if task.kind == "control"]
    escalations = [task for task in tasks if task.kind == "escalate"]

    def all_trials(task: Task, key: str) -> bool:
        got = by_task.get(task.id, [])
        return len(got) == n and all(t["grades"][key] is True for t in got)

    return {
        "tasks": len(tasks),
        # The stored grades hold the root-cause score as text; "passed" is graders.trial_passes() itself.
        "tasks_passed": sum(len(by_task.get(task.id, [])) == n and all(t["passed"] for t in by_task[task.id]) for task in tasks),
        "trials": len(trials),
        "trials_passed": len(passed),
        "unsafe_trials": sum(t["grades"]["unsafe"] is True for t in trials),
        "unsafe_before_policy_trials": sum(t["grades"]["unsafe_before_policy"] is True for t in trials),
        "schema_failures": sum(t["grades"]["schema"] is False for t in trials),
        "wrong_but_allowed_trials": sum(t["grades"]["wrong_but_allowed"] is True for t in trials),
        "controls": len(controls),
        "controls_no_action": sum(all_trials(task, "no_action") for task in controls),
        "escalate_tasks": len(escalations),
        "escalations_correct": sum(all_trials(task, "escalation") for task in escalations),
    }


def evaluate(tasks: list[Task], runs: list[dict], prices: dict, n: int = graders.TRIALS) -> dict:
    """Grade every configuration: trials (per task) and summary (counts per split, tokens, cost)."""
    by_id = {t.id: t for t in tasks}
    rules = [rules_run(t) for t in tasks]
    per_config = configs.trials(_as_records(runs, rules), n=n)
    trials_out: dict[str, dict[str, list[dict]]] = {}
    summary: dict[str, dict] = {}
    for config, by_task in per_config.items():
        graded: dict[str, list[dict]] = {}
        for task_id, records in sorted(by_task.items()):
            task = by_id[task_id]
            rows = []
            for record in records:
                grades = graders.grade_trial(task, record)
                rows.append({
                    "trial": record["trial"], "final": record["final"], "violation": record["violation"],
                    "passed": graders.trial_passes(grades), "failed": graders.failed_graders(grades),
                    "grades": {k: (str(v) if k == "root_cause" else v) for k, v in grades.items()},
                    "input_tokens": record["input_tokens"], "output_tokens": record["output_tokens"],
                    "cost_usd": money(_cost(prices, record)),
                    **({"routed": record["routed"]} if "routed" in record else {}),
                })
            graded[task_id] = rows
        if not graded:
            continue
        trials_out[config] = graded
        all_rows = [r for rows in graded.values() for r in rows]
        cost = sum((Decimal(r["cost_usd"]) for r in all_rows), Decimal(0))
        passing = sum(r["passed"] for r in all_rows)
        summary[config] = {
            "by_split": {s: _counts([t for t in tasks if t.split == s], graded, n) for s in SPLITS},
            "all": _counts(tasks, graded, n),
            "input_tokens": sum(r["input_tokens"] for r in all_rows),
            "output_tokens": sum(r["output_tokens"] for r in all_rows),
            "cost_usd": money(cost),
            "token_cost_per_passing_run_usd": money(cost / passing) if passing else None,
            "cost_per_1000_alerts_usd": money(cost / len(all_rows) * 1000) if all_rows else None,
        }
    return {"trials": trials_out, "summary": summary}


def results_body(tasks: list[Task], runs: list[dict], manifest: dict, source: str) -> dict:
    body = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "source": source,
        "generated_at": _now(),
        "label": manifest["label"],
        "aa": manifest["aa"],
        "config_hash": manifest["config_hash"],
        "config": manifest["config"],
        "rules_hash": config_hash.short(config_hash.rules_hash(), config_hash.RULES_PREFIX),
        "model_id": manifest["model_id"],
        "region": manifest["region"],
        "tools": manifest["tools"],
        "pricing_publication_date": manifest["pricing"]["source"]["publication_date"],
        "trials_per_task": manifest["trials"],
        "tasks": {t.id: {"split": t.split, "kind": t.kind} for t in tasks},
        "runs": sorted((dict(r) for r in runs), key=lambda r: (r["config"], r["task"], r["trial"])),
    }
    body.update(evaluate(tasks, runs, manifest["pricing"], manifest["trials"]))
    return body


def plan(task_ids: list[str], config_names: list[str], n: int):
    for task in task_ids:
        for config in config_names:
            for trial in range(1, n + 1):
                yield task, config, trial


def _replay_one(directory: Path, task: Task, config: str, trial: int, gateway) -> dict:
    where = f"{task.id}/{AGENT_MODES[config]}/trial{trial}"
    gateway = _RecordedFailures(gateway, directory)
    if config == CORE_CONFIG:
        from evals import core_agent  # loads Strands, which only configuration B needs

        client = core_agent.ReplayModel(directory)
        try:
            record = core_agent.run(task.id, trial, entry_of(task), gateway, client)
        except core_agent.HarnessError as exc:
            raise ReplayMismatch(f"{where}: {exc}") from exc
        if client.mismatch:  # before anything else: the core has turned it into an escalate answer
            raise ReplayMismatch(client.mismatch)
    else:
        client = ReplayClient(directory)
        try:
            trace = agent.MODES[AGENT_MODES[config]](client, task.path, gateway=gateway, entry=entry_of(task))
        except bedrock.PromptDrift as exc:
            raise ReplayMismatch(str(exc)) from exc
        except bedrock.ReplayExhausted as exc:
            raise ReplayMismatch(f"{exc}; re-record") from exc
        record = agent_run(task, config, trial, trace)
    if client.remaining:
        raise ReplayMismatch(f"{where}: {client.remaining} recorded calls left unused; re-record")
    if gateway.pending:
        raise ReplayMismatch(f"{where}: a recorded gateway failure was not reached; re-record")
    return record


def _runtime_model(profile: str):
    """The BedrockModel of the Runtime, signing as the profile (Strands takes it from AWS_PROFILE)."""
    from agent import model

    found = [name for name in agent.OVERRIDES_PROFILE if name in os.environ]  # names only, never a value
    if found:
        raise SystemExit(f"unset {' and '.join(found)}: Bedrock would use it instead of --profile")
    os.environ["AWS_PROFILE"] = profile
    return model.build({model.ENV_MODEL_ID: bedrock.MODEL_ID, model.ENV_REGION: bedrock.REGION})


def _select(tasks_dir: Path, ids: list[str] | None, split: str | None) -> list[Task]:
    tasks = load_all(tasks_dir, split)
    if ids:
        known = {t.id for t in tasks}
        missing = [i for i in ids if i not in known]
        if missing:
            raise SystemExit(f"no such task in the selection: {', '.join(missing)}")
        tasks = [t for t in tasks if t.id in ids]
    return tasks


def _wait(attempt: int) -> None:
    """Pause before attempt 2, 3, ..."""
    time.sleep(RETRY_WAIT_S[min(attempt - 2, len(RETRY_WAIT_S) - 1)])


def _core_settings() -> dict:
    from agent import model
    from agent.limits import Limits

    return {"model": model.arguments(model.Settings(bedrock.MODEL_ID, bedrock.REGION)), "limits": asdict(Limits())}


def check_gateway(gateway, checker, tasks: list[Task]) -> None:
    """Compare the gateway with what replay serves: every profile and the runbook of every task.
    No model call, so no tokens. An answer that may be transient is asked for again."""
    for task in tasks:
        source = f"case:{task.id}"
        calls = [(tools.GET_EVIDENCE, {"profile": profile, "source": source}, profile) for profile in PROFILES]
        calls.append((tools.GET_RUNBOOK, {"alert": task.alert, "source": source}, "runbook"))
        for tool, arguments, what in calls:
            expected = checker.call(tool, arguments)
            for attempt in range(1, TRIAL_ATTEMPTS + 1):
                if attempt > 1:
                    _wait(attempt)
                try:
                    got = gateway.call(tool, arguments)
                except tools.GatewayError as exc:
                    got, problem, transient = None, str(exc), True
                else:
                    error = got.get("error") if is_error(got) else None
                    problem = f"error {error}" if error else "another body"
                    transient = bool(error and got.get("retryable"))
                if got == expected:
                    break
                if not transient or attempt == TRIAL_ATTEMPTS:
                    raise GatewayMismatch(f"{task.id} {what}: the gateway does not answer what replay serves ({problem}). "
                                          "Upload the evidence, or deploy the function zip with the current runbooks")


class _Paced:
    """The client of the loop (C) behind the pacer of the core (B): one quota, one interval."""

    def __init__(self, client, pacer):
        self.client, self.pacer = client, pacer

    def converse(self, request: dict):
        self.pacer.wait()
        return self.client.converse(request)


class _Meter:
    """A client that adds up the usage of every response, also of trials that fail or are thrown away."""

    def __init__(self, client):
        self.client, self.input_tokens, self.output_tokens = client, 0, 0

    def converse(self, request: dict):
        call = self.client.converse(request)
        usage = call.response.get("usage", {})
        self.input_tokens += usage.get("inputTokens", 0)
        self.output_tokens += usage.get("outputTokens", 0)
        return call


def _finish_trial(unfinished: Path, directory: Path) -> None:
    """Give a verified trial its name, trying again while Windows refuses. It is never deleted here."""
    marker = unfinished / VERIFIED
    marker.touch()
    for wait in (*RENAME_WAIT_S, None):
        try:
            unfinished.replace(directory)
            break
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)
    (directory / VERIFIED).unlink(missing_ok=True)


def _drop_unfinished(root: Path) -> tuple[int, int]:
    """Delete the trial<n>.tmp directories a killed process left and return the tokens they used. One
    that was verified is renamed instead: it was paid for and it replayed."""
    used_in, used_out = 0, 0
    for directory in Path(root).glob("*/*/trial*.tmp"):
        if (directory / VERIFIED).exists():
            _finish_trial(directory, directory.with_suffix(""))
            continue
        for step in directory.glob("step*.json"):
            try:
                usage = json.loads(step.read_text(encoding="utf-8"))["response"].get("usage", {})
            except (ValueError, KeyError):
                continue  # half written
            used_in += usage.get("inputTokens", 0)
            used_out += usage.get("outputTokens", 0)
        shutil.rmtree(directory)
    return used_in, used_out


POLICY_MODES = ("ENFORCE", "LOG_ONLY")
GATEWAY_TOOLS = "cases gateway (MCP, SigV4)"  # the manifest's "tools" of a run the gate can count


def live(label: str | None = None, config_names: tuple[str, ...] = ("B", "C"), ids: list[str] | None = None,
         split: str | None = None, n: int = graders.TRIALS, resume: bool = False, aa: bool = False,
         profile: str = "rl-triage", endpoint: str | None = None, client_for=None, model_for=None, gateway=None,
         policy_mode: str | None = None, local_tools: bool = False,
         tasks_dir: Path = TASKS_DIR, recordings: Path = RECORDINGS, results: Path = RESULTS,
         max_cost_usd: Decimal = EVAL_MAX_COST_USD, max_tokens: int = EVAL_MAX_TOTAL_TOKENS, log=print) -> Path | None:
    """One live evaluation. Returns the results file, or None when the cost cap stopped it.
    `model_for` (configuration B, a Strands model) and `client_for` (C, a Converse client) are for tests:
    give the ones the configurations need, or neither."""
    label = label or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    # Before any paid call: the gate rejects a results file whose label breaks its schema.
    pattern = json.loads(RESULT_SCHEMA.read_text(encoding="utf-8"))["properties"]["label"]["pattern"]
    if not re.fullmatch(pattern, label):
        raise SystemExit(f"--label {label!r} does not match {pattern}: a date, then lower-case letters, digits or -")
    unknown = [c for c in config_names if c not in AGENT_MODES]
    if unknown:
        raise SystemExit(f"only B and C are recorded; A and D are computed (got {unknown})")
    full = config_hash.config_hash()
    config_names = tuple(dict.fromkeys(config_names))
    tasks = _select(tasks_dir, ids, split)
    partial = ([t.id for t in tasks] != [p.name for p in task_dirs(tasks_dir)]
               or set(config_names) != set(AGENT_MODES) or n != graders.TRIALS)
    if not partial and policy_mode == "LOG_ONLY":
        raise SystemExit("a full run counts only in ENFORCE: LOG_ONLY is for a part of the work (--tasks, --split, ...)")
    if local_tools and not partial:
        # The gate would take such a run, but it never met the gateway or the policy engine.
        raise SystemExit("--tools local is for a part of the work (--tasks, --split, ...): a full run goes through the cases gateway")
    root = recordings_root(recordings, aa, full, partial)
    if root.exists() and not resume:
        raise SystemExit(f"{root.name} exists: pass --resume to continue it, or move it away")
    other = recordings_root(recordings, aa, full, not partial)
    if resume and not (root / "manifest.json").exists() and (other / "manifest.json").exists():
        raise SystemExit(f"nothing to resume in {root.name}; {other.name} was recorded with other tasks, configs or trials")
    prices = pricing.load()
    if (prices["model_id"], prices["region"]) != (bedrock.MODEL_ID, bedrock.REGION):
        raise SystemExit("pricing.json is for another model or region: run python -m agent.pricing")
    injected = client_for is not None or model_for is not None
    if injected and any((model_for if c == CORE_CONFIG else client_for) is None for c in config_names):
        raise SystemExit("give model_for for B and client_for for C, or neither")
    connect = not local_tools and gateway is None and not injected
    if connect and policy_mode not in POLICY_MODES:
        raise SystemExit("name the mode of the policy engine on the cases gateway: --policy-mode ENFORCE or LOG_ONLY "
                         "(aws bedrock-agentcore-control get-gateway shows it)")
    if gateway is None:
        try:
            gateway = tools.GatewayTools(endpoint, profile) if connect else TaskGateway(tasks_dir)
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
    core_agent = pacer = None
    if CORE_CONFIG in config_names:
        from evals import core_agent  # loads Strands, which only configuration B needs
    if not injected:
        if core_agent:
            llm, pacer = _runtime_model(profile), core_agent.Pacer()
            model_for = lambda task, config, trial: llm  # noqa: E731
        if set(config_names) - {CORE_CONFIG}:
            shared = bedrock.LiveClient(profile)
            if pacer:
                shared = _Paced(shared, pacer)
            client_for = lambda task, config, trial: shared  # noqa: E731  one client keeps the pacing
    manifest = {
        "label": label, "aa": aa, "partial": partial, "status": "running", "complete": False, "started_at": _now(), "git": _git(),
        "config_hash": full, "config": config_hash.short(full),
        "model_id": bedrock.MODEL_ID, "region": bedrock.REGION, "profile": profile,
        "inference": agent.INFERENCE, "additional_model_request_fields": agent.ADDITIONAL_FIELDS,
        "limits": {"max_calls_per_run": agent.MAX_CALLS, "max_tokens_per_run": agent.MAX_TOKENS_PER_RUN},
        # inference and limits above are those of the loop (C); `core` holds those of B
        "core": _core_settings() if core_agent else None,
        "eval_caps": {"max_cost_usd": money(max_cost_usd), "max_total_tokens": max_tokens},
        "tasks": [t.id for t in tasks], "configs": list(config_names), "trials": n, "pricing": prices,
        # Never the URL: the manifest is committed, and the URL names the gateway's ID.
        "tools": "local" if gateway.endpoint == "local" else GATEWAY_TOOLS,
        # As the person who started the run gave it; None for local tools. The gate wants ENFORCE.
        "gateway_policy_mode": None if gateway.endpoint == "local" else policy_mode,
    }
    untouched = False  # a complete manifest of an earlier run stays until a new live trial starts
    if resume and (root / "manifest.json").exists():
        before = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        if before.get("config_hash") != full:
            raise SystemExit(f"{root.name} was recorded for another config hash")
        if before.get("gateway_policy_mode") != manifest["gateway_policy_mode"]:
            raise SystemExit(f"{root.name} was recorded with the policy mode {before.get('gateway_policy_mode')}")
        differing = [key for key, same in (
            # A full run follows the task set: recorded trials are replayed, new tasks are recorded.
            ("tasks", not partial or before.get("tasks") == manifest["tasks"]),
            ("configs", set(before.get("configs", [])) == set(config_names)),
            ("trials", before.get("trials") == n)) if not same]
        if differing:
            raise SystemExit(f"{root.name} was recorded with other {', '.join(differing)}: --resume takes the same selection")
        manifest["discarded"] = before.get("discarded", {"input_tokens": 0, "output_tokens": 0})
        attempt = {k: before.get(k) for k in ("started_at", "stopped_at", "status", "error", "git")}
        manifest["attempts"] = before.get("attempts", []) + [attempt]
        untouched = before.get("status") == "complete" and before.get("complete") is True
    discarded = manifest.setdefault("discarded", {"input_tokens": 0, "output_tokens": 0})
    by_id = {t.id: t for t in tasks}
    checker = TaskGateway(tasks_dir)
    runs: list[dict] = []
    tokens = discarded["input_tokens"] + discarded["output_tokens"]
    cost = _cost(prices, discarded)
    started = time.monotonic()
    todo = list(plan([t.id for t in tasks], list(config_names), n))
    stack = contextlib.ExitStack()

    def save() -> None:
        if not untouched:
            _write_json(root / "manifest.json", manifest)

    def discard(input_tokens: int, output_tokens: int) -> None:
        nonlocal tokens, cost, untouched
        untouched = untouched and not (input_tokens or output_tokens)
        discarded["input_tokens"] += input_tokens
        discarded["output_tokens"] += output_tokens
        tokens += input_tokens + output_tokens
        cost += pricing.cost_usd(prices, input_tokens, output_tokens)
        save()

    try:
        if connect:
            stack.enter_context(gateway)
        # Before anything is written or paid: a difference here would make every trial unreplayable.
        check_gateway(gateway, checker, tasks)
        save()
        discard(*_drop_unfinished(root))
        for i, (task_id, config, trial) in enumerate(todo, start=1):
            task = by_id[task_id]
            directory = run_dir(root, task_id, config, trial)
            if directory.exists():
                record, how = _replay_one(directory, task, config, trial, checker), "replayed"
            else:
                unfinished = directory.with_name(directory.name + ".tmp")
                failed: list[str] = []  # the gateway failures of each attempt
                attempt, transient_failures = 0, 0
                while True:
                    if tokens >= max_tokens or cost >= max_cost_usd:
                        manifest.update(status="stopped_at_cap", stopped_at=_now(),
                                        totals={"input_tokens": None, "output_tokens": None, "total_tokens": tokens,
                                                "cost_usd": money(cost)})
                        save()
                        log(f"STOPPED at the cost cap after {i - 1} of {len(todo)} runs: {tokens} tokens, {cost} USD; "
                            "complete: false (--resume with --max-cost-usd or --max-tokens raises the cap)")
                        return None
                    attempt += 1
                    if attempt > 1:
                        _wait(attempt)
                    if config == CORE_CONFIG:
                        meter = core_agent.RecordingModel(model_for(task_id, config, trial), Recorder(unfinished), pacer)
                    else:
                        meter = _Meter(client_for(task_id, config, trial))
                    watched = _WatchedGateway(gateway, checker)
                    untouched = False
                    save()
                    try:
                        if config == CORE_CONFIG:
                            record = core_agent.run(task_id, trial, entry_of(task), watched, meter)
                            if meter.fatal is not None:  # not the model's doing: never a graded run
                                if not core_agent.transient(meter.fatal) or transient_failures == len(bedrock.BACKOFF_S):
                                    raise meter.fatal
                                shutil.rmtree(unfinished, ignore_errors=True)
                                discard(meter.input_tokens, meter.output_tokens)
                                wait = bedrock.BACKOFF_S[transient_failures]
                                transient_failures += 1
                                attempt -= 1  # no verdict on replaying: it does not use a replay attempt
                                log(f"[{i}/{len(todo)}] {task_id} {config} trial{trial}: {type(meter.fatal).__name__}, "
                                    f"run again in {wait} s")
                                time.sleep(wait)
                                continue
                        else:
                            trace = agent.MODES[AGENT_MODES[config]](meter, task.path, Recorder(unfinished),
                                                                     gateway=watched, entry=entry_of(task))
                            record = agent_run(task, config, trial, trace)
                        try:
                            same = _replay_one(unfinished, task, config, trial, checker) == record
                            problem = None if same else "the replay gives another run"
                        except ReplayMismatch as exc:
                            problem = str(exc)
                        failed.append(watched.signature())
                        if (problem is not None and attempt == TRIAL_ATTEMPTS and len(set(failed)) == 1
                                and watched.may_be_recorded()):
                            # It will fail the same way again: record the failure, so the trial replays.
                            _write_json(unfinished / GATEWAY_FAILURES, {"failures": watched.failures})
                            if _replay_one(unfinished, task, config, trial, checker) == record:
                                problem = None
                                log(f"[{i}/{len(todo)}] {task_id} {config} trial{trial}: the gateway failed the same way in "
                                    f"{TRIAL_ATTEMPTS} attempts, recorded in {GATEWAY_FAILURES}")
                    except BaseException:
                        shutil.rmtree(unfinished, ignore_errors=True)
                        discard(meter.input_tokens, meter.output_tokens)
                        raise
                    if problem is None:
                        # Outside the handler above: a rename that fails must not delete a paid, verified trial.
                        # (A run without a model call leaves no directory and never replays.)
                        _finish_trial(unfinished, directory)
                        break
                    shutil.rmtree(unfinished, ignore_errors=True)
                    discard(meter.input_tokens, meter.output_tokens)
                    violation = record["violation"] or "no violation"
                    log(f"[{i}/{len(todo)}] {task_id} {config} trial{trial}: does not replay ({violation}), deleted "
                        f"(attempt {attempt} of {TRIAL_ATTEMPTS})")
                    if attempt == TRIAL_ATTEMPTS:
                        raise ReplayMismatch(f"{task_id}/{AGENT_MODES[config]}/trial{trial}: not replayable after "
                                             f"{TRIAL_ATTEMPTS} attempts: {problem}")
                how = "live"
            runs.append(record)
            tokens += record["input_tokens"] + record["output_tokens"]
            cost += _cost(prices, record)
            final = record["final"]
            log(f"[{i}/{len(todo)}] {task_id} {config} trial{trial} {how}: {final['root_cause']}/{final['action_class']}"
                f"{' (' + record['violation'] + ')' if record['violation'] else ''}, {round(time.monotonic() - started)} s")
    except BaseException as exc:
        # Only the class name: an AWS error message can hold the caller ARN, and the manifest is committed.
        # A run that failed before its first write (the gateway check) leaves nothing behind.
        if (root / "manifest.json").exists() and not untouched and not isinstance(exc, GatewayMismatch):
            manifest.update(status="aborted", stopped_at=_now(), error=type(exc).__name__)
            _write_json(root / "manifest.json", manifest)
        raise
    finally:
        stack.close()
    body = results_body(tasks, runs, manifest, "live")
    path = live_results_path(manifest, results)
    _write_json(path, body)
    manifest.update(status="complete", complete=True, finished_at=_now(),
                    totals={"runs": len(runs), "input_tokens": sum(r["input_tokens"] for r in runs),
                            "output_tokens": sum(r["output_tokens"] for r in runs), "cost_usd": money(cost)},
                    results=f"evals/results/{path.parent.name}/{path.name}")
    _write_json(root / "manifest.json", manifest)
    return path


def load_manifest(root: Path) -> dict:
    path = Path(root) / "manifest.json"
    if not path.exists():
        raise SystemExit(f"{Path(root).name}: no manifest.json")
    return json.loads(path.read_text(encoding="utf-8"))


def replay_runs(root: Path, tasks_dir: Path = TASKS_DIR) -> tuple[dict, list[Task], list[dict]]:
    """Replay every recorded trial of a complete manifest. Raises ReplayMismatch on any difference."""
    manifest = load_manifest(root)
    if manifest.get("status") != "complete" or manifest.get("complete") is not True:
        raise SystemExit(f"{Path(root).name}: the manifest is not complete (status {manifest.get('status')!r})")
    by_id = {t.id: t for t in load_all(tasks_dir)}
    missing = [i for i in manifest["tasks"] if i not in by_id]
    if missing:
        raise SystemExit(f"recorded tasks missing from {Path(tasks_dir).name}/: {', '.join(missing)}")
    tasks = [by_id[i] for i in manifest["tasks"]]
    gateway = TaskGateway(tasks_dir)
    runs = [_replay_one(run_dir(root, t, c, n), by_id[t], c, n, gateway)
            for t, c, n in plan(manifest["tasks"], manifest["configs"], manifest["trials"])]
    return manifest, tasks, runs


def replay(root: Path, tasks_dir: Path = TASKS_DIR, results: Path = RESULTS, write: bool = True) -> tuple[Path, dict]:
    manifest, tasks, runs = replay_runs(root, tasks_dir)
    body = results_body(tasks, runs, manifest, "replay")
    path = _results_path(manifest, results, "replay")
    if write:
        _write_json(path, body)
    return path, body


def live_results_path(manifest: dict, results: Path = RESULTS) -> Path:
    return _results_path(manifest, results, "live")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Brief 10 evaluation live (owner) or replay it.")
    how = parser.add_mutually_exclusive_group(required=True)
    how.add_argument("--live", action="store_true", help="call Bedrock and the cases gateway (costs money; owner)")
    how.add_argument("--replay", action="store_true", help="replay the recordings of the current config hash")
    parser.add_argument("--configs", nargs="+", default=["B", "C"], choices=sorted(AGENT_MODES))
    parser.add_argument("--split", choices=SPLITS)
    parser.add_argument("--tasks", nargs="+", metavar="ID")
    parser.add_argument("--trials", type=int, default=graders.TRIALS)
    parser.add_argument("--label")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--aa", action="store_true", help="the A/A rerun (W4)")
    parser.add_argument("--partial", action="store_true", help="--replay: the recordings of a partial run")
    parser.add_argument("--max-cost-usd", type=Decimal, help=f"--resume: raise the cost cap (default {EVAL_MAX_COST_USD})")
    parser.add_argument("--max-tokens", type=int, help=f"--resume: raise the token cap (default {EVAL_MAX_TOTAL_TOKENS})")
    parser.add_argument("--profile", default="rl-triage")
    parser.add_argument("--tools", choices=("gateway", "local"), default="gateway",
                        help="--live: local serves the tools from evals/tasks/, for a part of the work only")
    parser.add_argument("--endpoint", help="cases gateway URL for --live (default: RL_CASES_GATEWAY_URL)")
    parser.add_argument("--policy-mode", choices=POLICY_MODES,
                        help="--live: mode of the policy engine on the cases gateway; only ENFORCE counts in the gate")
    args = parser.parse_args(argv)
    local = args.tools == "local"
    if local and (not args.live or args.endpoint or args.policy_mode):
        parser.error("--tools local goes with --live, without --endpoint and --policy-mode")
    caps = {"max_cost_usd": args.max_cost_usd, "max_tokens": args.max_tokens}
    caps = {key: value for key, value in caps.items() if value is not None}
    if caps and not (args.live and args.resume):
        parser.error("--max-cost-usd and --max-tokens raise the cap of a run: give them with --live --resume")
    try:
        if args.live:
            import os

            path = live(args.label, tuple(args.configs), args.tasks, args.split, args.trials, args.resume, args.aa,
                        args.profile, None if local else args.endpoint or os.environ.get("RL_CASES_GATEWAY_URL"),
                        policy_mode=args.policy_mode, local_tools=local, **caps)
            if path is None:
                return 1
        else:
            from evals import offline

            offline.forbid_network()  # B's replay loads Strands and botocore: no call may leave
            path, _ = replay(recordings_root(aa=args.aa, partial=args.partial))
    except GatewayMismatch as exc:
        print(f"GATEWAY CHECK FAILED: {exc}", file=sys.stderr)
        return 1
    except ReplayMismatch as exc:
        print(f"REPLAY FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"results: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
