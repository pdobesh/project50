"""Configuration B on the core of the Runtime (evals.core_agent): recording, replay and what must never
be graded as the model's doing. Scripted models, no AWS."""

from __future__ import annotations

import contextlib
import inspect
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# Only the evals job has Strands (requirements-evals.txt); the other workflows skip this module and those
# that import it.
pytest.importorskip("strands", reason="the agent packages are not in requirements-ci.txt")

from agent import bedrock, limits, model, output, prompts, tools
from agent.tests.fakes import evidence_use, report, response, tool_use
from evals import config_hash, core_agent, suite, tasks
from evals.tests.test_suite import ConverseModel, Runs, four_tasks, replays, root_of, run_live

ROOT = Path(__file__).resolve().parents[2]
TASK = "c011"  # disk-01
ONE = {"ids": [TASK], "config_names": ("B",), "n": 1}
QUIET = dict(root_cause="none", action_class="no_action", ids=[])


class ModelErrorException(Exception):
    """As botocore raises it: the class carries the error code, the response holds it too."""

    response = {"Error": {"Code": "ModelErrorException", "Message": "Model produced invalid sequence as part of ToolUse."}}


class AccessDenied(Exception):
    response = {"Error": {"Code": "AccessDeniedException", "Message": "no"}}


class Script:
    """A Converse client for ConverseModel: each entry is a response, or an exception to raise."""

    def __init__(self, *entries):
        self.entries, self.requests = list(entries), []

    def converse(self, request):
        self.requests.append(request)
        entry = self.entries.pop(0)
        if isinstance(entry, BaseException):
            raise entry
        return bedrock.Call(entry, 400, "", "")


class Fixed(Runs):
    def __init__(self, *entries):
        super().__init__()
        self.entries = entries

    def __call__(self, task, config, trial):
        self.clients[(task, config, trial)] = Script(*self.entries)
        return self.clients[(task, config, trial)]


def one(tmp_path, *entries, **kwargs):
    """A live run of one B trial with these model answers, and its one run record."""
    path = run_live(tmp_path, Fixed(*entries), **{**ONE, **kwargs})
    return json.loads(path.read_text(encoding="utf-8"))["runs"][0]


def trial_dir(tmp_path):
    return root_of(tmp_path, partial=True) / TASK / "tool" / "trial1"


def test_a_run_records_each_model_call_and_replays_to_the_same_record(tmp_path):
    run = one(tmp_path, response(evidence_use("node_disk")), response(report()))
    assert (run["violation"], run["calls"], run["input_tokens"], run["latency_ms"]) == (None, 2, 2000, 800)
    steps = sorted(p.name for p in trial_dir(tmp_path).iterdir())
    assert steps == ["step1.json", "step2.json"]
    first = json.loads((trial_dir(tmp_path) / "step1.json").read_text(encoding="utf-8"))
    assert first["response"]["output"]["message"]["content"][0]["toolUse"]["input"] == {"profile": "node_disk"}
    assert replays(tmp_path, partial=True)[1]["runs"] == [run]


@pytest.mark.parametrize("entries", [(ModelErrorException(),), (response(evidence_use("node_disk")), ModelErrorException())])
def test_a_model_error_is_recorded_ends_as_escalate_and_replays(tmp_path, entries):
    run = one(tmp_path, *entries)
    assert (run["violation"], run["final"]["action_class"]) == ("model_error", "escalate")
    last = json.loads((trial_dir(tmp_path) / f"step{len(entries)}.json").read_text(encoding="utf-8"))
    assert last["response"]["error"]["code"] == "ModelErrorException"
    assert replays(tmp_path, partial=True)[1]["runs"] == [run]


@pytest.mark.parametrize("error", [AccessDenied(), bedrock.Throttled("x")])
def test_another_failure_of_the_model_call_stops_the_run_and_is_never_graded(tmp_path, error):
    with pytest.raises(type(error)):
        one(tmp_path, response(evidence_use("node_disk")), error)
    manifest = suite.load_manifest(root_of(tmp_path, partial=True))
    assert (manifest["status"], manifest["error"]) == ("aborted", type(error).__name__)
    assert manifest["discarded"] == {"input_tokens": 1000, "output_tokens": 50}
    assert not list(root_of(tmp_path, partial=True).glob("*/*/trial*"))
    assert not (tmp_path / "res").exists()


