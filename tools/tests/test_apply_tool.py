"""Tests of the plan summary and the destroy guard in tools/apply.py. No Terraform, no AWS."""

import importlib.util
import sys
from pathlib import Path

import pytest

# tools/ is not a package; load the script as a module (dataclasses need it in sys.modules).
SPEC = importlib.util.spec_from_file_location("apply_tool", Path(__file__).resolve().parent.parent / "apply.py")
apply_tool = importlib.util.module_from_spec(SPEC)
sys.modules["apply_tool"] = apply_tool
SPEC.loader.exec_module(apply_tool)


def change(address, *actions, mode="managed"):
    return {"address": address, "mode": mode, "change": {"actions": list(actions)}}


def test_sorts_changes_by_kind():
    plan = {"resource_changes": [
        change("aws_s3_bucket.evidence", "create"),
        change("aws_lambda_function.cases", "update"),
        change("aws_iam_role.this[\"rl-plan\"]", "no-op"),
        change("data.aws_caller_identity.current", "read", mode="data"),
        change("aws_bedrockagentcore_gateway.this", "delete", "create"),
        change("aws_bedrockagentcore_policy.cases", "create", "delete"),
        change("aws_ssm_parameter.kill_switch", "delete"),
    ]}
    summary = apply_tool.summarize(plan)
    assert summary.create == ["aws_s3_bucket.evidence"]
    assert summary.update == ["aws_lambda_function.cases"]
    assert summary.replace == ["aws_bedrockagentcore_gateway.this", "aws_bedrockagentcore_policy.cases"]
    assert summary.delete == ["aws_ssm_parameter.kill_switch"]
    assert summary.has_changes and summary.destroys_something


def test_unknown_action_list_counts_as_destructive():
    summary = apply_tool.summarize({"resource_changes": [change("x.y", "forget")]})
    assert summary.destroys_something


def test_create_and_update_need_no_override():
    summary = apply_tool.summarize({"resource_changes": [change("a.b", "create"), change("c.d", "update")]})
    assert apply_tool.refusal(summary, allow_destroy=False) is None


def test_destroy_is_refused_without_override():
    summary = apply_tool.summarize({"resource_changes": [change("a.b", "delete")]})
    assert apply_tool.refusal(summary, allow_destroy=False)
    assert apply_tool.refusal(summary, allow_destroy=True) is None


def test_replace_is_refused_without_override():
    summary = apply_tool.summarize({"resource_changes": [change("a.b", "delete", "create")]})
    assert apply_tool.refusal(summary, allow_destroy=False)


LOCK_AWS_ONLY = 'provider "registry.terraform.io/hashicorp/aws" {\n  version = "6.75.0"\n}\n'


def module(tmp_path, files):
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def test_clean_module_has_no_problems(tmp_path):
    m = module(tmp_path, {
        ".terraform.lock.hcl": LOCK_AWS_ONLY,
        "main.tf": 'module "cases" {\n  source = "./modules/tool-gateway"\n}\n'
                   'terraform {\n  required_providers {\n    aws = { source = "hashicorp/aws" }\n  }\n}\n',
    })
    assert apply_tool.module_problems(m) == []


def test_other_provider_in_lock_file_is_refused(tmp_path):
    m = module(tmp_path, {".terraform.lock.hcl": LOCK_AWS_ONLY + 'provider "registry.terraform.io/hashicorp/external" {\n}\n'})
    assert any("hashicorp/external" in p for p in apply_tool.module_problems(m))


def test_provisioner_is_refused(tmp_path):
    m = module(tmp_path, {
        ".terraform.lock.hcl": LOCK_AWS_ONLY,
        "x.tf": 'resource "terraform_data" "x" {\n  provisioner "local-exec" {\n    command = "calc"\n  }\n}\n',
    })
    assert any("provisioner" in p for p in apply_tool.module_problems(m))


def test_remote_module_source_is_refused(tmp_path):
    m = module(tmp_path, {
        ".terraform.lock.hcl": LOCK_AWS_ONLY,
        "x.tf": 'module "evil" {\n  source = "git::https://example.com/evil.git"\n}\n',
    })
    assert any("not a local path" in p for p in apply_tool.module_problems(m))


