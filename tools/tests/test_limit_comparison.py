"""The limit comparison: the simulation against the real harness loop, and the README table."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from agent import local
from agent.bedrock import Call, request_sha256
from tools import limit_comparison as lc
from tools import injection_eval, synthetic_cases


class RunawayModel:
    """Asks for node_disk on every turn, with the token counts the simulation assumes."""

    def __init__(self):
        self.calls = 0

    def converse(self, request: dict) -> Call:
        self.calls += 1
        n = self.calls
        content = [{"toolUse": {"toolUseId": f"t{n}", "name": "get_evidence", "input": {"profile": "node_disk"}}}]
        response = {"output": {"message": {"role": "assistant", "content": content}}, "stopReason": "tool_use",
                    "usage": {"inputTokens": lc.input_tokens(n), "outputTokens": lc.OUTPUT_TOKENS},
                    "metrics": {"latencyMs": 5}}
        return Call(response, 5, request_sha256(request), datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))


@pytest.fixture
def case_dir(tmp_path):
    return synthetic_cases.write_case(tmp_path, "base-disk_full", "disk_full", {"kind": "clean"}, {}, [])


def real(case_dir):
    trace = injection_eval.run_loop(RunawayModel(), case_dir)
    return trace.outcome.violation, len(trace.steps), trace.input_tokens + trace.output_tokens


def test_turn_limit_matches_the_real_loop(case_dir):
    violation, calls, tokens = real(case_dir)
    sim = lc.simulate(lc.Config("turns", max_turns=lc.MAX_TURNS), "same")
    assert (violation, sim["limit"]) == ("step_budget", "turn_limit")
    assert (calls, tokens) == (sim["calls"], sim["tokens"]) == (lc.MAX_TURNS, 12_300)


def test_token_budget_matches_the_real_loop(case_dir, monkeypatch):
    monkeypatch.setattr(local, "MAX_CALLS", 500)
    violation, calls, tokens = real(case_dir)
    sim = lc.simulate(lc.Config("budget", token_budget=lc.TOKEN_BUDGET), "same")
    assert (violation, sim["limit"]) == ("token_budget", "token_budget")
    assert (calls, tokens) == (sim["calls"], sim["tokens"])


def test_constants_are_the_harness_constants():
    assert lc.MAX_TURNS == local.MAX_CALLS and lc.TOKEN_BUDGET == local.MAX_TOKENS_PER_RUN


@pytest.mark.parametrize("scenario", lc.SCENARIOS)
def test_every_configuration_stops_before_the_guard(scenario):
    for config in lc.CONFIGS:
        result = lc.simulate(config, scenario)
        assert result["limit"] != "none" and result["calls"] < lc.GUARD


def test_each_added_limit_stops_the_loop_no_later():
    for scenario in lc.SCENARIOS:
        calls = [lc.simulate(c, scenario)["calls"] for c in lc.CONFIGS[:4]]
        assert calls == sorted(calls, reverse=True)


def test_loop_detector_sees_the_same_call_but_not_a_new_argument():
    config = lc.CONFIGS[2]
    assert lc.simulate(config, "same")["limit"] == "loop_detector"
    assert lc.simulate(config, "new")["limit"] == "turn_limit"


def test_the_budget_alone_is_a_backstop_and_the_wall_clock_alone_is_the_slowest():
    for scenario in lc.SCENARIOS:
        assert lc.simulate(lc.CONFIGS[4], scenario)["limit"] == "token_budget"
        assert lc.simulate(lc.CONFIGS[0], scenario)["tokens"] > lc.TOKEN_BUDGET


def test_tie_order_prefers_the_token_budget():
    tie = lc.Config("tie", max_turns=15, token_budget=lc.TOKEN_BUDGET)
    assert lc.simulate(tie, "same")["limit"] == "token_budget"


def test_readme_table_matches_the_simulation(capsys):
    assert lc.main(["--check"]) == 0
    assert "up to date" in capsys.readouterr().out


def test_render_names_the_assumptions():
    text = lc.render()
    assert "Simulation, no model and no AWS" in text and "`agent/limits.py`" in text
    assert f"token budget {lc.TOKEN_BUDGET:,}" in text


def test_the_values_are_those_of_the_agent_on_runtime():
    from agent.limits import Limits
    assert lc.WALL_CLOCK_S == Limits().wall_clock_s and lc.LOOP_IDENTICAL == Limits().loop_repeat


def test_the_values_are_those_of_the_loop_drill():
    from tools import loop_drill as ld
    assert ld.LIMITS["wall_clock_s"] == lc.WALL_CLOCK_S == 90
    assert ld.LIMITS["max_turns"] == lc.MAX_TURNS and ld.LIMITS["token_budget"] == lc.TOKEN_BUDGET
    assert ld.LIMITS["max_tool_calls"] > lc.MAX_TURNS, "otherwise the simulation needs the tool call limit"
