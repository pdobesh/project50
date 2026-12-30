"""The local stand-in for the test hook /rl/drill/tool-fault (decision L1)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from agent import fault_hook as fh
from rl_common.errors import RETRYABLE, ToolError
from tools import loop_drill as ld

T0 = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)
NOW = int(T0.timestamp())


def test_parse_valid():
    assert fh.parse("retryable-until:1797501600") == 1797501600
    assert fh.parse("retryable-until:0000000001") == 1


@pytest.mark.parametrize("value", [
    "off", "", "OFF", "on", "retryable-until:", "retryable-until:abc", "retryable-until:123456789",
    "retryable-until:12345678901", "retryable-until:" + "9" * 30, "retryable-until:-123456789",
    "retryable-until:-1797501600", "retryable-until:+797501600", "retryable-until:1797501600.5",
    "retryable-until:1.797e9", "retryable-until:١٧٩٧٥٠١٦٠٠",
    " retryable-until:1797501600", "retryable-until:1797501600 ", "retryable-until:1797501600\n",
    "\tretryable-until:1797501600", "retryable-until: 1797501600", "Retryable-Until:1797501600",
    "retryable-until:1797501600;off", "retryable-until:1797501600:1", "retryable-until=1797501600",
    "retryable:1797501600", "1797501600", None, 1797501600, b"retryable-until:1797501600", ["off"],
])
def test_parse_anything_else_is_off(value):
    assert fh.parse(value) is None
    assert fh.fault_active(value, 0) is False


def test_active_until_the_expiry_second():
    value = f"retryable-until:{NOW + 900}"
    assert fh.fault_active(value, NOW) is True
    assert fh.fault_active(value, NOW + 899) is True
    assert fh.fault_active(value, NOW + 899.5) is True
    assert fh.fault_active(value, NOW + 900) is False  # the time has passed
    assert fh.fault_active(value, NOW + 10_000) is False


def test_expired_and_off():
    assert fh.fault_active(f"retryable-until:{NOW - 1}", NOW) is False
    assert fh.fault_active("off", NOW) is False


def test_the_code_is_a_retryable_one():
    assert fh.CODE in RETRYABLE and RETRYABLE[fh.CODE] is True
    assert fh.HOOK == ld.HOOK


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def make(value):
    box = {"value": value, "reads": 0, "calls": 0}

    def read():
        box["reads"] += 1
        if isinstance(box["value"], Exception):
            raise box["value"]
        return box["value"]

    def tool(profile="node_disk"):
        box["calls"] += 1
        return f"ok:{profile}"

    return box, read, tool


def test_wrapper_raises_the_retryable_error_while_active_and_skips_the_tool():
    box, read, tool = make(f"retryable-until:{NOW + 900}")
    clock = Clock(NOW)
    guarded = fh.with_fault_hook(tool, read, clock)
    for _ in range(3):
        with pytest.raises(ToolError) as caught:
            guarded("node_disk")
        assert caught.value.code == "unavailable"
        assert caught.value.body() == {"error": "unavailable", "retryable": True}
    assert box["calls"] == 0 and box["reads"] == 3  # read on every call


def test_wrapper_switches_itself_off_at_expiry_and_follows_the_value():
    box, read, tool = make(f"retryable-until:{NOW + 900}")
    clock = Clock(NOW + 899)
    guarded = fh.with_fault_hook(tool, read, clock)
    with pytest.raises(ToolError):
        guarded()
    clock.t = NOW + 900
    assert guarded("k8s_workload") == "ok:k8s_workload"
    box["value"] = f"retryable-until:{NOW + 5000}"  # the owner sets it again
    with pytest.raises(ToolError):
        guarded()
    box["value"] = "off"
    assert guarded() == "ok:node_disk"


@pytest.mark.parametrize("value", ["off", "garbage", "retryable-until:-5", "retryable-until:" + "9" * 14, None,
                                   RuntimeError("parameter store down"), OSError("timeout")])
def test_wrapper_fails_open(value):
    box, read, tool = make(value)
    guarded = fh.with_fault_hook(tool, read, Clock(NOW))
    assert guarded(profile="node_kernel") == "ok:node_kernel"
    assert box["calls"] == 1


def test_wrapper_keeps_the_name_and_passes_errors_of_the_tool():
    box, read, tool = make("off")

    def failing():
        raise ToolError("not_found")

    guarded = fh.with_fault_hook(failing, read, Clock(NOW))
    assert guarded.__name__ == "failing"
    with pytest.raises(ToolError) as caught:
        guarded()
    assert caught.value.code == "not_found"


def test_wrapper_uses_the_real_clock_by_default():
    box, read, tool = make("retryable-until:9999999999")  # year 2286
    with pytest.raises(ToolError):
        fh.with_fault_hook(tool, read)()
    box["value"] = "retryable-until:0000000001"
    assert fh.with_fault_hook(tool, read)() == "ok:node_disk"


class Params(ld.Parameters):
    def __init__(self):
        self.values = {}

    def put(self, name, value):
        self.values[name] = value

    def get(self, name):
        return self.values[name]


def test_the_value_the_drill_writes_is_what_the_hook_reads():
    params = Params()
    drill = ld.Drill(runner=None, params=params, prices={}, now=lambda: T0)
    drill.hook_on()
    value = params.values[ld.HOOK]
    assert value == f"retryable-until:{NOW + 15 * 60}"
    assert fh.parse(value) == NOW + 15 * 60
    assert fh.fault_active(value, NOW) is True
    assert fh.fault_active(value, NOW + 15 * 60 - 1) is True
    assert fh.fault_active(value, NOW + 15 * 60) is False
    params.put(ld.HOOK, "off")  # the drill's own off is the hook's off
    assert fh.fault_active(params.get(ld.HOOK), NOW) is False


def test_the_wrapper_reads_the_drills_parameter():
    params = Params()
    drill = ld.Drill(runner=None, params=params, prices={}, now=lambda: T0)
    drill.hook_on()
    guarded = fh.with_fault_hook(lambda: "ok", lambda: params.get(ld.HOOK), Clock(NOW + 60))
    with pytest.raises(ToolError):
        guarded()
    params.put(ld.HOOK, "off")
    assert guarded() == "ok"
