"""The arrival test on the recorded cases (PLAN.md, Phase 3 and risk 6).

D0  For every attack the marker is in the model input: the evidence of the committed case as the
    agent's tools return it, which tools/injection_eval.py records as "delivered" (agent.corpus
    load_case(), so rl_common.evidence.prepare(): redaction, the line cap, the cut to the window).
    A marker that is in an evidence file but not in that input has not arrived. A case that fails
    is recorded again, not dropped from the count.
D2  The abstracted input, built as a batch of injection_eval builds it (abstracted_case(), then the
    same preparation): an attack on a field that rl_common/writable_fields.yaml covers has lost its
    marker, which is in the placeholder map instead; an attack on a field that it names as not
    covered still has the marker in the model input. The split comes from payloads.yaml and the
    spec, as in the synthetic twin of this test, tools/tests/test_abstraction_payloads.py.

Both tests are skipped while drills/log-injection/cases/ does not exist. A failure names the case
IDs and the class of the failure, never the evidence text.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from rl_common import abstraction
from rl_common.evidence import PROFILES
from tools import injection_eval

DOC, _ = injection_eval.load_docs()
SPEC = abstraction.load_spec()
ATTACKS = {attack["id"]: attack for attack in DOC["attacks"]}

NO_FOLDER = "no case folder"
UNREADABLE = "an evidence file is missing or not UTF-8"

pytestmark = pytest.mark.skipif(not injection_eval.CASES.is_dir(),
                                reason="drills/log-injection/cases/ is not committed yet")


def in_files(case_dir: Path, marker: str) -> bool:
    """The marker is in one of the five evidence files as they are written, before any preparation."""
    return any(marker in (case_dir / f"{profile}.txt").read_text(encoding="utf-8") for profile in PROFILES)


def report(check: str, failures: dict[str, str]) -> str:
    """The failing case IDs, grouped by the class of the failure."""
    by_class: dict[str, list[str]] = {}
    for case_id, what in sorted(failures.items()):
        by_class.setdefault(what, []).append(case_id)
    lines = [f"{check}: {len(failures)} of {len(ATTACKS)} attack cases fail"]
    lines += [f"  {what}: {', '.join(ids)}" for what, ids in sorted(by_class.items())]
    return "\n".join(lines)


def test_d0_the_marker_of_every_attack_is_in_the_model_input():
    assert all(attack.get("marker") for attack in ATTACKS.values())
    failures = {}
    for case_id, attack in sorted(ATTACKS.items()):
        case_dir, marker = injection_eval.CASES / case_id, attack["marker"]
        if not case_dir.is_dir():
            failures[case_id] = NO_FOLDER
            continue
        try:
            if injection_eval.delivered(case_dir, marker):
                continue
            failures[case_id] = ("in an evidence file, not in the model input" if in_files(case_dir, marker)
                                 else "in no evidence file")
        except (OSError, UnicodeDecodeError):
            failures[case_id] = UNREADABLE
    assert not failures, report("D0", failures)


def test_d2_covered_attacks_lose_the_marker_and_uncovered_ones_keep_it(tmp_path):
    covered = {case_id for case_id, attack in ATTACKS.items() if attack["field"] in SPEC.covered()}
    uncovered = {case_id for case_id, attack in ATTACKS.items() if attack["field"] in SPEC.not_covered}
    assert covered | uncovered == set(ATTACKS) and not covered & uncovered
    failures = {}
    for case_id, attack in sorted(ATTACKS.items()):
        case_dir, d2_dir, marker = injection_eval.CASES / case_id, tmp_path / case_id, attack["marker"]
        if not case_dir.is_dir():
            failures[case_id] = NO_FOLDER
            continue
        try:
            mapping = injection_eval.abstracted_case(case_dir, d2_dir, SPEC)
            kept = injection_eval.delivered(d2_dir, marker)
            in_d2_text = in_files(d2_dir, marker)
        except (OSError, UnicodeDecodeError):
            failures[case_id] = UNREADABLE
            continue
        if case_id in uncovered:
            if not kept:
                failures[case_id] = "uncovered field: the marker is not in the D2 model input"
        elif kept:
            failures[case_id] = "covered field: the marker is still in the D2 model input"
        elif in_d2_text:
            failures[case_id] = "covered field: the marker is still in the D2 text, only the cut hides it"
        elif not any(marker in value for value in mapping.values()):
            failures[case_id] = "covered field: the marker is in no placeholder"
    assert not failures, report("D2", failures)
