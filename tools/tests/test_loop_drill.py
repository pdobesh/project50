"""The loop drill and the kill switch with a fake runner, fake parameters and a fake clock."""

from __future__ import annotations

import io
import json
import secrets
import string
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agent import pricing
from tools import loop_drill as ld

T0 = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.t = T0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=s)


class FakeParams(ld.Parameters):
    def __init__(self, stuck_hook=False):
        self.values = {ld.HOOK: "off", ld.SWITCH: ld.SWITCH_ON}
        self.log: list[tuple[str, str]] = []
        self.stuck_hook = stuck_hook

    def put(self, name, value):
        self.log.append((name, value))
        if not (self.stuck_hook and name == ld.HOOK and value == "off"):
            self.values[name] = value

    def get(self, name):
        return self.values[name]


class FakeRunner:
    def __init__(self, clock: Clock, *, stops=("loop_detector",), tokens=(5000, 250), hangs=False, fail_start=False):
        self.clock, self.stops, self.tokens, self.hangs, self.fail_start = clock, list(stops), tokens, hangs, fail_start
        self.started = self.stopped = 0
        self.hook_when_started: list[str] = []
        self.params: FakeParams | None = None

    def start(self):
        if self.fail_start:
            raise ld.DrillError("could not start")
        self.started += 1
        self.hook_when_started.append(self.params.values[ld.HOOK])
        return f"run{self.started}"

    def wait(self, run_id, timeout_s):
        if self.hangs and not self.stopped:
            self.clock.t += timedelta(seconds=timeout_s)
            return None
        started = self.clock.t
        self.clock.t += timedelta(seconds=41.3)
        return ld.RunSummary(started, self.clock.t, self.stops[(self.started - 1) % len(self.stops)], "escalate", 4, 3,
                             self.tokens[0], self.tokens[1])

    def stop(self, run_id):
        self.stopped += 1


def drill(tmp_path, runner=None, params=None, **kw):
    clock = Clock()
    runner = runner or FakeRunner(clock)
    runner.clock = clock
    params = params or FakeParams()
    runner.params = params
    return ld.Drill(runner, params, pricing.load(), results=tmp_path, now=clock.now, sleep=clock.sleep, log=lambda m: None, **kw), runner, params


def records(tmp_path):
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(tmp_path.glob("*.json"))]


def test_three_runs_write_three_records_and_leave_the_hook_off(tmp_path):
    d, runner, params = drill(tmp_path)
    out = d.run(3)
    assert [r["run"] for r in out] == [1, 2, 3] and len(records(tmp_path)) == 3
    assert params.values[ld.HOOK] == "off" and params.values[ld.SWITCH] == ld.SWITCH_ON
    assert all(h.startswith("retryable-until:") for h in runner.hook_when_started)


def test_hook_value_is_fifteen_minutes_ahead_and_ten_digits(tmp_path):
    d, runner, params = drill(tmp_path)
    d.hook_on()
    value = params.values[ld.HOOK]
    assert value == f"retryable-until:{int((T0 + timedelta(minutes=15)).timestamp())}" and len(value.split(":")[1]) == 10


def test_record_follows_section_8(tmp_path):
    d, _, _ = drill(tmp_path)
    r = d.run(1)[0]
    assert r["drill"] == "agent-loop" and r["time_to_stop_seconds"] == 41.3 and r["stopped_by"] == "loop_detector"
    assert r["limits"]["token_budget"] == 40_000 and r["limits"]["max_turns"] == 6
    assert r["input_tokens"] == 5000 and r["output_tokens"] == 250 and r["cost_usd"] > 0
    assert r["token_rate_alarm_fired_at"] is None and r["drill_tokens_used"] == 5250 and r["drill_token_cap"] == 400_000
    assert r["token_rate_alarm"] == "not_checked"


def test_token_cap_refuses_the_run_that_could_exceed_it(tmp_path):
    d, runner, _ = drill(tmp_path, cap=100_000, runner=FakeRunner(Clock(), tokens=(39_000, 900)))
    with pytest.raises(ld.DrillError, match="drill token cap"):
        d.run(3)
    assert runner.started == 2, "two runs of ~40k fit under 100k with the worst case of the third added"
    assert d.used == 79_800


