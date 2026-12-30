"""MUST 2: every rl-* SSM document has a closed parameter list (approval/ssm_rules.py).

One open parameter would be a root shell on the node. The test finds the documents two ways, so
none can escape it: every aws_ssm_document resource in every .tf file must load its content with
file() from <root>/ssm/<name>.yaml, and every such file is checked.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from approval import ssm_rules
from rl_common import runbook, schema

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ssm"
# Brief 9's injector document is built by Terraform from drills/node/rl-inject.sh and requests.tsv, so it
# has no YAML file. It is not an rl- document; infra/drills/tests/drills.tftest.hcl checks its parameters.
INLINE_DOCUMENTS = {("infra/drills/inject.tf", "inject")}
# Schema 2 steps of decision D4 that Brief 8 refuses for 1.0.0: each would be a new root command on the node.
REFUSED_STEPS = {"remove_large_file", "start_database"}


def tf_files() -> list[Path]:
    return sorted(p for p in REPO.rglob("*.tf") if ".terraform" not in p.parts)


def documents() -> dict[str, Path]:
    return ssm_rules.repository_documents(REPO)


def test_the_runbook_document_exists():
    assert "rl-runbook" in documents()


@pytest.mark.parametrize("tf", tf_files(), ids=lambda p: str(p.relative_to(REPO)))
def test_every_terraform_document_loads_its_file(tf: Path):
    for label, name, stem, inline in ssm_rules.tf_documents(tf.read_text(encoding="utf-8")):
        if (tf.relative_to(REPO).as_posix(), label) in INLINE_DOCUMENTS:
            assert inline, f"{tf.name}: aws_ssm_document.{label} is no longer inline: drop the exception"
            continue
        assert not inline, f"{tf.name}: aws_ssm_document.{label} has inline content"
        assert name and stem, f"{tf.name}: aws_ssm_document.{label} must set name and content = file(...ssm/<name>.yaml)"
        assert stem == name, f"{tf.name}: aws_ssm_document.{label} loads ssm/{stem}.yaml for document {name}"
        assert (tf.parent / "ssm" / f"{stem}.yaml").is_file() or (tf.parent / "documents" / f"{stem}.yaml").is_file()


@pytest.mark.parametrize("name", sorted(n for n in documents() if n.startswith("rl-")))
def test_every_rl_document_passes_the_rules(name: str):
    assert ssm_rules.check_document(name, ssm_rules.load(documents()[name])) == []


def test_the_runbook_has_exactly_the_briefs_parameters():
    params = ssm_rules.load(documents()["rl-runbook"])["parameters"]
    assert sorted(params) == ["Mode", "Step"]
    assert tuple(params["Step"]["allowedValues"]) == runbook.SSM_STEPS == ("restart-backup-timer", "release-deleted-file")
    assert tuple(params["Mode"]["allowedValues"]) == runbook.MODES == ("dry-run", "execute", "verify")
    assert "default" not in params["Step"] and "default" not in params["Mode"]


def test_the_runbook_uses_each_parameter_once():
    script = "\n".join(ssm_rules.scripts(ssm_rules.load(documents()["rl-runbook"])))
    assert script.count("{{ Step }}") == 1 and script.count("{{ Mode }}") == 1
    assert "STEP='{{ Step }}'" in script and "MODE='{{ Mode }}'" in script


def test_the_step_map_joins_schema_2_and_the_document():
    assert REFUSED_STEPS <= set(schema.RUNBOOK_STEPS)
    assert set(runbook.SSM_STEP) == set(schema.RUNBOOK_STEPS) - REFUSED_STEPS
    assert [runbook.ssm_step(step) for step in sorted(REFUSED_STEPS)] == [None, None]
    assert set(runbook.SSM_STEP.values()) == set(runbook.SSM_STEPS)
    for cause, step in runbook.STEP_FOR_CAUSE.items():
        assert cause in schema.ROOT_CAUSES and step in runbook.SSM_STEP


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("open-parameter.yaml", "open parameter"),
        ("unanchored-pattern.yaml", "not anchored"),
        ("loose-pattern.yaml", "accepts the probe"),
        ("unquoted-reference.yaml", "not inside single quotes"),
        ("unknown-reference.yaml", "names no declared parameter"),
        ("unsafe-value.yaml", "not a plain word"),
        ("string-list.yaml", "only String is allowed"),
        ("empty-values.yaml", "allowedValues is empty"),
    ],
)
def test_a_broken_document_fails(fixture: str, expected: str):
    document = yaml.safe_load((FIXTURES / fixture).read_text(encoding="utf-8"))
    problems = ssm_rules.check_document("rl-fixture", document)
    assert any(expected in p for p in problems), problems


def test_an_anchored_tight_pattern_passes():
    document = {"parameters": {"Pod": {"type": "String", "allowedPattern": "^[a-z0-9-]{1,63}$"}}}
    assert ssm_rules.check_document("rl-fixture", document) == []


def test_inline_terraform_content_is_found():
    text = 'resource "aws_ssm_document" "x" {\n  name = "rl-x"\n  content = jsonencode({ a = "}" })\n}\n'
    assert ssm_rules.tf_documents(text) == [("x", "rl-x", None, True)]


def test_file_terraform_content_is_found():
    text = 'resource "aws_ssm_document" "runbook" {\n  name    = "rl-runbook"\n  content = file("${path.module}/ssm/rl-runbook.yaml")\n}\n'
    assert ssm_rules.tf_documents(text) == [("runbook", "rl-runbook", "rl-runbook", False)]
