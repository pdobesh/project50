"""Tests of tools/release_pr.py: the artifact writer of the workflow and the pull request opener."""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import release_pr
from release_json import validate_committed

FIXTURE = Path(__file__).resolve().parents[2] / "infra-agent" / "tests" / "fixtures" / "release.json"


def release():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_write_artifact_checks_and_writes_release_json(tmp_path, capsys):
    out = tmp_path / "release-json"
    assert release_pr.main(["write-artifact", "--out", str(out)], {"RELEASE_JSON": json.dumps(release())}) == 0
    assert json.loads((out / "release.json").read_text(encoding="utf-8")) == release()
    assert "release 2026.12.17-1" in capsys.readouterr().out


@pytest.mark.parametrize("value, message", [
    ("not json", "not JSON"),
    (json.dumps({**release(), "s3_version_id": "tfstate-x"}), "names a bucket"),
    (json.dumps({"version": "1"}), "missing key"),
])
def test_write_artifact_refuses_a_bad_release(tmp_path, capsys, value, message):
    assert release_pr.main(["write-artifact", "--out", str(tmp_path / "o")], {"RELEASE_JSON": value}) == 1
    assert message in capsys.readouterr().err and not (tmp_path / "o").exists()


def committed(artifact, version="1.0.0"):
    """What `release_agent.py package` makes of an artifact."""
    return {**artifact, "version": version, "build": artifact["version"], "config_hash": "c" * 64,
            "results": "evals/results/cfg-" + "c" * 12 + "/2026-12-26-live.json"}


class Fake:
    """git, gh and the project's tools: records commands; `gh run download` copies the fixture (or a changed one)
    to --dir; `release_agent.py package` writes what the real one would."""

    def __init__(self, artifact=None, dirty="", on_main_sha=None, ancestor=True, info=None, refuse=None,
                 staged=("agent/release.json", "agent/CHANGELOG.md"), unstaged="", head="release/1.0.0",
                 tfvars=("origin/main", "HEAD")):
        self.calls = []
        self.refuse, self.staged, self.unstaged, self.head = refuse, staged, unstaged, head
        self.info = info if info is not None else {"workflowName": "release", "headBranch": "main", "conclusion": "success"}
        self.artifact = artifact if artifact is not None else release()
        self.dirty, self.ancestor = dirty, ancestor
        self.tfvars = tfvars  # the commits that have agent.auto.tfvars
        self.on_main_sha = on_main_sha or "f" * 40

    def __call__(self, command, cwd=None, capture_output=True, text=True, check=False):
        self.calls.append(command)
        tool, args = command[0], command[1:]
        ok = lambda out="": SimpleNamespace(returncode=0, stdout=out, stderr="")  # noqa: E731
        if tool == sys.executable:
            if self.refuse in args:
                return SimpleNamespace(returncode=1, stdout="refused:\n- gate rule 1: no recordings", stderr="")
            if "package" in args:
                artifact = json.loads(Path(args[args.index("--release-json") + 1]).read_text(encoding="utf-8"))
                release_ = committed(artifact, args[args.index("--version") + 1])
                (release_pr.REPO / "agent" / "release.json").write_text(json.dumps(release_), encoding="utf-8")
            return ok()
        if tool == "gh" and args[:2] == ["run", "view"]:
            return ok(json.dumps(self.info))
        if tool == "gh" and args[:2] == ["run", "download"]:
            folder = Path(args[args.index("--dir") + 1])
            (folder / "release.json").write_text(json.dumps(self.artifact), encoding="utf-8")
            return ok()
        if tool == "gh" and args[:2] == ["pr", "create"]:
            return ok("https://github.com/pdobesh/project47/pull/99\n")
        if tool == "git" and args[0] == "ls-tree":
            return ok(release_pr.TFVARS if args[2] in self.tfvars else "")
        if tool == "git" and args[0] == "status":
            return ok(self.dirty)
        if tool == "git" and args[:2] == ["rev-parse", "--abbrev-ref"]:
            return ok(self.head)
        if tool == "git" and args[0] == "rev-parse":
            return ok(self.on_main_sha)
        if tool == "git" and args[0] == "diff":
            return ok("\n".join(self.staged) if "--cached" in args else self.unstaged)
        if tool == "git" and args[0] == "merge-base":
            return SimpleNamespace(returncode=0 if self.ancestor else 1, stdout="", stderr="not ancestor")
        return ok()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "agent").mkdir()
    monkeypatch.setattr(release_pr, "REPO", tmp_path)
    return tmp_path


def run_id():
    return release()["published_by_run"]


def prepare(*extra, fake):
    return release_pr.main([run_id(), "--version", "1.0.0", *extra], {}, fake)


def tools(fake):
    """The calls of the project's tools, without the interpreter and the folder."""
    return [[a if not a.endswith(".py") else Path(a).name for a in c[1:]] for c in fake.calls if c[0] == sys.executable]


def never_published(fake):
    return not any(c[:2] in (["git", "commit"], ["git", "push"], ["gh", "pr"]) for c in fake.calls)