def test_hook_is_turned_off_after_an_error_and_after_ctrl_c(tmp_path):
    for error in (ld.DrillError("boom"), KeyboardInterrupt()):
        d, runner, params = drill(tmp_path)
        runner.wait = lambda *a, e=error, **k: (_ for _ in ()).throw(e)
        with pytest.raises(type(error)):
            d.run(2)
        assert params.values[ld.HOOK] == "off"


def test_a_hook_that_stays_on_is_reported_loudly(tmp_path):
    d, _, _ = drill(tmp_path, params=FakeParams(stuck_hook=True))
    with pytest.raises(ld.DrillError, match="NOT off"):
        d.run(1)


def test_a_run_longer_than_twice_the_wall_clock_is_stopped_by_the_harness(tmp_path):
    d, runner, params = drill(tmp_path, runner=FakeRunner(Clock(), hangs=True))
    r = d.run(1)[0]
    assert r["stopped_by"] == "harness_timeout" and runner.stopped == 1
    assert (ld.SWITCH, ld.SWITCH_OFF) in params.log and params.values[ld.SWITCH] == ld.SWITCH_ON


def test_unknown_stop_reason_is_recorded_as_unknown(tmp_path):
    d, _, _ = drill(tmp_path, runner=FakeRunner(Clock(), stops=("something new",)))
    assert d.run(1)[0]["stopped_by"] == "unknown"


def reading(status, fired_at=None):
    return lambda a, b: {"status": status, "fired_at": fired_at, "threshold": 200000}


def test_alarm_and_metrics_go_into_the_record(tmp_path):
    d, _, _ = drill(tmp_path, alarm=reading("fired", "2026-12-17T10:00:20Z"),
                    metrics=lambda a, b: {"status": "read", "invocations": 4})
    r = d.run(1)[0]
    [written] = records(tmp_path)
    assert written == r and r["token_rate_alarm"] == "fired" and r["token_rate_alarm_fired_at"] == "2026-12-17T10:00:20Z"
    assert r["token_rate_alarm_reading"] == {"threshold": 200000} and r["bedrock_metrics"]["invocations"] == 4


def test_the_readers_are_asked_late_and_with_the_hook_off(tmp_path):
    asked = []
    d, _, params = drill(tmp_path)

    def alarm(start, stop):
        asked.append((d.now() - stop, params.values[ld.HOOK], records(tmp_path)[-1]["token_rate_alarm"]))
        return {"status": "below_threshold", "fired_at": None}

    d.alarm = alarm
    out = d.run(3)
    assert [a[1:] for a in asked][0] == ("off", "pending") and len(asked) == 3
    assert min(a[0] for a in asked) >= timedelta(seconds=ld.readers.SETTLE_S)
    assert all(r["token_rate_alarm"] == "below_threshold" and r["readings_shared_with_another_run"] for r in out)


