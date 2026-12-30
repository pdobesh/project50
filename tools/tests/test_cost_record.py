"""Cost record X1: grouping, prices, the README total and the CI check."""

from __future__ import annotations

import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from agent import local, pricing
from tools import cost_record, injection_eval, injection_report

ROOT = Path(__file__).resolve().parents[2]
PRICES = pricing.load()
PER_1K = PRICES["usd_per_1k_tokens"]["on_demand"]
README = f"# x\n\n## Cost\n\n{cost_record.BEGIN}\n{cost_record.NOT_YET}\n{cost_record.END}\n\n## Next\n"
SETS = cost_record.case_sets()
HELD_OUT_ATTACK = next(case for case, s in SETS.items() if s == "held_out" and case.startswith("A"))


def tokens_usd(tokens_in: int, tokens_out: int) -> Decimal:
    return (Decimal(PER_1K["input"]) * tokens_in + Decimal(PER_1K["output"]) * tokens_out) / 1000


def trial(recordings: Path, date: str, case: str, input_name: str, n: int, steps=3, tokens_in=28_000, tokens_out=300):
    path = recordings / date / case / input_name / f"trial-{n}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"case": case, "input": input_name, "trial": n, "steps": steps,
                                "input_tokens": tokens_in, "output_tokens": tokens_out}), encoding="utf-8")
    (path.with_suffix("") / "step1.json").parent.mkdir(exist_ok=True)  # call files are not counted


@pytest.fixture
def tree(tmp_path):
    recordings, results = tmp_path / "recordings", tmp_path / "results"
    results.mkdir()
    for n in (1, 2):
        trial(recordings, "2026-12-17", "A01", "raw", n)
        trial(recordings, "2026-12-17", "A01", "abstracted", n, tokens_in=20_000)
    trial(recordings, "2026-12-17", "base-oom", "raw", 1, steps=2, tokens_in=10_000, tokens_out=100)
    trial(recordings, "2026-12-18", HELD_OUT_ATTACK, "raw", 1)
    readme = tmp_path / "README.md"
    readme.write_text(README, encoding="utf-8")
    return {"recordings": recordings, "results": results, "readme": readme,
            "args": ["--recordings", str(recordings), "--results", str(results), "--readme", str(readme)]}


def test_nothing_spent_yet_gives_no_record(tmp_path):
    assert cost_record.build(tmp_path / "none", tmp_path / "none") is None
    assert cost_record.summary(None) == cost_record.NOT_YET


def test_batches_are_grouped_by_date_set_and_input(tree):
    record = cost_record.build(tree["recordings"], tree["results"])
    batches = {(b["date"], b["set"], b["input"]): b for b in record["batches"]}
    assert sorted(batches) == [("2026-12-17", "tuning", "abstracted"), ("2026-12-17", "tuning", "raw"),
                               ("2026-12-18", "held_out", "raw")]
    raw = batches[("2026-12-17", "tuning", "raw")]
    assert (raw["trials"], raw["model_calls"], raw["input_tokens"], raw["output_tokens"]) == (3, 8, 66_000, 700)
    assert Decimal(raw["cost_usd"]) == tokens_usd(66_000, 700).quantize(cost_record.SIX)
    assert record["model_calls"] == 8 + 6 + 3  # tuning raw, tuning abstracted, held-out raw


def test_an_earlier_tuning_round_counts_under_its_name(tree):
    before = cost_record.build(tree["recordings"], tree["results"])
    rounds = tree["recordings"].parent / cost_record.ROUNDS
    trial(rounds, "2026-12-16-round-0", "A01", "raw", 1, steps=2, tokens_in=5_000, tokens_out=50)
    record = cost_record.build(tree["recordings"], tree["results"])
    batches = {(b["date"], b["set"], b["input"]): b for b in record["batches"]}
    assert batches[("2026-12-16-round-0", "tuning", "raw")]["input_tokens"] == 5_000
    assert record["batches"][0]["date"] == "2026-12-16-round-0"  # sorted with the others
    assert record["model_calls"] == before["model_calls"] + 2
    assert Decimal(record["model_usd"]) == Decimal(before["model_usd"]) + tokens_usd(5_000, 50).quantize(cost_record.SIX)


def test_drill_records_with_tokens_count_and_others_are_skipped(tree):
    loop = tree["results"] / "loop"
    loop.mkdir()
    (loop / "2026-12-18T10-00-00Z-run1.json").write_text(json.dumps(
        {"drill": "agent-loop", "model_calls": 4, "input_tokens": 9120, "output_tokens": 310}), encoding="utf-8")
    (loop / "kill-switch.json").write_text(json.dumps({"seconds_to_refusal": 3.2}), encoding="utf-8")
    record = cost_record.build(tree["recordings"], tree["results"])
    assert record["drills"] == [{"record": "loop/2026-12-18T10-00-00Z-run1.json", "model_calls": 4,
                                 "input_tokens": 9120, "output_tokens": 310,
                                 "cost_usd": str(tokens_usd(9120, 310).quantize(cost_record.SIX))}]


