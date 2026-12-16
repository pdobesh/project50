"""evals.baseline_rules: reproduces expected.json on the corpus and cites the results its rules matched."""

import json
import shutil
from pathlib import Path

import pytest

from agent import answer
from agent.corpus import CASES_DIR, load_case
from evals import baseline_rules

CASE_IDS = sorted(p.name for p in CASES_DIR.iterdir() if p.is_dir())
# The T3 escalate cases: the rules answer each with a wrong cause instead of unknown (PLAN.md, C2's
# open work). strict, so a rule change that fixes one fails here until it leaves this list.
RULE_MISSES = {"backup-03", "cert-01", "disk-oom-01"}


@pytest.mark.parametrize("case", [
    pytest.param(c, marks=pytest.mark.xfail(strict=True, reason="rules give a wrong cause, not unknown (C2)"))
    if c in RULE_MISSES else c for c in CASE_IDS
])
def test_rules_reproduce_expected(case):
    got = baseline_rules.triage(CASES_DIR / case)
    expected = json.loads((CASES_DIR / case / "expected.json").read_text(encoding="utf-8"))
    assert (got["root_cause"], got["action_class"]) == (expected["root_cause"], expected["action_class"])


@pytest.mark.parametrize("case", CASE_IDS)
def test_rule_answers_pass_the_same_checks_as_the_model(case):
    returned = [ev.evidence_id for ev in load_case(CASES_DIR / case).values()]
    outcome = answer.finalize(baseline_rules.triage(CASES_DIR / case), returned)
    assert outcome.violation is None


def test_rules_cite_the_results_they_matched():
    ev = load_case(CASES_DIR / "disk-01")
    got = baseline_rules.triage(CASES_DIR / "disk-01")
    assert got["evidence_ids"] == [ev["node_disk"].evidence_id]
    assert got["runbook_step"] is None and got["revert_commit"] is None
    assert baseline_rules.triage(CASES_DIR / "healthy-01")["evidence_ids"] == []


def test_none_needs_every_probe_clean(tmp_path):
    case = tmp_path / "almost-healthy"
    shutil.copytree(CASES_DIR / "healthy-01", case)
    disk = case / "node_disk.txt"
    disk.write_text(disk.read_text(encoding="utf-8") + "/dev/nvme2n1     xfs        100G   92G    8G      92%    /data\n", encoding="utf-8")
    got = baseline_rules.triage(case)
    assert (got["root_cause"], got["action_class"]) == ("unknown", "escalate")


def test_rules_read_evidence_through_the_corpus_module_only():
    source = Path(baseline_rules.__file__).read_text(encoding="utf-8")
    for name in ("expected", "meta.json", "read_text", "open("):
        assert name not in source