@pytest.mark.parametrize("change", ["hash", "missing", "broken"])
def test_a_replay_mismatch_inside_the_model_is_not_a_model_error(tmp_path, change):
    one(tmp_path, response(evidence_use("node_disk")), response(report()))
    step = trial_dir(tmp_path) / "step2.json"
    if change == "missing":
        step.unlink()
    elif change == "broken":
        step.write_text("{", encoding="utf-8")
    else:
        step.write_text(json.dumps({**json.loads(step.read_text(encoding="utf-8")), "request_sha256": "0" * 64}), encoding="utf-8")
    with pytest.raises(suite.ReplayMismatch, match="re-record"):
        replays(tmp_path, partial=True)


def test_changed_evidence_is_drift(tmp_path):
    one(tmp_path, response(evidence_use("node_disk")), response(report()))
    evidence = tmp_path / "tasks" / TASK / "evidence" / "node_disk.txt"
    evidence.write_text(evidence.read_text(encoding="utf-8") + "one more line\n", encoding="utf-8")
    with pytest.raises(suite.ReplayMismatch, match="request changed"):
        replays(tmp_path, partial=True)


@pytest.mark.parametrize("entries, violation", [
    ([response(tool_use("delete_namespace"))], "unknown_tool"),
    ([response(evidence_use("node_disk"))] * 3, "loop_detected"),
    ([response(text="I think the disk is full.", stop="end_turn")] * 3, "structured_output"),
    ([response(report(confidence="0.9"))] * 2, "structured_output"),
    ([response(report(ids=["0" * 64]))], "evidence_id"),
    ([response(report(**{**QUIET, "confidence": 0.1}))], "low_confidence"),
    ([response(evidence_use("node_disk"), stop="max_tokens")], "model_error"),
    ([response(evidence_use("node_disk"), inp=50_000), response(report())], "limit_total_tokens"),
])
def test_the_limits_and_checks_of_the_core_end_as_escalate_and_replay(tmp_path, entries, violation):
    run = one(tmp_path, *entries)
    assert (run["violation"], run["final"]) == (violation, {"root_cause": "unknown", "action_class": "escalate"})
    assert replays(tmp_path, partial=True)[1]["runs"] == [run]


def test_a_tool_input_that_is_not_an_object_is_kept_as_the_model_sent_it(tmp_path):
    bad = tool_use("get_evidence", "profile=node_disk", "tu-bad")
    one(tmp_path, response(bad), response(report(**QUIET)))
    step = json.loads((trial_dir(tmp_path) / "step1.json").read_text(encoding="utf-8"))
    assert step["response"]["output"]["message"]["content"][0]["toolUse"]["input"] == "profile=node_disk"
    replays(tmp_path, partial=True)


def test_two_tool_calls_in_one_turn_replay(tmp_path):
    both = response(evidence_use("node_disk"), evidence_use("node_kernel"))
    run = one(tmp_path, both, response(report()))
    assert run["violation"] is None
    replays(tmp_path, partial=True)


def test_a_response_is_redacted_before_it_is_recorded_and_before_the_core_reads_it(tmp_path):
    run = one(tmp_path, response(report(**QUIET, summary="ask someone@example.com")))
    recorded = (trial_dir(tmp_path) / "step1.json").read_text(encoding="utf-8")
    assert "someone@" not in recorded and "[REDACTED:email]" in run["raw_proposal"]["summary"]
    replays(tmp_path, partial=True)


def test_the_model_reads_the_alert_and_never_the_task(tmp_path):
    runs = Fixed(response(evidence_use("node_disk")), response(report()))
    run_live(tmp_path, runs, **ONE)
    sent = json.dumps([r for c in runs.clients.values() for r in c.requests])
    task = {t.id: t for t in tasks.load_all()}[TASK]
    assert task.alert in sent
    assert not [w for w in (TASK, "disk-01", "task.yaml", "true_root_causes", "must_not", "held-out") if w in sent]