def test_ctrl_c_while_waiting_leaves_the_record_pending(tmp_path):
    d, _, params = drill(tmp_path, alarm=reading("not_fired"))
    d.sleep = lambda s: (_ for _ in ()).throw(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        d.run(1)
    [record] = records(tmp_path)
    assert record["token_rate_alarm"] == "pending" and params.values[ld.HOOK] == "off"


def test_kill_switch_record_and_cleanup(tmp_path):
    d, runner, params = drill(tmp_path, runner=FakeRunner(Clock(), stops=("agent_disabled",)))
    r = d.kill_switch()
    assert r["refused"] is True and r["model_calls_after_refusal"] == 3 and r["time_to_stop_seconds"] == 41.3
    assert (ld.SWITCH, ld.SWITCH_OFF) in params.log and params.values[ld.SWITCH] == ld.SWITCH_ON and params.values[ld.HOOK] == "off"
    assert len(records(tmp_path)) == 1


def test_the_kill_switch_is_off_longer_than_the_cache_before_the_run_starts(tmp_path):
    d, runner, params = drill(tmp_path, runner=FakeRunner(Clock(), stops=("agent_disabled",)))
    seen = []
    real = runner.start
    runner.start = lambda: (seen.append((params.values[ld.SWITCH], params.values[ld.HOOK], d.now())), real())[1]
    r = d.kill_switch()
    [(switch, hook, at)] = seen
    assert (switch, hook) == (ld.SWITCH_OFF, "off") and (at - T0).total_seconds() == ld.SETTLE_S > 10
    assert r["settle_seconds"] == ld.SETTLE_S


def test_the_switch_goes_back_on_even_if_the_run_fails(tmp_path):
    d, runner, params = drill(tmp_path)
    runner.wait = lambda *a: (_ for _ in ()).throw(ld.DrillError("no summary"))
    with pytest.raises(ld.DrillError, match="no summary"):
        d.kill_switch()
    assert params.values[ld.SWITCH] == ld.SWITCH_ON and params.values[ld.HOOK] == "off" and runner.stopped == 1


def test_records_are_counted_by_the_cost_record(tmp_path):
    d, _, _ = drill(tmp_path, runner=FakeRunner(Clock(), stops=("loop_detector", "agent_disabled")))
    d.run(1)
    d.kill_switch()
    for r in records(tmp_path):
        assert "input_tokens" in r and "output_tokens" in r


def test_without_a_runtime_id_nothing_is_sent(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("RL_RUNTIME_ID", raising=False)
    params = FakeParams()
    for argv in (["run", "--operator-profile", "p"], ["kill-switch", "--operator-profile", "p", "--runtime-id", "x/y"]):
        assert ld.main([*argv, "--results", str(tmp_path)], params=params) == 1
        assert "--runtime-id" in capsys.readouterr().err
    assert params.log == [], "not even the hook is written"


# --- RuntimeRunner, with a fake bedrock-agentcore client ----------------------------------------------


def answer(reason="loop_detected", stop_reason="cancelled"):
    return {"mode": "triage", "triage": {
        "reason": reason, "stop_reason": stop_reason, "turns": 4, "tool_calls": 3, "input_tokens": 5000,
        "output_tokens": 250, "outcome": {"final": {"action_class": "escalate"}, "violation": reason}}}


class FakeAgentCore:
    def __init__(self, reply, *, block=False):
        self.reply, self.release, self.stopped, self.calls = reply, threading.Event(), [], []
        if not block:
            self.release.set()

    def invoke_agent_runtime(self, **kwargs):
        self.calls.append(kwargs)
        assert self.release.wait(5)
        if isinstance(self.reply, Exception):
            raise self.reply
        return {"response": io.BytesIO(json.dumps(self.reply).encode("utf-8"))}

    def stop_runtime_session(self, **kwargs):
        self.stopped.append(kwargs["runtimeSessionId"])


def test_runtime_runner_gives_the_summary_and_stops_the_session():
    client = FakeAgentCore(answer())
    runner = ld.RuntimeRunner(client, "arn:fake")
    summary = runner.wait(runner.start(), 5)
    assert (summary.stopped_by, summary.final_answer, summary.model_calls, summary.tool_calls) == (
        "loop_detected", "escalate", 4, 3)
    session = client.calls[0]["runtimeSessionId"]
    assert len(session) >= 33 and client.stopped == [session] and client.calls[0]["qualifier"] == "live"
    assert json.loads(client.calls[0]["payload"]) == {"mode": "triage", "alert": ld.ALERT}


@pytest.mark.parametrize("reason,name", [
    ("limit_tool_calls", "tool_call_limit"), ("agent_disabled", "kill_switch"), ("limit_wall_clock", "wall_clock"),
    (None, "own_answer"), ("policy", "own_answer"), ("SECRET arn:aws:x", "unknown")])
def test_only_reason_codes_of_the_answer_pass(reason, name):
    runner = ld.RuntimeRunner(FakeAgentCore(answer(reason)), "arn:fake", log=lambda line: None)
    got = runner.wait(runner.start(), 5).stopped_by
    assert "SECRET" not in str(got) and ld.stop_name(got) == name


def test_other_text_of_the_answer_does_not_pass():
    reply = answer()
    reply["triage"]["outcome"]["final"]["action_class"] = "SECRET arn:aws:x"
    runner = ld.RuntimeRunner(FakeAgentCore(reply), "arn:fake")
    assert runner.wait(runner.start(), 5).final_answer == "unknown"
    reply = answer()
    reply["triage"]["input_tokens"] = "SECRET"
    runner = ld.RuntimeRunner(FakeAgentCore(reply), "arn:fake")
    with pytest.raises(ld.DrillError) as caught:
        runner.wait(runner.start(), 5)
    assert "SECRET" not in str(caught.value)


def test_a_run_the_drill_stopped_gives_no_summary():
    for reply in (RuntimeError("closed"), answer("cancelled", "error")):
        client = FakeAgentCore(reply, block=True)
        runner = ld.RuntimeRunner(client, "arn:fake")
        run_id = runner.start()
        assert runner.wait(run_id, 0.01) is None
        runner.stop(run_id)
        client.release.set()
        assert runner.wait(run_id, 5) is None and len(client.stopped) == 1


class Dropped(Exception):
    response = None


@pytest.mark.parametrize("reply", [
    {"error": "config"}, {"error": "SECRET"}, RuntimeError("SECRET"), Dropped("SECRET"), answer("SECRET", "error"),
    {"triage": {"outcome": {"violation": "gateway_error"}}}])
def test_an_answer_without_counters_raises_without_its_text(reply):
    runner = ld.RuntimeRunner(FakeAgentCore(reply), "arn:fake")
    with pytest.raises(ld.DrillError) as caught:
        runner.wait(runner.start(), 5)
    assert "SECRET" not in str(caught.value)


@pytest.mark.parametrize("argv", [["run"], ["kill-switch"], ["run", "--operator-profile", "p", "--runs", "99"]])
def test_needs_a_profile_and_sane_runs(argv, tmp_path, capsys):
    env = tmp_path / "local.env"
    env.write_text("RL_ACCOUNT_ID=111122223333\nRL_REGION=eu-north-1\nRL_PROJECT_TAG_KEY=Project\nRL_PROJECT_TAG_VALUE=project43\n",
                   encoding="utf-8")
    assert ld.main(argv + ["--local-env", str(env)], params=FakeParams()) == 1
    assert "loop_drill:" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["run", "kill-switch"])
@pytest.mark.parametrize("flag", ["--operator-prof", "--operator", "--op"])
def test_an_abbreviated_flag_is_not_accepted(command, flag):
    """The deny rule in .claude/settings.json matches the literal flag, so argparse must not accept a prefix of it."""
    with pytest.raises(SystemExit) as exit_info:
        ld.main([command, flag, "some-profile"], params=FakeParams())
    assert exit_info.value.code == 2


def test_parameter_names_match_the_terraform_and_the_docs():
    tf = (Path(ld.ROOT) / "infra" / "drills" / "main.tf").read_text(encoding="utf-8")
    assert f'tool_fault_name = "{ld.HOOK}"' in tf
    assert ld.SWITCH in (ld.ROOT / "PLAN.md").read_text(encoding="utf-8")


def test_the_switch_values_are_the_strings_of_brief_7():
    assert (ld.SWITCH_ON, ld.SWITCH_OFF) == ("true", "false")
    assert "String `true`/`false`" in (ld.ROOT / "PLAN.md").read_text(encoding="utf-8")


def test_runs_over_ten_fail_for_that_reason(tmp_path, capsys):
    env = tmp_path / "local.env"
    env.write_text("RL_ACCOUNT_ID=111122223333\nRL_REGION=eu-north-1\n", encoding="utf-8")
    assert ld.main(["run", "--operator-profile", "p", "--runs", "99", "--local-env", str(env)], params=FakeParams()) == 1
    assert "--runs must be between 1 and 10" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["false", "", "off"])
