"""Read-only readers for the loop drill: the token-rate alarm of Brief 7 and the Bedrock metrics.

Neither writes anything. Both are asked after the drill has switched its hook off, because nothing they
read is there when a run ends: the agent logs `tokens_total` in one line at the END of a run, the metric
filter turns it into a datapoint, and only then can the alarm see it (period 300 s). An alarm read too
early says `too_early`, never `not_fired`.

    fired             a transition into ALARM between the start of the run and SETTLE_S after its end
    not_fired         the tokens crossed the threshold, SETTLE_S passed, and there is no transition
    below_threshold   the run's datapoint arrived but no 5-minute sum crossed the threshold: it could not fire
    already_in_alarm  in ALARM when the run started (or earlier in the window): no new transition to see
    too_early         SETTLE_S has not passed
    no_datapoint      no tokens_total for the run in the metric (no run line, or the filter did not match)
    unknown           no such alarm, or its configuration changed since the run started
    unreadable        AWS refused or answered in an unexpected shape
"""

from __future__ import annotations

import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Callable

from tools import canary_sweep as cs

# Brief 7, infra/modules/agent-runtime/observability.tf: "${var.name}-tokens-5m" with name = rl_agent,
# metric RL/Agent tokens_total (no dimensions), Sum, period 300, one period, treat_missing_data notBreaching.
ALARM_NAME = "rl_agent-tokens-5m"
NAMESPACE, METRIC = "RL/Agent", "tokens_total"
PERIOD_S = 300
LAG_S = 180          # log delivery, metric filter, alarm evaluation: a margin, not a documented bound
SETTLE_S = PERIOD_S + LAG_S

BEDROCK = {"invocations": "Invocations", "input_tokens": "InputTokenCount", "output_tokens": "OutputTokenCount",
           "throttles": "InvocationThrottles", "client_errors": "InvocationClientErrors",
           "server_errors": "InvocationServerErrors"}
ERRORS = (cs.SweepError, KeyError, ValueError, TypeError)


def _error(exc: Exception) -> str:
    """What a committed record may say about a failed read: the exception type and the AWS error code. The full
    text names the caller (an ARN with a user, role or session name), so it goes to the terminal only."""
    print(f"loop_readers: {cs.scrub(str(exc))}", file=sys.stderr)
    code = re.search(r"An error occurred \(([A-Za-z]{1,60})\)|\b(AccessDenied(?:Exception)?)\b", str(exc))
    return type(exc).__name__ + (f": {code.group(1) or code.group(2)}" if code else "")


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _time(value) -> datetime:
    """A timestamp of the AWS CLI: ISO 8601, or seconds with cli_timestamp_format = wire."""
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc)
    return datetime.fromisoformat(value)


def _minute(t: datetime, up: bool = False) -> datetime:
    seconds = t.timestamp() / 60
    return datetime.fromtimestamp(60 * (math.ceil(seconds) if up else math.floor(seconds)), timezone.utc)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _points(aws: cs.Aws, namespace: str, names: dict[str, str], dimensions: list, start: datetime,
            end: datetime) -> dict[str, list[tuple[datetime, float]]]:
    """Sum per minute of each metric, as {key: [(time, value)]}. One get-metric-data call."""
    queries = [{"Id": key, "ReturnData": True,
                "MetricStat": {"Metric": {"Namespace": namespace, "MetricName": name, "Dimensions": dimensions},
                               "Period": 60, "Stat": "Sum"}} for key, name in names.items()]
    data = aws.call("cloudwatch", "get-metric-data", "--metric-data-queries", json.dumps(queries),
                    "--start-time", _iso(start), "--end-time", _iso(end))
    out: dict[str, list[tuple[datetime, float]]] = {key: [] for key in names}
    for result in data["MetricDataResults"]:
        if result.get("StatusCode") not in ("Complete", "PartialData"):
            raise cs.SweepError(f"get-metric-data: {result.get('StatusCode')} for {result['Id']}")
        out[result["Id"]] += [(_time(t), v) for t, v in zip(result["Timestamps"], result["Values"])]
    return out


