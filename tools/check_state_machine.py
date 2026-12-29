"""Check the rl-approval definition with Step Functions itself, before anything is applied.

The definition is rendered with the same placeholders as approval/tests/test_state_machine_graph.py
(account 111122223333, no real function) and sent to ValidateStateMachineDefinition. That call
creates nothing and costs nothing. It finds what the graph test cannot: ASL and JSONata syntax,
unknown fields, unreachable states. It does not evaluate the JSONata expressions on data.

    python tools/check_state_machine.py              # profile "default" (read-only is enough)
    python tools/check_state_machine.py --profile other

Exit code 0: the result is OK with no diagnostic, warnings included. 1: any diagnostic. 2: the call
was refused.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from approval.tests.test_state_machine_graph import render  # noqa: E402

DEFINITION = ROOT / "infra-approval" / "statemachine" / "rl-approval.asl.json"


def check(client, out=print) -> int:
    definition = json.dumps(render(DEFINITION.read_text(encoding="utf-8")))
    try:
        result = client.validate_state_machine_definition(definition=definition, type="STANDARD", severity="WARNING", maxResults=100)
    except Exception as error:  # botocore ClientError and anything else: the check did not run
        code = getattr(error, "response", {}).get("Error", {}).get("Code", type(error).__name__)
        out(f"cannot validate: {code}")
        return 2
    diagnostics = result.get("diagnostics", [])
    for d in diagnostics:
        out(f"{d['severity']} {d['code']} {d.get('location', '')}: {d['message']}")
    truncated = " (truncated)" if result.get("truncated") else ""
    out(f"rl-approval: {result['result']}, {len(diagnostics)} diagnostics{truncated}")
    return 0 if result["result"] == "OK" and not diagnostics and not truncated else 1


def main(argv: list[str] | None = None, client_factory=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", default="default")
    args = parser.parse_args(argv)
    if client_factory is None:
        import boto3  # imported here so that --help and the tests work without boto3

        def client_factory(profile):
            return boto3.Session(profile_name=profile, region_name="eu-north-1").client("stepfunctions")

    return check(client_factory(args.profile))


if __name__ == "__main__":
    sys.exit(main())