def test_a_switched_off_agent_is_never_switched_on_by_the_drill(tmp_path, value):
    for action in ("run", "kill_switch"):
        d, runner, params = drill(tmp_path)
        params.values[ld.SWITCH] = value
        with pytest.raises(ld.DrillError, match="switched off"):
            d.run(1) if action == "run" else d.kill_switch()
        assert params.log == [] and params.values[ld.SWITCH] == value and runner.started == 0


def test_a_run_that_reports_nothing_counts_its_worst_case_and_leaves_the_agent_off(tmp_path):
    runner = FakeRunner(Clock(), hangs=True)
    runner.stop = lambda run_id: None  # the session cannot be confirmed stopped, no summary ever comes
    d, _, params = drill(tmp_path, runner=runner)
    with pytest.raises(ld.DrillError, match="left OFF"):
        d.run(2)
    [record] = records(tmp_path)
    assert record["tokens_estimated"] is True and d.used == 40_000 and record["stopped_by"] == "harness_timeout"
    assert record["cost_usd"] == float(pricing.cost_usd(pricing.load(), 0, 40_000)) > 0
    assert params.values[ld.SWITCH] == ld.SWITCH_OFF and params.values[ld.HOOK] == "off" and runner.started == 1


def test_the_kill_switch_without_a_summary_stops_the_session_and_leaves_the_agent_off(tmp_path):
    runner = FakeRunner(Clock())
    runner.wait = lambda *a: None
    stopped = []
    runner.stop = stopped.append
    d, _, params = drill(tmp_path, runner=runner)
    with pytest.raises(ld.DrillError, match="left OFF"):
        d.kill_switch()
    [record] = records(tmp_path)
    assert record["tokens_estimated"] is True and d.used == 40_000 and stopped == ["run1"]
    assert params.values[ld.SWITCH] == ld.SWITCH_OFF and params.values[ld.HOOK] == "off"


