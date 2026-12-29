"""The node tag of the write path is set twice (PLAN.md, open point 13): in bootstrap/ for the condition
of rl-approval-flow and in infra-approval/ for NODE_TAG of rl-approval-check. If the defaults drift, every
approved run ends with a denied dry run. This keeps both defaults and the golden condition equal."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def default_of(root: str) -> str:
    text = (ROOT / root / "variables.tf").read_text(encoding="utf-8")
    block = re.search(r'variable "node_tag" \{(.*?)\n\}', text, re.S)
    assert block, f"{root}/variables.tf has no variable node_tag"
    value = re.search(r'^\s*default\s*=\s*"([^"]*)"', block.group(1), re.M)
    assert value, f"node_tag in {root}/ has no string default"
    return value.group(1)


def golden_condition() -> list[str]:
    policy = json.loads((ROOT / "bootstrap/tests/golden/rl-approval-flow.json").read_text(encoding="utf-8"))
    statements = [s for p in policy["inline_policies"].values() for s in p["Statement"]]
    return [s["Condition"]["StringEquals"]["ssm:resourceTag/Project"] for s in statements if "Condition" in s and "ssm:resourceTag/Project" in s["Condition"].get("StringEquals", {})]


def test_both_roots_and_the_golden_file_name_the_same_node():
    assert default_of("bootstrap") == default_of("infra-approval") == "project44"
    assert golden_condition() == ["project44"]
