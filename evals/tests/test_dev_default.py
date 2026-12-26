"""The tools that print results by case look at the dev cases unless a flag asks for the rest (CLAUDE.md)."""

from __future__ import annotations

import json

import pytest

from agent import corpus
from evals import baseline_rules, run
from rl_common.evidence import PROFILES

HELD = "lab-oom-01"


def cases_dir(root):
    """One dev case and one held-out recording, with invented evidence."""
    for name, meta in (("dev-01", {"synthetic": True}), ("held-01", {"recording": "r", "split": "held-out"})):
        (root / name).mkdir(parents=True)
        for profile in PROFILES:
            (root / name / f"{profile}.txt").write_text(f"{profile} evidence\n", encoding="utf-8")
        (root / name / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return root


def test_the_rules_print_dev_cases_only(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(baseline_rules, "CASES_DIR", cases_dir(tmp_path))
    assert baseline_rules.main([]) == 0
    assert list(json.loads(capsys.readouterr().out)) == ["dev-01"]
    assert baseline_rules.main(["--held-out"]) == 0
    assert list(json.loads(capsys.readouterr().out)) == ["dev-01", "held-01"]
    with pytest.raises(SystemExit):
        baseline_rules.main(["--case", "held-01"])


def test_the_dump_writes_dev_cases_only(tmp_path):
    cases = cases_dir(tmp_path / "cases")
    assert corpus.main(["--dump", str(tmp_path / "a"), "--cases", str(cases)]) == 0
    assert [p.name for p in (tmp_path / "a").iterdir()] == ["dev-01"]
    assert corpus.main(["--dump", str(tmp_path / "b"), "--cases", str(cases), "--held-out"]) == 0
    assert sorted(p.name for p in (tmp_path / "b").iterdir()) == ["dev-01", "held-01"]


def test_a_live_run_takes_dev_cases_by_default(tmp_path, monkeypatch):
    class Stop(Exception):
        pass

    def plan(cases, *args):
        raise Stop(cases)

    monkeypatch.setattr(run, "plan", plan)
    with pytest.raises(Stop) as caught:
        run.live("2026-12-20", client_for=lambda *a: None, recordings=tmp_path / "rec", results=tmp_path / "res")
    chosen = caught.value.args[0]
    assert "disk-01" in chosen and HELD not in chosen


def test_naming_a_held_out_case_needs_the_flag(monkeypatch):
    seen = []
    monkeypatch.setattr(run, "live", lambda *a, **k: seen.append((a, k)) or "x")
    with pytest.raises(SystemExit):
        run.main(["--live", "--cases", HELD])
    assert not seen
    assert run.main(["--live", "--cases", HELD, "--held-out"]) == 0 and seen