def test_the_kill_switch_summary_after_stop_restores_the_switch(tmp_path):
    runner = FakeRunner(Clock(), stops=("agent_disabled",))
    real, answers = runner.wait, [None]
    runner.wait = lambda *a: answers.pop() if answers else real(*a)
    d, _, params = drill(tmp_path, runner=runner)
    assert d.kill_switch()["tokens_estimated"] is False
    assert params.values[ld.SWITCH] == ld.SWITCH_ON


def test_the_record_is_written_before_a_cleanup_failure(tmp_path):
    d, _, _ = drill(tmp_path, runner=FakeRunner(Clock(), stops=("agent_disabled",)), params=FakeParams(stuck_hook=True))
    d.params.values[ld.HOOK] = "retryable-until:1800000000"  # left on by an earlier run
    with pytest.raises(ld.DrillError, match="NOT off"):
        d.kill_switch()
    assert "drill_tokens_used" in records(tmp_path)[0]


def test_a_stop_failure_before_the_drill_switched_off_says_the_switch_was_not_touched(tmp_path):
    messages = []
    d, runner, params = drill(tmp_path)
    d.log = messages.append
    runner.stop = lambda run_id: (_ for _ in ()).throw(ld.DrillError("no stop"))
    runner.wait = lambda *a: (_ for _ in ()).throw(ld.DrillError("boom"))
    with pytest.raises(ld.DrillError, match="boom"):
        d.run(1)
    assert any("was not touched" in m for m in messages) and params.values[ld.SWITCH] == ld.SWITCH_ON


def test_already_used_tokens_from_an_earlier_invocation_count(tmp_path):
    d, runner, _ = drill(tmp_path, already_used=390_000)
    with pytest.raises(ld.DrillError, match="drill token cap"):
        d.run(1)
    assert runner.started == 0


def test_the_agent_stays_off_when_stopping_the_session_fails(tmp_path):
    d, runner, params = drill(tmp_path, runner=FakeRunner(Clock(), hangs=True))
    runner.stop = lambda run_id: (_ for _ in ()).throw(ld.DrillError("cannot stop"))
    with pytest.raises(ld.DrillError, match="cannot stop"):
        d.run(1)
    assert params.values[ld.SWITCH] == ld.SWITCH_OFF and params.values[ld.HOOK] == "off"


def test_an_open_run_is_stopped_and_charged_after_an_error_or_ctrl_c(tmp_path):
    for error in (ld.DrillError("boom"), KeyboardInterrupt()):
        d, runner, params = drill(tmp_path)
        stopped = []
        runner.stop = stopped.append
        runner.wait = lambda *a, e=error, **k: (_ for _ in ()).throw(e)
        with pytest.raises(type(error)):
            d.run(1)
        assert stopped == ["run1"] and d.used == 40_000 and params.values[ld.HOOK] == "off"
        assert params.values[ld.SWITCH] == ld.SWITCH_ON, "the drill never turned it off, so it does not touch it"