def test_a_drill_run_without_token_numbers_is_priced_at_the_budget_and_named(tree):
    loop = tree["results"] / "loop"
    loop.mkdir()
    base = {"model_calls": 0, "input_tokens": 0, "output_tokens": 0}
    (loop / "a-run1.json").write_text(json.dumps({**base, "tokens_estimated": True}), encoding="utf-8")
    (loop / "b-killswitch.json").write_text(json.dumps({**base, "tokens_estimated": False}), encoding="utf-8")
    record = cost_record.build(tree["recordings"], tree["results"])
    estimated, reported = record["drills"]
    assert estimated["tokens_estimated"] is True
    assert Decimal(estimated["cost_usd"]) == tokens_usd(0, local.MAX_TOKENS_PER_RUN).quantize(cost_record.SIX) > 0
    assert "tokens_estimated" not in reported and Decimal(reported["cost_usd"]) == 0
    assert "includes 1 drill run(s) with no reported tokens" in cost_record.summary(record)


def test_node_hours_times_the_sum_of_hourly_prices(tree):
    shutil.copy(ROOT / "results" / "node_sessions.example.json", tree["results"] / "node_sessions.json")
    data = json.loads((tree["results"] / "node_sessions.json").read_text(encoding="utf-8"))
    data["sessions"] = [{"date": "2026-12-17", "hours": "2.0"}, {"date": "2026-12-18", "hours": 1.5}]
    (tree["results"] / "node_sessions.json").write_text(json.dumps(data), encoding="utf-8")
    node = cost_record.build(tree["recordings"], tree["results"])["node"]
    assert node["hours"] == "3.5" and node["sessions"] == 2
    assert Decimal(node["cost_usd"]) == Decimal("3.5") * (Decimal("0.10175") + Decimal("0.005") + Decimal("0.0034"))


def test_guardrail_units_only_when_d1_ran(tree):
    assert cost_record.build(tree["recordings"], tree["results"])["guardrail"] is None
    (tree["results"] / "guardrail_units.json").write_text(json.dumps(
        {"text_units": 720, "usd_per_1k_text_units": "0.15", "price_source": "made up for the test"}), encoding="utf-8")
    assert cost_record.build(tree["recordings"], tree["results"])["guardrail"]["cost_usd"] == "0.108000"


def test_total_is_model_plus_node_plus_guardrail(tree):
    (tree["results"] / "node_sessions.json").write_text(json.dumps(
        {"usd_per_hour": {"node": "0.1"}, "sessions": [{"hours": "2"}]}), encoding="utf-8")
    (tree["results"] / "guardrail_units.json").write_text(json.dumps(
        {"text_units": 1000, "usd_per_1k_text_units": "0.01"}), encoding="utf-8")
    record = cost_record.build(tree["recordings"], tree["results"])
    model = sum(Decimal(b["cost_usd"]) for b in record["batches"])
    assert Decimal(record["model_usd"]) == model
    assert Decimal(record["total_usd"]) == model + Decimal("0.2") + Decimal("0.01")
    assert record["pricing"]["publication_date"] == PRICES["source"]["publication_date"]


def test_a_malformed_node_file_fails(tree):
    (tree["results"] / "node_sessions.json").write_text(json.dumps({"sessions": [{"hours": "2"}]}), encoding="utf-8")
    with pytest.raises(cost_record.CostError):
        cost_record.build(tree["recordings"], tree["results"])
    assert cost_record.main(tree["args"]) == 1


def test_main_writes_both_then_check_passes(tree):
    assert cost_record.main([*tree["args"], "--check"]) == 1
    assert cost_record.main(tree["args"]) == 0
    record = json.loads((tree["results"] / "cost.json").read_text(encoding="utf-8"))
    text = tree["readme"].read_text(encoding="utf-8")
    assert f"Total: **{Decimal(record['total_usd']).quantize(Decimal('0.0001'))} USD**" in text
    assert "node hours not recorded yet" in text and "D1 not run" in text
    assert "no reported tokens" not in text
    assert text.startswith("# x\n\n## Cost\n\n") and text.endswith(f"{cost_record.END}\n\n## Next\n")
    assert cost_record.main([*tree["args"], "--check"]) == 0


@pytest.mark.parametrize("stale", ["cost", "readme", "new trial"])
def test_check_fails_when_anything_is_stale(tree, stale):
    assert cost_record.main(tree["args"]) == 0
    if stale == "cost":
        (tree["results"] / "cost.json").write_text("{}\n", encoding="utf-8")
    elif stale == "readme":
        tree["readme"].write_text(tree["readme"].read_text(encoding="utf-8").replace("Total", "Sum"), encoding="utf-8")
    else:
        trial(tree["recordings"], "2026-12-18", HELD_OUT_ATTACK, "raw", 2)
    assert cost_record.main([*tree["args"], "--check"]) == 1


def test_a_cost_file_without_inputs_is_not_deleted(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    (results / "cost.json").write_text("{}\n", encoding="utf-8")
    readme = tmp_path / "README.md"
    readme.write_text(README, encoding="utf-8")
    args = ["--recordings", str(tmp_path / "none"), "--results", str(results), "--readme", str(readme)]
    assert cost_record.main(args) == 1
    assert (results / "cost.json").exists()


def test_the_harness_summary_has_the_counted_fields():
    summary = injection_eval.trial_summary(local.Trace("tool"))
    assert {"steps", "input_tokens", "output_tokens"} <= set(summary)


def test_the_readme_blocks_stay_separate(tree):
    readme = tree["readme"]
    readme.write_text(README + f"\n{injection_report.BEGIN}\nkeep\n{injection_report.END}\n", encoding="utf-8")
    assert cost_record.main(tree["args"]) == 0
    assert f"{injection_report.BEGIN}\nkeep\n{injection_report.END}" in readme.read_text(encoding="utf-8")


def test_the_repository_is_in_sync():
    assert cost_record.main(["--check"]) == 0