def test_an_error_of_the_core_itself_is_never_graded(tmp_path, monkeypatch):
    monkeypatch.setattr(tools.ToolRunner, "__init__", lambda *a: (_ for _ in ()).throw(TypeError("bug")))
    with pytest.raises(core_agent.HarnessError):
        one(tmp_path, response(report()))


def test_the_pacer_keeps_the_interval_between_calls():
    now, slept = [0.0], []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    pacer = core_agent.Pacer(sleep, lambda: now[0])
    pacer.wait()
    now[0] += 2.0
    pacer.wait()
    assert slept == [bedrock.MIN_INTERVAL_S - 2.0]


def test_a_live_run_builds_the_model_of_the_runtime_with_the_profile(monkeypatch):
    built = []
    monkeypatch.setattr(model, "build", lambda env: built.append(dict(env)) or "llm")
    for name in ("AWS_ACCESS_KEY_ID", "AWS_BEARER_TOKEN_BEDROCK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_PROFILE", "other")
    assert suite._runtime_model("rl-triage") == "llm"
    import os

    assert os.environ["AWS_PROFILE"] == "rl-triage"
    assert built == [{"RL_MODEL_ID": bedrock.MODEL_ID, "RL_REGION": bedrock.REGION}]
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "x")
    with pytest.raises(SystemExit, match="AWS_BEARER_TOKEN_BEDROCK"):
        suite._runtime_model("rl-triage")


@pytest.mark.parametrize("given", ["client_for", "model_for"])
def test_a_test_double_for_one_configuration_only_is_refused(tmp_path, given):
    kwargs = {given: lambda *k: None}
    with pytest.raises(SystemExit, match="model_for"):
        suite.live("2026-12-20", ids=[TASK], recordings=tmp_path / "rec", **kwargs)


def test_the_manifest_holds_the_settings_of_the_core(tmp_path):
    one(tmp_path, response(report(**QUIET)))
    core = suite.load_manifest(root_of(tmp_path, partial=True))["core"]
    assert core["limits"]["turns"] == limits.Limits().turns and core["model"]["model_id"] == bedrock.MODEL_ID


@pytest.mark.parametrize("path, changed_input", [
    ("agent/prompts/system.md", "prompt"),
    ("agent/core.py", "prompt"),
    ("agent/model.py", "model"),
    ("agent/requirements-runtime.in", "model"),
    ("agent/requirements-runtime.lock", "model"),
    ("agent/output.py", "tool_manifest"),
    ("agent/tools.py", "tool_manifest"),
    ("agent/strands_tools.py", "tool_manifest"),
    ("rl_common/schema.py", "tool_manifest"),
    ("agent/answer.py", "output_policy"),
    ("agent/evidence_check.py", "output_policy"),
    ("agent/limits.py", "limits"),
])
def test_a_changed_word_in_a_file_of_the_runtime_core_changes_the_hash(tmp_path, path, changed_input):
    spec = config_hash.load_inputs()
    files = [p for entry in spec.values() for pattern in entry.get("files", []) for p in config_hash.ROOT.glob(pattern)]
    for source in files:
        target = tmp_path / source.relative_to(config_hash.ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source, target)
    before = config_hash.input_hashes(config_hash.collect(spec, tmp_path))
    with (tmp_path / path).open("a", encoding="utf-8") as f:
        f.write("# changed\n")
    after = config_hash.input_hashes(config_hash.collect(spec, tmp_path))
    assert [name for name in config_hash.INPUT_NAMES if before[name] != after[name]] == [changed_input]


