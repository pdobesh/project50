"""Check the rl-* SSM documents deployed in the account (PLAN.md, Phase 2). Read-only.

approval/tests/test_ssm_documents.py checks the files in this repository. This tool checks what is
deployed, because that is what a sender runs. For every rl-* document it:

  - runs the same rules (approval/ssm_rules.py) on the deployed default version;
  - compares the deployed content with <root>/ssm/<name>.yaml of this repository;
  - requires the default version to be the latest version (no older version left as default);
  - requires the document not to be shared with another account or with everybody;
  - reports an rl-* document owned by the account that this repository does not have (nothing
    tested it) and a repository document that is not deployed (--require-all makes that a failure).

Usage (from the repository root, profile "default" = the read-only user):
    python tools/check_ssm_docs.py
    python tools/check_ssm_docs.py --profile rl-plan --require-all

Exit 0 when every check passes, 1 when one fails, 2 when AWS refuses a call.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from approval import ssm_rules  # noqa: E402

REGION = "eu-north-1"
PREFIX = "rl-"


class AccessError(Exception):
    """AWS refused a call this tool needs; the result would be incomplete."""


def _code(error: Exception) -> str:
    return str(getattr(error, "response", {}).get("Error", {}).get("Code", type(error).__name__))


def deployed_names(ssm) -> list[str]:
    """Names of the rl-* documents the account owns."""
    names: list[str] = []
    # Only Owner=Self is filtered in the call; the name prefix is checked here, so a filter that
    # matches whole names only cannot hide a document.
    kwargs = {"Filters": [{"Key": "Owner", "Values": ["Self"]}]}
    while True:
        page = ssm.list_documents(**kwargs)
        names += [d["Name"] for d in page.get("DocumentIdentifiers", []) if d.get("Name", "").startswith(PREFIX)]
        if not page.get("NextToken"):
            return sorted(set(names))
        kwargs["NextToken"] = page["NextToken"]


def check(name: str, local: object, ssm) -> list[str]:
    """Problems of one deployed document; local is the parsed repository file, or None."""
    problems: list[str] = []
    try:
        description = ssm.describe_document(Name=name)["Document"]
        content = ssm.get_document(Name=name, DocumentFormat="JSON")["Content"]
        shared = ssm.describe_document_permission(Name=name, PermissionType="Share")
    except Exception as error:  # noqa: BLE001 - every AWS refusal means the check is incomplete
        raise AccessError(f"{name}: {_code(error)}") from error

    try:
        deployed = json.loads(content)
    except json.JSONDecodeError:
        return [f"{name}: the deployed content is not JSON"]

    problems += ssm_rules.check_document(name, deployed)
    if local is None:
        problems.append(f"{name}: deployed, but this repository has no ssm/{name}.yaml, so nothing tested it")
    elif _normal(deployed) != _normal(local):
        problems.append(f"{name}: the deployed content differs from the repository file")
    if str(description.get("DefaultVersion")) != str(description.get("LatestVersion")):
        problems.append(f"{name}: default version {description.get('DefaultVersion')} is not the latest version {description.get('LatestVersion')}")
    if description.get("Status") not in (None, "Active"):
        problems.append(f"{name}: status {description.get('Status')}")
    accounts = shared.get("AccountIds", []) + [s.get("AccountId") for s in shared.get("AccountSharingInfoList", [])]
    if any(accounts):
        problems.append(f"{name}: shared with {'everybody' if 'all' in accounts else 'another account'}")
    return problems


def _normal(document: object) -> str:
    """Comparable form: the YAML file and the JSON from SSM describe the same data."""
    return json.dumps(document, sort_keys=True, separators=(",", ":"))


def run(ssm, local_documents: dict[str, object], require_all: bool, out=print) -> int:
    failed = False
    try:
        names = deployed_names(ssm)
    except Exception as error:  # noqa: BLE001
        out(f"cannot list documents: {_code(error)}")
        return 2
    wanted = sorted(n for n in local_documents if n.startswith(PREFIX))
    for name in sorted(set(names) | set(wanted)):
        if name not in names:
            out(f"{'FAIL' if require_all else 'note'} {name}: in this repository, not deployed")
            failed |= require_all
            continue
        try:
            problems = check(name, local_documents.get(name), ssm)
        except AccessError as error:
            out(f"cannot check {error}")
            return 2
        for problem in problems:
            out(f"FAIL {problem}")
        if not problems:
            out(f"ok   {name}")
        failed |= bool(problems)
    return 1 if failed else 0


def main(argv: list[str] | None = None, client_factory=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", default="default")
    parser.add_argument("--require-all", action="store_true", help="a repository document that is not deployed fails")
    args = parser.parse_args(argv)

    if client_factory is None:
        import boto3

        def client_factory(profile: str):
            return boto3.Session(profile_name=profile, region_name=REGION).client("ssm")

    local = {name: ssm_rules.load(path) for name, path in ssm_rules.repository_documents().items()}
    return run(client_factory(args.profile), local, args.require_all)


if __name__ == "__main__":
    sys.exit(main())
