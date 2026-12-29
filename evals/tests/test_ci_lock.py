"""The evals job replays with the packages of the Runtime: the same versions in both lock files."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIN = re.compile(r"^([A-Za-z0-9_.-]+)==([^ ;\\]+)([^\\]*)", re.MULTILINE)


def pins(name: str) -> dict[str, str]:
    return {m[1].lower(): m[2] for m in PIN.finditer((ROOT / name).read_text(encoding="utf-8")) if "sys_platform" not in m[3]}


def test_the_evals_lock_holds_the_versions_of_the_runtime_lock():
    evals, runtime = pins("requirements-evals.txt"), pins("agent/requirements-runtime.lock")
    assert evals["strands-agents"] == runtime["strands-agents"]
    assert {name: version for name, version in evals.items() if runtime.get(name) != version} == {}