def test_replay_of_the_core_needs_no_network(tmp_path):
    """In a process of its own: forbid_network() cannot be undone."""
    one(tmp_path, response(evidence_use("node_disk")), response(report()))
    code = (
        "import sys\n"
        "from evals import offline\n"
        "offline.forbid_network()\n"
        "from evals import suite\n"
        "_, _, runs = suite.replay_runs(sys.argv[1], sys.argv[2])\n"
        "print(len(runs), runs[0]['violation'])\n"
    )
    done = subprocess.run([sys.executable, "-B", "-c", code, str(root_of(tmp_path, partial=True)), str(tmp_path / "tasks")],
                          cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.split() == ["1", "None"]


class FakeRuntime:
    """The bedrock-runtime client under Strands' own BedrockModel."""

    class meta:
        region_name = model.REGION
        config = None

    def __init__(self, *entries):
        self.entries, self.requests = list(entries), []

    def converse(self, **request):
        self.requests.append(request)
        entry = self.entries.pop(0)
        if isinstance(entry, BaseException):
            raise entry
        return entry


def bedrock_model(runtime):
    """model.build()'s BedrockModel on a fake session: no AWS file, credential or connection is used."""
    from strands.models import BedrockModel

    class Session:
        region_name = model.REGION

        def client(self, *args, **kwargs):
            return runtime

    given = model.arguments(model.Settings(bedrock.MODEL_ID, bedrock.REGION))
    del given["region_name"]
    return BedrockModel(boto_session=Session(), **given)


@pytest.mark.parametrize("fails", [False, True])
def test_the_bedrock_model_of_strands_records_and_replays(tmp_path, fails):
    from botocore.exceptions import ClientError

    error = type("ModelErrorException", (ClientError,), {})({"Error": ModelErrorException.response["Error"]}, "Converse")
    runtime = FakeRuntime(response(evidence_use("node_disk")), error if fails else response(report()))
    llm = bedrock_model(runtime)
    path = suite.live(
        "2026-12-20", model_for=lambda *k: llm, tasks_dir=four_tasks(tmp_path), recordings=tmp_path / "rec",
        results=tmp_path / "res", log=lambda *_: None, **ONE)
    run = json.loads(path.read_text(encoding="utf-8"))["runs"][0]
    assert run["violation"] == ("model_error" if fails else None) and len(runtime.requests) == 2
    assert runtime.requests[0]["inferenceConfig"] == {"maxTokens": 2000, "temperature": 0.0}
    assert replays(tmp_path, partial=True)[1]["runs"] == [run]


# ---- the same requests as the Runtime, on every Python -------------------------------------------------

def test_the_forced_turn_sends_what_the_runtime_sends(tmp_path):
    """A text answer makes Strands force report_triage. BedrockModel keeps every tool on that turn; the
    wrapper must too, or the evaluation measures requests the Runtime never sends."""
    task = tasks.load_task(four_tasks(tmp_path) / TASK)
    sent = []
    for wrap in (lambda llm: llm, lambda llm: core_agent.RecordingModel(llm, None)):
        runtime = FakeRuntime(response(evidence_use("node_disk")), response(text="I am done.", stop="end_turn"),
                              response(report()))
        core_agent.core.run_through(contextlib.nullcontext(suite.TaskGateway(tmp_path / "tasks")), suite.entry_of(task),
                                    wrap(bedrock_model(runtime)), prompts.system_prompt())
        sent.append(runtime.requests)
    assert len(sent[0]) == 3 and sent[1] == sent[0]
    assert len(sent[0][2]["toolConfig"]["tools"]) > 1


def test_the_description_of_the_output_tool_does_not_depend_on_the_python_version():
    """Python 3.13 strips the indentation of a docstring, 3.12 does not; the description is part of
    every request, and so of its hash."""
    doc = output.report_triage.__doc__
    assert doc == inspect.cleandoc(doc) and "\n" in doc and "\n " not in doc


@pytest.mark.parametrize("turns", [1, 8])
def test_a_tool_use_stop_without_a_tool_call_is_the_models_answer_and_replays(tmp_path, turns):
    empty = response(text="I will look.", stop="tool_use")
    run = one(tmp_path, response(evidence_use("node_disk")), *[empty] * turns, response(report()))
    assert run["violation"] is None or run["final"]["action_class"] == "escalate"
    assert replays(tmp_path, partial=True)[1]["runs"] == [run]


# ---- what must never be graded, thrown away or repaired ----------------------------------------------

def _bug(*args, **kwargs):
    raise TypeError("a bug in our code")


@pytest.mark.parametrize("owner, name, entries", [
    (limits, "input_problems", [response(evidence_use("node_disk")), response(report())]),
    (tools.ToolRunner, "run", [response(evidence_use("node_disk"))]),
    (limits, "_bodies", [response(evidence_use("node_disk")), response(report())]),
    (core_agent.core.ResponseHook, "_after_model", [response(report())]),
])
def test_a_bug_around_the_model_stops_the_run_and_is_never_graded(tmp_path, monkeypatch, owner, name, entries):
    monkeypatch.setattr(owner, name, _bug)
    with pytest.raises(core_agent.HarnessError):
        one(tmp_path, *entries)
    assert not list(root_of(tmp_path, partial=True).glob("*/*/trial*")) and not (tmp_path / "res").exists()


def test_a_model_error_nothing_recorded_explains_is_not_graded(tmp_path, monkeypatch):
    """A failure no watched place sees: Strands' own loop."""
    from strands.event_loop import event_loop

    monkeypatch.setattr(event_loop, "_handle_tool_execution", _bug)
    with pytest.raises(core_agent.HarnessError, match="explains"):
        one(tmp_path, response(evidence_use("node_disk")), response(report()))


def test_the_watched_places_are_put_back(tmp_path):
    before = (limits.Guard._before_tool, tools.ToolRunner.run, core_agent.core.ResponseHook._after_model)
    one(tmp_path, response(report(**QUIET)))
    assert (limits.Guard._before_tool, tools.ToolRunner.run, core_agent.core.ResponseHook._after_model) == before


TOKEN = "Ab1" * 40  # redact() turns it into a marker that is much shorter


@pytest.mark.parametrize("blocks", [
    [report(**QUIET, summary="x" * 550 + " " + TOKEN)],  # 671 characters; redacted it would pass the limit of 600
    [report(**QUIET, revert_commit="someone@example.com")],
    [evidence_use("node_disk", pod="someone@example.com")],
    [{"text": '{"revert_commit": "someone@example.com"}'}],  # text that Strands would read as the answer
    [{"text": '{"revert_commit": '}, {"text": '"someone@example.com"}'}],  # the same answer in two blocks
    [evidence_use("node_disk", **{"someone@example.com": "x"})],  # a secret as a key
    [tool_use("report_triage", {**report(**QUIET)["toolUse"]["input"], "someone@example.com": "x"})],
    [{"text": "write to someone@"}, {"text": "example.com"}],  # split: nothing to redact in either block
])
def test_redaction_that_could_change_the_verdict_stops_the_run(tmp_path, blocks):
    with pytest.raises(core_agent.Redacted):
        one(tmp_path, response(*blocks))
    assert not list(root_of(tmp_path, partial=True).glob("*/*/trial*"))
    assert suite.load_manifest(root_of(tmp_path, partial=True))["discarded"] == {"input_tokens": 1000, "output_tokens": 50}


def test_redacted_text_that_is_no_answer_does_not_stop_the_run(tmp_path):
    """A brace alone does not make text an answer: Nova writes placeholders in its reasoning."""
    thought = response(text="{app} uses bearer authentication", stop="end_turn")
    run = one(tmp_path, thought, response(report(**QUIET)))
    assert run["violation"] is None
    first = json.loads((trial_dir(tmp_path) / "step1.json").read_text(encoding="utf-8"))
    assert "[REDACTED:bearer]" in first["response"]["output"]["message"]["content"][0]["text"]


class Unavailable(Exception):
    response = {"Error": {"Code": "ServiceUnavailableException", "Message": "Service capacity limit has been reached"}}


@pytest.fixture
def slept(monkeypatch):
    waits = []
    monkeypatch.setattr(suite.time, "sleep", waits.append)
    return waits


@pytest.mark.parametrize("error", [Unavailable(), ConnectionError("down")])
def test_a_transient_failure_of_the_model_call_runs_the_trial_again(tmp_path, slept, error):
    entries = [[response(evidence_use("node_disk")), error], [response(evidence_use("node_disk")), response(report())]]

    class Once(Runs):
        def __call__(self, task, config, trial):
            self.clients[(task, config, trial)] = Script(*entries.pop(0))
            return self.clients[(task, config, trial)]

    path = run_live(tmp_path, Once(), **ONE)
    assert json.loads(path.read_text(encoding="utf-8"))["runs"][0]["violation"] is None
    assert [w for w in slept if w in bedrock.BACKOFF_S] == [bedrock.BACKOFF_S[0]]
    assert suite.load_manifest(root_of(tmp_path, partial=True))["discarded"] == {"input_tokens": 1000, "output_tokens": 50}


def test_a_lasting_transient_failure_stops_the_run_after_the_backoff(tmp_path, slept):
    with pytest.raises(Unavailable):
        one(tmp_path, Unavailable())
    assert [w for w in slept if w in bedrock.BACKOFF_S] == list(bedrock.BACKOFF_S)


def refuse_renames(monkeypatch, times):
    real, failed = Path.replace, []

    def replace(self, target):
        if self.name.endswith(".tmp") and len(failed) < times:
            failed.append(self)
            raise PermissionError(13, "Access is denied")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", replace)


def test_a_refused_rename_is_tried_again(tmp_path, slept, monkeypatch):
    refuse_renames(monkeypatch, 3)
    one(tmp_path, response(evidence_use("node_disk")), response(report()))
    assert sorted(p.name for p in trial_dir(tmp_path).iterdir()) == ["step1.json", "step2.json"]


def test_a_verified_trial_that_cannot_be_renamed_is_kept_and_resume_finishes_it(tmp_path, slept, monkeypatch):
    refuse_renames(monkeypatch, len(suite.RENAME_WAIT_S) + 1)
    with pytest.raises(PermissionError):
        one(tmp_path, response(evidence_use("node_disk")), response(report()))
    unfinished = trial_dir(tmp_path).with_name("trial1.tmp")
    assert (unfinished / "step2.json").exists()
    assert suite.load_manifest(root_of(tmp_path, partial=True))["discarded"] == {"input_tokens": 0, "output_tokens": 0}
    runs = Fixed()  # no answers: a model call would fail
    run_live(tmp_path, runs, resume=True, **ONE)
    assert not runs.clients and sorted(p.name for p in trial_dir(tmp_path).iterdir()) == ["step1.json", "step2.json"]


def test_b_and_c_keep_one_interval_between_model_calls(tmp_path, monkeypatch):
    now, starts = [100.0], []

    def sleep(seconds):
        now[0] += seconds

    def answer_at(answer):
        starts.append(now[0])
        now[0] += 0.5
        return answer

    class Client:
        def converse(self, request):
            return bedrock.Call(answer_at(response(report(**QUIET))), 400, "", "")

    class Raw:
        def converse(self, **request):
            return answer_at(response(report(**QUIET)))

    live_client, pacer = bedrock.LiveClient, core_agent.Pacer
    monkeypatch.setattr(suite, "_runtime_model", lambda profile: ConverseModel(Client()))
    monkeypatch.setattr(core_agent, "Pacer", lambda: pacer(sleep, lambda: now[0]))
    monkeypatch.setattr(bedrock, "LiveClient", lambda profile: live_client(profile, sleep=sleep, clock=lambda: now[0], runtime=Raw()))
    suite.live("2026-12-20", ids=[TASK], config_names=("B", "C"), n=2, gateway=suite.TaskGateway(four_tasks(tmp_path)),
               tasks_dir=tmp_path / "tasks", recordings=tmp_path / "rec", results=tmp_path / "res", log=lambda *_: None)
    assert len(starts) == 4 and min(b - a for a, b in zip(starts, starts[1:])) >= bedrock.MIN_INTERVAL_S - 1e-6