def test_the_first_command_packages_on_a_branch_from_origin_main_and_only_stages(repo, capsys):
    fake = Fake()
    assert prepare(fake=fake) == 0
    switch = next(c for c in fake.calls if c[:3] == ["git", "switch", "--create"])
    assert switch[3:] == ["release/1.0.0", "origin/main"]
    [package] = tools(fake)
    assert package[:5] == ["-I", "release_agent.py", "package", "--version", "1.0.0"]
    assert package[-2:] == ["--base", "origin/main"] and "--major" not in package
    assert fake.calls.index(switch) < next(i for i, c in enumerate(fake.calls) if c[0] == sys.executable)
    assert ["git", "add", "agent/release.json", "agent/CHANGELOG.md"] in fake.calls and never_published(fake)
    assert "security gate" in capsys.readouterr().out


def test_a_later_release_also_moves_the_reference_and_the_readme(repo):
    fake = Fake()
    assert prepare("--major", "--reference-rerun", "evals/results/x/y-aa-live.json", fake=fake) == 0
    package, reference, markdown = tools(fake)
    assert package[-1] == "--major"
    assert reference == ["-m", "evals.gate", "--write-reference", committed(release())["results"],
                         "evals/results/x/y-aa-live.json"]
    assert markdown == ["replay.py", "--markdown"]
    assert next(c for c in fake.calls if c[:2] == ["git", "add"])[2:] == list(release_pr.RELEASE_FILES)


def test_a_refusal_of_package_leaves_no_branch(repo, capsys):
    fake = Fake(refuse="package")
    assert prepare(fake=fake) == 1
    assert "no recordings" in capsys.readouterr().err
    assert fake.calls[-2:] == [["git", "switch", "-"], ["git", "branch", "--delete", "release/1.0.0"]]
    assert not (repo / "agent" / "release.json").exists() and never_published(fake)


def test_open_commits_checks_and_opens_the_pull_request(repo, capsys):
    (repo / "agent" / "release.json").write_text(json.dumps(committed(release())), encoding="utf-8")
    fake = Fake()
    assert release_pr.main(["open", "1.0.0"], {}, fake) == 0
    assert tools(fake) == [["-I", "release_agent.py", "check", "--release", "--base", "origin/main"]]
    order = [i for i, c in enumerate(fake.calls) if c[:2] == ["git", "commit"] or c[0] == sys.executable
             or c[:2] == ["git", "push"]]
    assert [fake.calls[i][1] for i in order] == ["commit", "-I", "push"]
    push = next(c for c in fake.calls if c[:2] == ["git", "push"])
    assert push[-1] == "release/1.0.0" and "--force" not in push and "-f" not in push
    create = next(c for c in fake.calls if c[:3] == ["gh", "pr", "create"])
    assert "--base" in create and "main" in create and "2026.12.17-1" in create[-1]
    assert "pull/99" in capsys.readouterr().out


@pytest.mark.parametrize("change, message", [
    ({"head": "main"}, "on the branch"),
    ({"unstaged": "agent/core.py"}, "unstaged changes"),
    ({"staged": ("agent/release.json", "agent/core.py")}, "no part of a release: agent/core.py"),
    ({"refuse": "check"}, "gate rule 1"),
])
def test_open_pushes_nothing_that_is_not_a_checked_release(repo, capsys, change, message):
    (repo / "agent" / "release.json").write_text(json.dumps(committed(release())), encoding="utf-8")
    fake = Fake(**change)
    assert release_pr.main(["open", "1.0.0"], {}, fake) == 1
    assert message in capsys.readouterr().err
    assert not any(c[:2] in (["git", "push"], ["gh", "pr"]) for c in fake.calls)


TFVARS_STAGED = ("agent/release.json", "agent/CHANGELOG.md", "infra-agent/agent.auto.tfvars")


@pytest.mark.parametrize("staged, tfvars", [
    (TFVARS_STAGED, ()),  # the first release, not yet committed
    ((), ("HEAD",)),  # the same, `open` run again after the commit
])
def test_the_first_release_brings_the_pin_of_live(repo, capsys, staged, tfvars):
    (repo / "agent" / "release.json").write_text(json.dumps(committed(release())), encoding="utf-8")
    fake = Fake(staged=staged, tfvars=tfvars)
    assert release_pr.main(["open", "1.0.0"], {}, fake) == 0, capsys.readouterr().err
    assert any(c[:2] == ["git", "push"] for c in fake.calls)


@pytest.mark.parametrize("staged, tfvars, message", [
    (("agent/release.json", "agent/CHANGELOG.md"), (), "the first release brings infra-agent/agent.auto.tfvars"),
    (TFVARS_STAGED, ("origin/main", "HEAD"), "no part of a release: infra-agent/agent.auto.tfvars"),
])
def test_the_pin_of_live_comes_with_the_first_release_and_no_other(repo, capsys, staged, tfvars, message):
    (repo / "agent" / "release.json").write_text(json.dumps(committed(release())), encoding="utf-8")
    fake = Fake(staged=staged, tfvars=tfvars)
    assert release_pr.main(["open", "1.0.0"], {}, fake) == 1
    assert message in capsys.readouterr().err and never_published(fake)