class TokenRateAlarm:
    def __init__(self, aws: cs.Aws, name: str = ALARM_NAME, now: Callable[[], datetime] = _utcnow):
        self.aws, self.name, self.now = aws, name, now

    def __call__(self, start: datetime, stop: datetime) -> dict:
        reading = {"status": "unreadable", "fired_at": None, "threshold": None, "run_tokens": None,
                   "max_5m_tokens": None, "read_at": _iso(self.now())}
        try:
            self._read(start, stop, reading)
        except ERRORS as exc:
            reading["error"] = _error(exc)
        return reading

    def _read(self, start: datetime, stop: datetime, reading: dict) -> None:
        deadline = stop + timedelta(seconds=SETTLE_S)
        early = self.now() < deadline
        alarms = self.aws.call("cloudwatch", "describe-alarms", "--alarm-names", self.name).get("MetricAlarms", [])
        if len(alarms) != 1:
            reading["status"] = "unknown"
            return
        alarm = alarms[0]
        reading["threshold"] = alarm["Threshold"]
        items = self.aws.call("cloudwatch", "describe-alarm-history", "--alarm-name", self.name,
                              "--history-item-type", "StateUpdate", "--start-date", _iso(start),
                              "--scan-by", "TimestampAscending")["AlarmHistoryItems"]
        changes = sorted(((_time(i["Timestamp"]), json.loads(i["HistoryData"])) for i in items), key=lambda c: c[0])
        fired = [t for t, d in changes if d["newState"]["stateValue"] == "ALARM" and start <= t <= deadline]
        if fired:
            reading["status"], reading["fired_at"] = "fired", _iso(fired[0])
            return
        if early:
            reading["status"] = "too_early"
            return
        if _time(alarm["AlarmConfigurationUpdatedTimestamp"]) >= start:
            reading["status"] = "unknown"  # another threshold or metric may have been in force
            return
        state_at_start = changes[0][1]["oldState"]["stateValue"] if changes else alarm["StateValue"]
        if state_at_start == "ALARM":
            reading["status"] = "already_in_alarm"
            return
        first, last = _minute(start), _minute(stop, up=True) + timedelta(minutes=1)
        points = _points(self.aws, NAMESPACE, {"tokens": METRIC}, [], first - timedelta(seconds=PERIOD_S),
                         _minute(deadline, up=True))["tokens"]
        reading["run_tokens"] = sum(v for t, v in points if first <= t < last)
        # Every 5-minute window that holds a minute of this run. Rolling, so never below what the alarm summed.
        width = timedelta(seconds=PERIOD_S)
        reading["max_5m_tokens"] = max(
            (sum(v for t, v in points if begin <= t < begin + width)
             for begin in (first - width + timedelta(minutes=i)
                           for i in range(1, int((last - first + width).total_seconds() // 60)))), default=0)
        if not reading["run_tokens"]:
            reading["status"] = "no_datapoint"
        elif reading["max_5m_tokens"] > reading["threshold"]:
            reading["status"] = "not_fired"
        else:
            reading["status"] = "below_threshold"


class BedrockMetrics:
    """AWS/Bedrock of one model in the minutes of a run. Account-wide: it holds every caller of the model."""

    def __init__(self, aws: cs.Aws, model_id: str, now: Callable[[], datetime] = _utcnow):
        self.aws, self.model_id, self.now = aws, model_id, now

    def __call__(self, start: datetime, stop: datetime) -> dict:
        first, last = _minute(start), _minute(stop, up=True) + timedelta(minutes=1)
        reading = {"status": "unreadable", "model_id": self.model_id, "window_start": _iso(first),
                   "window_end": _iso(last), "read_at": _iso(self.now()), **dict.fromkeys(BEDROCK)}
        if self.now() < stop + timedelta(seconds=LAG_S):
            reading["status"] = "too_early"
            return reading
        try:
            points = _points(self.aws, "AWS/Bedrock", BEDROCK, [{"Name": "ModelId", "Value": self.model_id}],
                             first, last)
        except ERRORS as exc:
            reading["error"] = _error(exc)
            return reading
        if not points["invocations"]:
            reading["status"] = "no_data"  # nothing published: not the same as zero calls
            return reading
        reading["status"] = "read"
        # Bedrock publishes an error or throttle metric only when one happens.
        reading.update({key: int(sum(v for _, v in values)) for key, values in points.items()})
        return reading