def test_missing_lock_file_is_refused(tmp_path):
    assert apply_tool.module_problems(module(tmp_path, {"main.tf": ""})) == [".terraform.lock.hcl is missing"]


def test_files_under_dot_terraform_are_ignored(tmp_path):
    m = module(tmp_path, {
        ".terraform.lock.hcl": LOCK_AWS_ONLY,
        ".terraform/modules/x/main.tf": 'resource "a" "b" {\n  provisioner "local-exec" {}\n}\n',
    })
    assert apply_tool.module_problems(m) == []


def test_bootstrap_of_this_repository_passes_the_guard():
    assert apply_tool.module_problems(apply_tool.ROOT / "bootstrap") == []


def test_infra_of_this_repository_passes_the_guard():
    """Includes modules/tool-gateway, a local module source."""
    assert apply_tool.module_problems(apply_tool.ROOT / "infra") == []


def must_not_run(*args, **kwargs):
    raise AssertionError("git or terraform ran for a module without its inputs")


@pytest.mark.parametrize("present", [[], ["agent/release.json"], ["infra-agent/agent.auto.tfvars"]])
def test_infra_agent_without_a_release_is_refused_before_git_or_terraform_runs(present, tmp_path, monkeypatch, capsys):
    """The Runtime is applied from a release through the gate, never from what a checkout happens to lack."""
    module(tmp_path, {name: "" for name in present})
    monkeypatch.setattr(apply_tool, "ROOT", tmp_path)
    monkeypatch.setattr(apply_tool, "find_tool", must_not_run)
    monkeypatch.setattr(apply_tool.subprocess, "run", must_not_run)
    assert apply_tool.main(["infra-agent"]) == 2
    err = capsys.readouterr().err
    assert "Refusing: infra-agent/ needs" in err
    for name in apply_tool.MODULES["infra-agent"]["requires"]:
        assert (name in err) is (name not in present)


def test_infra_agent_with_both_files_goes_on_to_the_tools(tmp_path, monkeypatch, capsys):
    module(tmp_path, {name: "" for name in apply_tool.MODULES["infra-agent"]["requires"]})
    monkeypatch.setattr(apply_tool, "ROOT", tmp_path)

    def no_tool(name):
        raise FileNotFoundError(f"{name} is not on PATH")

    monkeypatch.setattr(apply_tool, "find_tool", no_tool)
    assert apply_tool.main(["infra-agent"]) == 2
    assert "not on PATH" in capsys.readouterr().err


def test_infra_and_infra_agent_are_applied_from_here_with_the_apply_role():
    script = str(apply_tool.ROOT / "tools" / "package_lambda.py")
    assert apply_tool.package_commands("infra") == [[sys.executable, script, "cases"], [sys.executable, script, "live"]]
    assert apply_tool.package_commands("infra-agent") == []
    assert apply_tool.MODULES["infra"]["profile"] == apply_tool.MODULES["infra-agent"]["profile"] == "rl-apply"
    assert apply_tool.module_problems(apply_tool.ROOT / "infra-agent") == []
    outputs = (apply_tool.ROOT / "infra-agent" / "outputs.tf").read_text(encoding="utf-8")
    assert all(f'output "{name}"' in outputs for name in apply_tool.MODULES["infra-agent"]["outputs_after_apply"])


def test_a_local_module_outside_the_root_folder_is_checked_too(tmp_path):
    """infra-agent/ calls ../infra/modules/agent-runtime."""
    module(tmp_path, {
        "infra-agent/.terraform.lock.hcl": LOCK_AWS_ONLY,
        "infra-agent/main.tf": 'module "agent" {\n  source = "../infra/modules/agent"\n}\n',
        "infra/modules/agent/main.tf": 'resource "terraform_data" "x" {\n  provisioner "local-exec" {}\n}\n'
                                       'module "more" {\n  source = "../../../../elsewhere"\n}\n',
    })
    problems = apply_tool.module_problems(tmp_path / "infra-agent")
    assert any("provisioner" in p for p in problems)
    assert any("leaves the repository" in p for p in problems)


