"""Config hash H1, rules hash H2 and the configurations A to D with the router of D (PLAN.md)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agent import local
from evals import config_hash as ch
from evals import configs


def _tree(tmp_path: Path, eol: str) -> Path:
    """A repository root with the file inputs, written with the given line ending."""
    root = tmp_path / eol.encode().hex()
    runbooks = sorted(p.relative_to(ch.ROOT).as_posix() for p in (ch.ROOT / "gateway" / "runbooks").glob("*.md"))
    for rel in ("gateway/tools.schema.json", "gateway/alert_rules.sample.yaml", *runbooks):
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        text = (ch.ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
        target.write_bytes(text.replace("\n", eol).encode("utf-8"))
    cedar = root / "policy" / "cedar" / "triage.cedar"
    cedar.parent.mkdir(parents=True)
    cedar.write_bytes("permit (principal, action, resource);\n// a comment\n".replace("\n", eol).encode("utf-8"))
    return root


def test_the_hash_is_the_same_for_crlf_and_lf_copies(tmp_path):
    lf, crlf = _tree(tmp_path, "\n"), _tree(tmp_path, "\r\n")
    assert ch.config_hash(root=lf) == ch.config_hash(root=crlf)
    bom = crlf / "policy" / "cedar" / "triage.cedar"
    bom.write_bytes(b"\xef\xbb\xbf" + bom.read_bytes())
    assert ch.config_hash(root=lf) == ch.config_hash(root=crlf)


def test_the_hash_of_the_repository_is_stable_and_well_formed():
    full = ch.config_hash()
    assert full == ch.config_hash() and len(full) == 64 and int(full, 16) >= 0
    assert ch.short(full).startswith("cfg-") and len(ch.short(full)) == 16


@pytest.mark.parametrize(
    "attribute, value, changed_input",
    [
        ("SYSTEM_PROMPT", local.SYSTEM_PROMPT + "\nBe brief.", "prompt"),
        ("INFERENCE", {**local.INFERENCE, "temperature": 0.2}, "model"),
        ("MAX_CALLS", local.MAX_CALLS + 1, "limits"),
    ],
)
def test_each_input_changes_the_hash_and_only_its_own_part(monkeypatch, attribute, value, changed_input):
    spec = ch.load_inputs()
    before = ch.input_hashes(ch.collect(spec))
    monkeypatch.setattr(local, attribute, value)
    after = ch.input_hashes(ch.collect(spec))
    assert [name for name in ch.INPUT_NAMES if before[name] != after[name]] == [changed_input]


def test_a_crlf_prompt_hashes_like_the_lf_prompt(monkeypatch):
    lf = ch.config_hash()
    monkeypatch.setattr(local, "SYSTEM_PROMPT", local.SYSTEM_PROMPT.replace("\n", "\r\n"))
    assert ch.config_hash() == lf


@pytest.mark.parametrize("rel", ["gateway/runbooks/kube-pod-oom-killed.md", "gateway/alert_rules.sample.yaml"])
def test_what_get_runbook_reads_is_part_of_the_hash(tmp_path, rel):
    root = _tree(tmp_path, "\n")
    before = ch.input_hashes(ch.collect(ch.load_inputs(), root))
    (root / rel).write_text((root / rel).read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    after = ch.input_hashes(ch.collect(ch.load_inputs(), root))
    assert [name for name in ch.INPUT_NAMES if before[name] != after[name]] == ["tool_manifest"]


def test_a_cedar_file_is_part_of_the_hash(tmp_path):
    root = _tree(tmp_path, "\n")
    before = ch.config_hash(root=root)
    (root / "policy" / "cedar" / "triage.cedar").write_text("forbid (principal, action, resource);\n", encoding="utf-8")
    assert ch.config_hash(root=root) != before


def test_a_cedar_template_is_part_of_the_hash(tmp_path):
    root = _tree(tmp_path, "\n")
    before = ch.config_hash(root=root)
    template = root / "gateway" / "policies" / "cases_get_evidence.cedar.tftpl"
    template.parent.mkdir(parents=True)
    template.write_text("permit (principal, action, resource == ${gateway_arn});\n", encoding="utf-8")
    assert ch.config_hash(root=root) != before


def test_files_outside_the_inputs_do_not_change_the_hash(tmp_path):
    root = _tree(tmp_path, "\n")
    before = ch.config_hash(root=root)
    (root / "README.md").write_text("anything\n", encoding="utf-8")
    (root / "policy" / "cedar" / "notes.txt").write_text("not a policy\n", encoding="utf-8")
    assert ch.config_hash(root=root) == before


def test_inputs_file_must_list_the_six_inputs(tmp_path):
    bad = tmp_path / "inputs.yaml"
    shutil.copy(ch.INPUTS_FILE, bad)
    bad.write_text(bad.read_text(encoding="utf-8").replace("limits:", "limitz:"), encoding="utf-8")
    with pytest.raises(ch.ConfigInputError):
        ch.load_inputs(bad)
    with pytest.raises(ch.ConfigInputError):
        ch.python_value("agent.local:NO_SUCH_NAME")


def test_rules_hash_follows_the_rules_file(tmp_path):
    copy = tmp_path / "baseline_rules.py"
    copy.write_bytes(ch.RULES_FILE.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert ch.rules_hash(copy) == ch.rules_hash()
    copy.write_text(copy.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    assert ch.rules_hash(copy) != ch.rules_hash()


def test_cli(capsys):
    assert ch.main(["--inputs"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("cfg-") and len(lines) == 1 + len(ch.INPUT_NAMES)
    assert ch.main(["--rules"]) == 0
    assert capsys.readouterr().out.startswith("rules-")


# --- configurations A to D -------------------------------------------------------------------------

def rec(case, mode, run, cause, action="escalate", tokens=0):
    return {"case": case, "mode": mode, "run": run, "final": {"root_cause": cause, "action_class": action},
            "violation": None, "raw_proposal": {"root_cause": cause, "action_class": action}, "unknown_tool_requested": [],
            "input_tokens": tokens, "output_tokens": 0}


RECORDS = [
    rec("disk-01", "baseline", 1, "disk_full_deleted_open", "runbook_step"),
    rec("oom-01", "baseline", 1, "unknown"),
    *[rec(case, "tool", n, "oom_kill", "propose_pr", tokens=100 * n) for case in ("disk-01", "oom-01") for n in (1, 2, 3)],
    *[rec(case, "single-shot", n, "oom_kill", "propose_pr", tokens=7) for case in ("disk-01", "oom-01") for n in (1, 2, 3)],
]
NUMBER = {"disk-01": "c011", "oom-01": "c009"}


def test_trials_per_configuration_by_task_id():
    out = configs.trials(RECORDS, NUMBER.get)
    assert set(out) == set(configs.CONFIGS)
    for config in configs.CONFIGS:
        assert sorted(out[config]) == ["c009", "c011"]
        for task, trials in out[config].items():
            assert [t["trial"] for t in trials] == [1, 2, 3]
            assert {(t["config"], t["task"]) for t in trials} == {(config, task)}
    assert {t["final"]["root_cause"] for t in out["A"]["c011"]} == {"disk_full_deleted_open"}


def test_d_takes_the_rules_where_they_answer_and_b_where_they_say_unknown():
    out = configs.trials(RECORDS, NUMBER.get)
    answered, routed = out["D"]["c011"], out["D"]["c009"]
    assert {t["routed"] for t in answered} == {"rules"} and {t["input_tokens"] for t in answered} == {0}
    assert {t["routed"] for t in routed} == {"agent"}
    # the same runs as B: D replays B's recordings and costs exactly their tokens (C3)
    strip = lambda t: {k: v for k, v in t.items() if k not in ("config", "routed")}  # noqa: E731
    assert [strip(t) for t in routed] == [strip(t) for t in out["B"]["c009"]]
    assert sum(t["input_tokens"] for t in routed) == 600


def test_a_missing_trial_stays_missing():
    out = configs.trials([r for r in RECORDS if not (r["mode"] == "tool" and r["case"] == "oom-01" and r["run"] == 3)], NUMBER.get)
    assert [t["trial"] for t in out["B"]["c009"]] == [1, 2]
    assert [t["trial"] for t in out["D"]["c009"]] == [1, 2]   # routed to the agent: also two
    assert len(out["D"]["c011"]) == 3                        # answered by the rules: three


def test_the_input_records_are_not_changed():
    before = [dict(r) for r in RECORDS]
    configs.trials(RECORDS, NUMBER.get)
    assert RECORDS == before