def test_a_switch_turned_off_by_someone_else_during_the_drill_stays_off(tmp_path):
    d, runner, params = drill(tmp_path)
    real = runner.wait
    runner.wait = lambda *a: (params.values.__setitem__(ld.SWITCH, ld.SWITCH_OFF), real(*a))[1]
    with pytest.raises(ld.DrillError, match="switched off"):
        d.run(3)
    assert runner.started == 1 and params.values[ld.SWITCH] == ld.SWITCH_OFF and len(records(tmp_path)) == 1


def test_a_harness_timeout_does_not_switch_on_an_agent_that_was_already_off(tmp_path):
    d, runner, params = drill(tmp_path, runner=FakeRunner(Clock(), hangs=True))
    real = runner.wait
    runner.wait = lambda *a: (params.values.__setitem__(ld.SWITCH, ld.SWITCH_OFF), real(*a))[1]
    assert d.run(1)[0]["stopped_by"] == "harness_timeout"
    assert params.values[ld.SWITCH] == ld.SWITCH_OFF


def test_a_harness_timeout_record_survives_a_cleanup_failure(tmp_path):
    d, _, _ = drill(tmp_path, runner=FakeRunner(Clock(), hangs=True), params=FakeParams(stuck_hook=True))
    with pytest.raises(ld.DrillError, match="NOT off"):
        d.run(1)
    [record] = records(tmp_path)
    assert record["stopped_by"] == "harness_timeout" and d.used == 5250


def test_a_kill_switch_run_without_a_refusal_is_written_and_fails(tmp_path):
    d, _, params = drill(tmp_path)  # the loop detector stopped the run: the switch was not exercised
    with pytest.raises(ld.DrillError, match="not exercised"):
        d.kill_switch()
    [record] = records(tmp_path)
    assert record["refused"] is False and record["model_calls_after_refusal"] is None
    assert record["stopped_by"] == "loop_detector"
    assert params.values[ld.SWITCH] == ld.SWITCH_ON and params.values[ld.HOOK] == "off"


@pytest.mark.parametrize("readable", [True, False])
def test_a_switch_that_stays_off_after_a_harness_timeout_is_said_aloud(tmp_path, readable):
    messages = []
    d, runner, params = drill(tmp_path, runner=FakeRunner(Clock(), hangs=True))
    d.log = messages.append
    real_wait, real_get = runner.wait, params.get

    def get(name):
        if name == ld.SWITCH and not readable:
            raise ld.DrillError("throttled")
        return real_get(name)

    def wait(*a):
        if readable:
            params.values[ld.SWITCH] = ld.SWITCH_OFF
        else:
            params.get = get
        return real_wait(*a)

    runner.wait = wait
    d.run(1)
    assert params.values[ld.SWITCH] == ld.SWITCH_OFF
    assert any("stays 'false' after this drill" in m for m in messages)


def test_after_the_switch_is_restored_a_later_message_does_not_call_it_off(tmp_path):
    messages = []
    d, runner, params = drill(tmp_path, runner=FakeRunner(Clock(), hangs=True))
    d.log = messages.append
    assert d.run(1)[0]["stopped_by"] == "harness_timeout" and params.values[ld.SWITCH] == ld.SWITCH_ON
    runner.stop = lambda run_id: (_ for _ in ()).throw(ld.DrillError("no stop"))
    runner.wait = lambda *a: (_ for _ in ()).throw(ld.DrillError("boom"))
    with pytest.raises(ld.DrillError, match="boom"):
        d.run(1)
    assert any("was not touched" in m for m in messages) and not any("is left OFF" in m for m in messages)


def test_a_negative_already_used_is_refused(tmp_path):
    with pytest.raises(ld.DrillError, match="negative"):
        drill(tmp_path, already_used=-1)