def test_a_move_of_the_endpoint_is_shown_with_both_versions():
    endpoint = change("module.agent_runtime.aws_bedrockagentcore_agent_runtime_endpoint.live", "update")
    endpoint["type"] = apply_tool.ENDPOINT_TYPE
    endpoint["change"] |= {"before": {"agent_runtime_version": "6"}, "after": {"agent_runtime_version": "5"}}
    summary = apply_tool.summarize({"resource_changes": [endpoint]})
    assert "serves Runtime version 6 -> 5" in apply_tool.render(summary)
    endpoint["change"]["after"] = {"agent_runtime_version": "6"}  # another attribute changed
    assert apply_tool.summarize({"resource_changes": [endpoint]}).notes == []


def test_infra_approval_builds_the_approval_and_proposal_packages_and_passes_the_guard():
    script = str(apply_tool.ROOT / "tools" / "package_lambda.py")
    assert sorted(apply_tool.MODULES) == ["bootstrap", "infra", "infra-agent", "infra-approval"]
    assert apply_tool.package_commands("infra-approval") == [
        [sys.executable, script, "approval"],
        [sys.executable, script, "proposal"],
    ]
    assert apply_tool.package_commands("bootstrap") == []
    assert apply_tool.MODULES["infra-approval"]["profile"] == "rl-apply"
    assert apply_tool.module_problems(apply_tool.ROOT / "infra-approval") == []


def test_the_package_build_gets_no_aws_variable():
    env = {"AWS_PROFILE": "apply-profile", "aws_config_file": "x", "AWS_REGION": "eu-north-1", "PATH": "p", "TF_IN_AUTOMATION": "1"}
    assert apply_tool.package_env(env) == {"PATH": "p", "TF_IN_AUTOMATION": "1"}


@pytest.mark.parametrize("function", ["cases", "live"])
def test_the_infra_default_package_paths_are_where_the_build_writes(function):
    """infra/variables.tf reads ../build/lambda/rl-tool-<function>.zip; package_lambda.py writes there."""
    spec = importlib.util.spec_from_file_location("package_lambda_for_apply", apply_tool.ROOT / "tools" / "package_lambda.py")
    pkg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pkg)
    default = (pkg.OUT_DIR / f"{pkg.FUNCTIONS[function]}.zip").relative_to(apply_tool.ROOT).as_posix()
    variables = (apply_tool.ROOT / "infra" / "variables.tf").read_text(encoding="utf-8")
    assert f'default     = "../{default}"' in variables


@pytest.mark.parametrize("function", ["approval", "proposal"])
def test_the_infra_approval_default_package_paths_are_where_the_build_writes(function):
    """infra-approval/variables.tf reads ../build/lambda/rl-<function>.zip; package_lambda.py writes there."""
    spec = importlib.util.spec_from_file_location("package_lambda_for_apply", apply_tool.ROOT / "tools" / "package_lambda.py")
    pkg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pkg)
    default = (pkg.OUT_DIR / f"{pkg.FUNCTIONS[function]}.zip").relative_to(apply_tool.ROOT).as_posix()
    variables = (apply_tool.ROOT / "infra-approval" / "variables.tf").read_text(encoding="utf-8")
    assert f'default     = "../{default}"' in variables
    assert function in apply_tool.MODULES["infra-approval"]["packages"]


def test_executable_inside_the_repository_is_refused(tmp_path, monkeypatch):
    fake = apply_tool.ROOT / "tools" / "tests" / "terraform.cmd"
    monkeypatch.setattr(apply_tool.shutil, "which", lambda name: str(fake))
    try:
        apply_tool.find_tool("terraform")
    except PermissionError:
        pass
    else:
        raise AssertionError("an executable inside the repository must be refused")


def test_empty_plan_has_no_changes():
    summary = apply_tool.summarize({"resource_changes": [change("a.b", "no-op")]})
    assert not summary.has_changes
    assert apply_tool.render(summary).startswith("create 0, update 0, replace 0, destroy 0")