def test_open_refuses_the_artifact_as_the_publish_job_wrote_it(repo, capsys):
    (repo / "agent" / "release.json").write_text(json.dumps(release()), encoding="utf-8")
    fake = Fake()
    assert release_pr.main(["open", "1.0.0"], {}, fake) == 1
    assert "missing key config_hash" in capsys.readouterr().err and never_published(fake)


def test_with_real_git_a_refusal_removes_the_branch_and_a_release_reaches_origin(tmp_path, monkeypatch, capsys):
    origin, work = tmp_path / "origin.git", tmp_path / "work"

    def sh(*args, cwd=work):
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()

    sh("init", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    sh("clone", "-q", str(origin), str(work), cwd=tmp_path)
    for key, value in (("user.name", "t"), ("user.email", "t"), ("core.autocrlf", "false")):
        sh("config", key, value)
    (work / "agent").mkdir()
    (work / "agent" / "CHANGELOG.md").write_text("log\n", encoding="utf-8")
    sh("switch", "-q", "-c", "main")
    sh("add", ".")
    sh("commit", "-qm", "start")
    sh("push", "-q", "origin", "main")
    monkeypatch.setattr(release_pr, "REPO", work)
    artifact = {**release(), "git_sha": sh("rev-parse", "HEAD")}

    def run(fake):
        def inner(command, **kwargs):
            if command[0] == "git":
                kwargs["cwd"] = work
                return subprocess.run(command, **kwargs)
            return fake(command, **kwargs)
        return inner

    args = [run_id(), "--version", "1.0.0"]
    assert release_pr.main(args, {}, run(Fake(artifact=artifact, refuse="package"))) == 1
    assert sh("branch", "--show-current") == "main" and "release/" not in sh("branch", "--list")
    assert release_pr.main(args, {}, run(Fake(artifact=artifact))) == 0
    assert sh("diff", "--cached", "--name-only") == "agent/release.json"
    assert release_pr.main(["open", "1.0.0"], {}, run(Fake())) == 1
    assert "agent.auto.tfvars" in capsys.readouterr().err
    (work / "infra-agent").mkdir()
    (work / "infra-agent" / "agent.auto.tfvars").write_text('live_version = "6"\n', encoding="utf-8")
    sh("add", "infra-agent/agent.auto.tfvars")
    assert release_pr.main(["open", "1.0.0"], {}, run(Fake())) == 0, capsys.readouterr().err
    assert sh("ls-remote", "--heads", "origin", "release/1.0.0").startswith(sh("rev-parse", "HEAD"))
    assert validate_committed(json.loads((work / "agent" / "release.json").read_text(encoding="utf-8"))) == []

def test_a_run_that_published_another_zip_is_refused(repo, capsys):
    fake = Fake(artifact={**release(), "published_by_run": "99999999999"})
    assert prepare(fake=fake) == 1
    assert "another run" in capsys.readouterr().err
    assert not any(c[:2] == ["git", "push"] for c in fake.calls)


def test_a_commit_that_is_not_on_origin_main_is_refused(repo, capsys):
    fake = Fake(ancestor=False)
    assert prepare(fake=fake) == 1
    assert "not on origin/main" in capsys.readouterr().err
    assert not any(c[:2] == ["git", "push"] for c in fake.calls)


def test_a_dirty_tree_and_a_bad_run_id_are_refused(repo, capsys):
    assert prepare(fake=Fake(dirty=" M agent/x.py")) == 1
    assert "changes" in capsys.readouterr().err
    assert release_pr.main(["12", "--version", "1.0.0"], {}, Fake()) == 1


def test_an_invalid_artifact_is_refused_before_any_branch(repo, capsys):
    fake = Fake(artifact={**release(), "model_id": "x"})
    assert prepare(fake=fake) == 1
    assert not any(c[:2] == ["git", "switch"] for c in fake.calls)


@pytest.mark.parametrize("info", [
    {"workflowName": "package", "headBranch": "main", "conclusion": "success"},
    {"workflowName": "release", "headBranch": "feature", "conclusion": "success"},
    {"workflowName": "release", "headBranch": "main", "conclusion": "failure"},
    {},
])
def test_only_a_successful_release_run_on_main_is_used(repo, capsys, info):
    fake = Fake(info=info)
    assert prepare(fake=fake) == 1
    assert "successful run of release.yml on main" in capsys.readouterr().err
    assert not any(c[:2] == ["gh", "run"] and c[2] == "download" for c in fake.calls)


def test_the_version_is_semantic_not_the_date_of_the_build(repo, capsys):
    fake = Fake()
    assert release_pr.main([run_id(), "--version", "2026.12.17-1"], {}, fake) == 1
    assert "MAJOR.MINOR.PATCH" in capsys.readouterr().err and fake.calls == []