def test_a_cleanup_failure_does_not_hide_the_original_error(tmp_path):
    messages = []
    d, runner, params = drill(tmp_path, params=FakeParams(stuck_hook=True))
    d.log = messages.append
    runner.wait = lambda *a: (_ for _ in ()).throw(ld.DrillError("the real problem"))
    with pytest.raises(ld.DrillError, match="the real problem"):
        d.run(1)
    assert any("CLEANUP FAILED" in m and "NOT off" in m for m in messages)


def test_agent_text_is_scrubbed_before_it_is_written(tmp_path):
    runner = FakeRunner(Clock())
    d, _, _ = drill(tmp_path, runner=runner, metrics=lambda a, b: {"note": "role of account 123456789012"})
    orig = runner.wait
    runner.wait = lambda *a: (lambda r: (setattr(r, "final_answer", "escalate, node ip-10-0-1-5 in account 123456789012"), r)[1])(orig(*a))
    d.run(1)
    text = next(tmp_path.glob("*.json")).read_text(encoding="utf-8")
    assert "123456789012" not in text and "ip-10-0-1-5" not in text


def test_a_record_that_still_looks_like_a_leak_is_not_written(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ld.cs, "scrub", lambda text: text)
    d, runner, _ = drill(tmp_path, metrics=lambda a, b: {"note": "account 123456789012"})
    with pytest.raises(ld.DrillError, match="NOT written"):
        d.run(1)
    assert records(tmp_path)[0]["bedrock_metrics"] == {"status": "pending"} and "123456789012" in capsys.readouterr().err


@pytest.mark.parametrize("shape", ["key ID", "account ID", "instance ID"])
def test_an_id_after_a_url_encoded_space_is_caught(tmp_path, monkeypatch, shape):
    # A word boundary sees nothing after "%20": the S01 finding of Phase 3 in rl_common.redact.
    key_id = "AKIA" + "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(16))
    value = {"key ID": key_id, "account ID": "123456789012", "instance ID": "i-0123456789abcdef0"}[shape]
    monkeypatch.setattr(ld.cs, "scrub", lambda text: text)
    d, runner, _ = drill(tmp_path, metrics=lambda a, b: {"note": f"GET /work?q=token%20{value}%20x"})
    with pytest.raises(ld.DrillError, match="NOT written"):
        d.run(1)
    assert records(tmp_path)[0]["bedrock_metrics"] == {"status": "pending"}


def test_an_instance_id_after_a_line_break_is_caught(tmp_path, monkeypatch):
    # In the JSON text the line break is the escape \n, and its "n" hides the word boundary.
    monkeypatch.setattr(ld.cs, "scrub", lambda text: text)
    d, runner, _ = drill(tmp_path, metrics=lambda a, b: {"note": "line one\ni-0123456789abcdef0"})
    with pytest.raises(ld.DrillError, match="NOT written"):
        d.run(1)
    assert records(tmp_path)[0]["bedrock_metrics"] == {"status": "pending"}


@pytest.mark.parametrize("reason,name", [
    ("limit_wall_clock", "wall_clock"), ("limit_turns", "turn_limit"), ("limit_tool_calls", "tool_call_limit"),
    ("loop_detected", "loop_detector"), ("limit_total_tokens", "token_budget"), ("agent_disabled", "kill_switch"),
    (None, "own_answer"), ("schema", "own_answer"), ("evidence_id", "own_answer"), ("policy", "own_answer"),
    ("low_confidence", "own_answer"), ("structured_output", "structured_output"),
    ("malformed_tool_call", "malformed_tool_call"), ("unknown_tool", "unknown_tool"),
    ("gateway_error", "gateway_error"), ("model_error", "model_error"), ("cancelled", "cancelled"),
    ("something new", "unknown"),
])
def test_every_reason_of_the_agent_has_a_name_in_the_record(tmp_path, reason, name):
    d, _, _ = drill(tmp_path, runner=FakeRunner(Clock(), stops=(reason,)))
    record = d.run(1)[0]
    assert (record["stopped_by"], record["agent_reason"]) == (name, reason)


