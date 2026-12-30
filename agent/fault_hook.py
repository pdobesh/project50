"""Local stand-in for the test hook of the live tool (decision L1).

The owner sets the String parameter /rl/drill/tool-fault to `off` or to `retryable-until:<unix seconds>`
(tools/loop_drill.py writes it 15 minutes ahead). The live `get_evidence` reads it on every call and,
while the time has not passed, answers with a retryable error. This module does the same for a local
tool function, so the loop drill can be exercised offline.

Fail open, like the live tool: an expired, malformed, unreadable or missing value is `off`. Nothing
here raises for a bad value. The only exception it raises is the ToolError of an active hook.

    guarded = with_fault_hook(tool_function, read_value)   # read_value() returns the parameter text

Nothing in agent.local or rl_common calls this yet; wiring it in is a separate, explicit step.
"""

from __future__ import annotations

import re
import time
from functools import wraps
from typing import Callable

from rl_common.errors import RETRYABLE, ToolError

HOOK = "/rl/drill/tool-fault"
OFF = "off"
PREFIX = "retryable-until:"
CODE = "unavailable"  # a retryable code of rl_common.errors; the one the live tool gives for a failed dependency

_VALUE = re.compile(r"retryable-until:([0-9]{10})")  # fullmatch; ASCII digits only, exactly ten

assert RETRYABLE[CODE] is True


def parse(value: object) -> int | None:
    """The expiry in unix seconds of a `retryable-until:<10 digits>` value, otherwise None (= off)."""
    if not isinstance(value, str):
        return None
    match = _VALUE.fullmatch(value)
    return int(match.group(1)) if match else None


def fault_active(value: object, now: float) -> bool:
    """True while `now` (unix seconds) is before the expiry in `value`. Anything else is off."""
    until = parse(value)
    return until is not None and now < until


def with_fault_hook(fn: Callable, read_value: Callable[[], object], clock: Callable[[], float] = time.time) -> Callable:
    """Wrap a tool function: while the hook is active it raises ToolError('unavailable') and does not call `fn`.

    `read_value` is called on every call (the live tool does the same); if it raises, the hook is off.
    """

    @wraps(fn)
    def guarded(*args, **kwargs):
        try:
            value = read_value()
        except Exception:
            value = OFF
        if fault_active(value, clock()):
            raise ToolError(CODE)
        return fn(*args, **kwargs)

    return guarded
