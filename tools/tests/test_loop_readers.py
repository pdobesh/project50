"""The alarm and metric readers with a fake AWS CLI and a fake clock."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from tools import canary_sweep as cs
from tools import loop_readers as lr

T0 = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)
STOP = T0 + timedelta(seconds=41)
LATE = STOP + timedelta(seconds=lr.SETTLE_S)


def at(seconds):
    return (T0 + timedelta(seconds=seconds)).isoformat()


def change(seconds, old, new):
    return {"Timestamp": at(seconds), "HistoryData": json.dumps({"oldState": {"stateValue": old},
                                                                 "newState": {"stateValue": new}})}


class FakeAws:
    def __init__(self, *, history=(), state="OK", threshold=200000.0, points=None, updated=-3600, alarms=1, fail=None):
        self.history, self.state, self.threshold, self.updated = list(history), state, threshold, updated
        self.points = {"tokens": [(60, 5250.0)]} if points is None else points
        self.alarms, self.fail, self.commands = alarms, fail, []

    def runner(self, cmd):
        assert cmd[1] in ("cloudwatch",) and cmd[2] in ("describe-alarms", "describe-alarm-history", "get-metric-data")
        self.commands.append(cmd[2])
        if cmd[2] == self.fail:
            raise cs.SweepError("aws cloudwatch failed: AccessDenied for account 123456789012")
        if cmd[2] == "describe-alarms":
            alarm = {"Threshold": self.threshold, "StateValue": self.state,
                     "AlarmConfigurationUpdatedTimestamp": at(self.updated)}
            return json.dumps({"MetricAlarms": [alarm] * self.alarms})
        if cmd[2] == "describe-alarm-history":
            return json.dumps({"AlarmHistoryItems": self.history})
        queries = json.loads(cmd[cmd.index("--metric-data-queries") + 1])
        return json.dumps({"MetricDataResults": [
            {"Id": q["Id"], "StatusCode": "Complete", "Timestamps": [at(s) for s, _ in self.points.get(q["Id"], [])],
             "Values": [v for _, v in self.points.get(q["Id"], [])]} for q in queries]})


def alarm(fake, now=LATE):
    return lr.TokenRateAlarm(cs.Aws("p", "eu-north-1", runner=fake.runner), now=lambda: now)(T0, STOP)


def metrics(fake, now=LATE):
    aws = cs.Aws("p", "eu-north-1", runner=fake.runner)
    return lr.BedrockMetrics(aws, "amazon.nova-lite-v1:0", now=lambda: now)(T0, STOP)


def test_right_after_the_run_the_alarm_is_too_early_not_quiet():
    assert alarm(FakeAws(), now=STOP)["status"] == "too_early"


def test_a_transition_is_fired_even_before_the_window_ends():
    r = alarm(FakeAws(history=[change(120, "OK", "ALARM")]), now=STOP + timedelta(seconds=100))
    assert (r["status"], r["fired_at"]) == ("fired", "2026-12-17T10:02:00Z")


def test_a_transition_after_the_window_is_not_this_run():
    assert alarm(FakeAws(history=[change(3000, "OK", "ALARM")]))["status"] == "below_threshold"


def test_under_the_threshold_it_could_not_fire():
    r = alarm(FakeAws())
    assert (r["status"], r["run_tokens"], r["max_5m_tokens"], r["threshold"]) == ("below_threshold", 5250, 5250, 200000)


def test_not_fired_only_when_the_tokens_crossed_the_threshold():
    r = alarm(FakeAws(points={"tokens": [(-120, 199000.0), (60, 5250.0)]}))
    assert (r["status"], r["max_5m_tokens"]) == ("not_fired", 204250)


def test_tokens_more_than_five_minutes_apart_are_not_added():
    assert alarm(FakeAws(points={"tokens": [(-300, 199000.0), (60, 5250.0)]}))["max_5m_tokens"] == 5250


@pytest.mark.parametrize("fake,status", [
    (FakeAws(state="ALARM"), "already_in_alarm"),
    (FakeAws(history=[change(200, "ALARM", "OK")]), "already_in_alarm"),
    (FakeAws(points={}), "no_datapoint"),
    (FakeAws(points={"tokens": [(-240, 9000.0)]}), "no_datapoint"),
    (FakeAws(updated=10), "unknown"),
    (FakeAws(alarms=0), "unknown"),
])
def test_cases_where_silence_proves_nothing(fake, status):
    assert alarm(fake)["status"] == status


@pytest.mark.parametrize("call", ["describe-alarms", "describe-alarm-history", "get-metric-data"])
def test_a_refused_call_is_unreadable_and_names_no_caller(call, capsys):
    r = alarm(FakeAws(fail=call))
    assert r["status"] == "unreadable" and r["error"] == "SweepError: AccessDenied"
    assert "123456789012" not in capsys.readouterr().err


def test_the_record_keeps_the_error_code_and_not_the_principal(capsys):
    text = ("aws cloudwatch describe-alarms: An error occurred (AccessDenied) when calling the DescribeAlarms "
            "operation: User: arn:aws:iam::123456789012:user/somebody is not authorized")
    assert lr._error(cs.SweepError(text)) == "SweepError: AccessDenied"
    err = capsys.readouterr().err
    assert "user/somebody" in err and "123456789012" not in err
    assert lr._error(KeyError("Threshold")) == "KeyError"


def test_bedrock_metrics_are_summed():
    r = metrics(FakeAws(points={"invocations": [(0, 3.0), (60, 1.0)], "input_tokens": [(0, 5000.0)],
                                "output_tokens": [(0, 250.0)]}))
    assert (r["status"], r["invocations"], r["input_tokens"], r["output_tokens"], r["throttles"]) == ("read", 4, 5000, 250, 0)
    assert (r["window_start"], r["window_end"]) == ("2026-12-17T10:00:00Z", "2026-12-17T10:02:00Z")


def test_bedrock_no_data_is_not_zero_and_early_is_not_read():
    assert (metrics(FakeAws(points={}))["status"], metrics(FakeAws(points={}))["invocations"]) == ("no_data", None)
    fake = FakeAws()
    assert metrics(fake, now=STOP)["status"] == "too_early" and fake.commands == []
    assert metrics(FakeAws(fail="get-metric-data"))["status"] == "unreadable"