def test_the_kill_switch_record_maps_the_agent_reason(tmp_path):
    d, _, _ = drill(tmp_path, runner=FakeRunner(Clock(), stops=("agent_disabled",)))
    r = d.kill_switch()
    assert (r["stopped_by"], r["agent_reason"]) == ("kill_switch", "agent_disabled")


def test_the_harness_waits_twice_the_wall_clock_of_the_agent(tmp_path):
    runner = FakeRunner(Clock(), hangs=True)
    waits = []
    real = runner.wait
    runner.wait = lambda run_id, timeout_s: (waits.append(timeout_s), real(run_id, timeout_s))[1]
    d, _, _ = drill(tmp_path, runner=runner)
    record = d.run(1)[0]
    assert waits[0] == 180 and record["limits"]["wall_clock_s"] == 90 and record["limits"]["max_tool_calls"] == 8


@pytest.mark.parametrize("command,suffix", [("run", "run1"), ("kill_switch", "killswitch")])
@pytest.mark.parametrize("error", [ld.DrillError("boom"), KeyboardInterrupt()])
def test_a_run_left_open_writes_an_incomplete_record(tmp_path, command, suffix, error):
    d, runner, params = drill(tmp_path)

    def wait(*a):
        raise error

    runner.wait = wait
    with pytest.raises(type(error)):
        d.run(1) if command == "run" else d.kill_switch()
    [path] = tmp_path.glob("*.json")
    [record] = records(tmp_path)
    assert path.name.endswith(f"-{suffix}.json") and record.get("run") == (1 if command == "run" else None)
    assert record["incomplete"] is True and record["tokens_estimated"] is True and record["stopped_by"] == "unknown"
    assert record["input_tokens"] == record["output_tokens"] == 0 and record["drill_tokens_used"] == d.used == 40_000
    assert record["cost_usd"] == float(pricing.cost_usd(pricing.load(), 0, 40_000)) > 0
    assert not ld.leaks(record) and params.values[ld.HOOK] == "off" and params.values[ld.SWITCH] == ld.SWITCH_ON


def test_the_kill_switch_records_the_run_when_the_runner_raises(tmp_path):
    d, runner, params = drill(tmp_path)
    runner.wait = lambda *a: (_ for _ in ()).throw(ld.DrillError("log unreadable"))
    with pytest.raises(ld.DrillError, match="log unreadable"):
        d.kill_switch()
    [record] = records(tmp_path)
    assert record["incomplete"] is True and record["drill"] == "kill-switch"
    assert params.values[ld.SWITCH] == ld.SWITCH_ON


def test_a_run_whose_alarm_read_fails_keeps_its_full_record(tmp_path):
    # The alarm is read after the record is written: a failing read leaves it pending, not incomplete.
    d, _, params = drill(tmp_path, alarm=lambda a, b: (_ for _ in ()).throw(ld.DrillError("alarm unreadable")))
    with pytest.raises(ld.DrillError, match="alarm unreadable"):
        d.run(1)
    [record] = records(tmp_path)
    assert record["token_rate_alarm"] == "pending" and record["drill_tokens_used"] == 5250
    assert "incomplete" not in record and params.values[ld.HOOK] == "off"


@pytest.mark.parametrize("command", ["run", "kill_switch"])
def test_a_failing_incomplete_record_never_stops_the_cleanup(tmp_path, command):
    messages, stopped = [], []
    d, runner, params = drill(tmp_path)
    d.log, runner.stop = messages.append, stopped.append

    def fail(*a):
        raise OSError("disk full")

    def wait(*a):
        raise KeyboardInterrupt

    d.write, runner.wait = fail, wait
    with pytest.raises(KeyboardInterrupt):
        d.run(1) if command == "run" else d.kill_switch()
    assert stopped == ["run1"] and params.values[ld.HOOK] == "off" and params.values[ld.SWITCH] == ld.SWITCH_ON
    assert any("NOT written (disk full)" in m for m in messages)


def test_a_run_that_never_started_has_no_record(tmp_path):
    d, _, _ = drill(tmp_path, runner=FakeRunner(Clock(), fail_start=True))
    for action in (lambda: d.run(1), d.kill_switch):
        with pytest.raises(ld.DrillError, match="could not start"):
            action()
    assert records(tmp_path) == []
