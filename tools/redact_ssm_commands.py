"""Redact the SSM command history of rl-runbook for results/approval/ (PLAN.md, Phase 6; docs/runs.md).

    aws.exe ssm list-commands --profile default --region eu-north-1 \\
        --filters key=DocumentName,value=rl-runbook > commands.json
    python tools/redact_ssm_commands.py commands.json --out ssm-commands.json
    python tools/redact_ssm_commands.py commands.json --proposal live-<32 hex> --out ssm-commands.json
    aws.exe ssm list-commands ... | python tools/redact_ssm_commands.py - > ssm-commands.json

Reads the JSON of `aws ssm list-commands` (or `list-command-invocations`, or an audit record: any JSON)
from a file or from stdin ("-", the default) and writes a redacted copy:

  - the account ID becomes <ACCOUNT_ID> (every 12-digit account found in an ARN or a bucket name,
    and every --account given); with none found, no digits are replaced;
  - an instance ID is kept only as i-<last 4 characters>;
  - an IAM user name becomes <user>, a role session name <session>, an e-mail address <email>, an
    access key ID <access-key-id>, a run of 100 or more token characters <long-token>, an EC2 host
    name <host>, an IPv4 address <ip> (tools/audit_pack.py redact(), the same rules as for the
    audit records);
  - command output (Output, StandardOutputContent, StandardErrorContent and their URLs, and the S3
    bucket and prefix of the output) is dropped: the value becomes "<dropped>". The output of each
    step is in the audit record, which has been through audit_pack.py.

docs/runs.md, step 7, also runs it over each record of an audit pack, as a second check: it masks an
account ID found in another ARN and fails on another 12-digit number, unless a digit or a letter a-f
touches it (as in a hash) or it is in a UUID.

--proposal <id> keeps only the entries whose Comment is that proposal ID (the workflow sends every
command with Comment = proposal ID). A run that sent no command gives an empty list: that is the
proof that nothing was executed. The summary on stderr counts the commands by Mode.

It fails, writes nothing and exits 1 if a 12-digit number, an account ID given with --account, an
instance ID with more than 4 characters or an IPv4 address is left. Exit 2: the input is not JSON.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS = Path(__file__).resolve().parent
for folder in (REPO, TOOLS):
    if str(folder) not in sys.path:
        sys.path.append(str(folder))

import audit_pack  # noqa: E402

DROPPED = "<dropped>"
DROP_KEYS = {
    "Output",
    "StandardOutputContent",
    "StandardErrorContent",
    "StandardOutputUrl",
    "StandardErrorUrl",
    "OutputS3BucketName",
    "OutputS3KeyPrefix",
}
ARN_ACCOUNT = re.compile(r"arn:[a-z-]+:[a-z0-9-]*:[a-z0-9-]*:([0-9]{12}):")
BUCKET_ACCOUNT = re.compile(r"rl-[a-z]+-([0-9]{12})-[a-z0-9-]+")
# A run of 12 digits that is not part of a longer hex string (a SHA-256 in a record often holds one).
TWELVE_DIGITS = re.compile(r"(?<![0-9a-fA-F])[0-9]{12}(?![0-9a-fA-F])")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")  # a command ID: its last group may be 12 digits
INSTANCE = re.compile(r"(?<![A-Za-z0-9-])i-([0-9a-f]{8}|[0-9a-f]{17})(?![0-9a-f])")


class Leftover(Exception):
    """An identifier survived redaction."""


def accounts_in(text: str, given: list[str]) -> list[str]:
    found = set(given) | set(ARN_ACCOUNT.findall(text)) | set(BUCKET_ACCOUNT.findall(text))
    return sorted(found)


def keep_instance(node: object) -> object:
    """Drop the output keys and shorten every instance ID, at any depth."""
    if isinstance(node, dict):
        return {k: (DROPPED if k in DROP_KEYS else keep_instance(v)) for k, v in node.items()}
    if isinstance(node, list):
        return [keep_instance(v) for v in node]
    if isinstance(node, str):
        return INSTANCE.sub(lambda m: "i-" + m.group(1)[-4:], node)
    return node


def only_proposal(document: object, proposal_id: str) -> object:
    """Keep the entries of every top-level list whose Comment is the proposal ID."""
    if not isinstance(document, dict):
        raise ValueError("--proposal needs the JSON object of list-commands")
    result = {}
    for key, value in document.items():
        if isinstance(value, list) and all(isinstance(v, dict) for v in value):
            value = [v for v in value if v.get("Comment") == proposal_id]
        result[key] = value
    return result


def redact_document(document: object, accounts: list[str]) -> str:
    """The redacted text. Raises Leftover if an identifier survives."""
    text = json.dumps(keep_instance(document), ensure_ascii=False)
    found = accounts_in(text, accounts)
    # No account found (a record of audit_pack.py holds <ACCOUNT_ID> already): the other rules still
    # run, and no digits are replaced. A 12-digit stand-in for the account would turn each run of 12
    # zeros into <ACCOUNT_ID>, such as the first record's prev_sha256. The checks below still fail
    # on a 12-digit number that is left (TWELVE_DIGITS: not one inside a hash or a UUID).
    for account in found or [None]:
        text = audit_pack.redact(text.encode("utf-8"), account)
    for account in accounts:
        if account in text:
            raise Leftover("an account ID given with --account survived")
    if TWELVE_DIGITS.search(UUID.sub("<uuid>", text)):
        raise Leftover("a 12-digit number is left; it may be an account ID")
    if re.search(r"(?<![A-Za-z0-9-])i-[0-9a-f]{5,}", text):
        raise Leftover("an instance ID longer than 4 characters is left")
    return text


def modes(document: object) -> dict[str, int]:
    """Commands by Mode, for the summary."""
    count: dict[str, int] = {}
    if isinstance(document, dict):
        for command in document.get("Commands", []) if isinstance(document.get("Commands"), list) else []:
            parameters = command.get("Parameters") if isinstance(command, dict) else None
            mode = (parameters or {}).get("Mode") if isinstance(parameters, dict) else None
            label = mode[0] if isinstance(mode, list) and mode and isinstance(mode[0], str) else "unknown"
            count[label] = count.get(label, 0) + 1
    return count


def main(argv: list[str] | None = None, stdin=None, stdout=None, stderr=None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", nargs="?", default="-", help="a JSON file, or - for stdin (default)")
    parser.add_argument("--out", type=Path, help="write here instead of stdout")
    parser.add_argument("--account", action="append", default=[], help="an account ID to remove (repeatable)")
    parser.add_argument("--proposal", help="keep only the commands whose Comment is this proposal ID")
    args = parser.parse_args(argv)
    for account in args.account:
        if not re.fullmatch(r"[0-9]{12}", account):
            parser.error("--account must be 12 digits")
    try:
        raw = stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
        document = json.loads(raw)
        if args.proposal is not None:
            document = only_proposal(document, args.proposal)
    except (OSError, ValueError) as error:
        print(f"cannot read the input: {error.__class__.__name__}", file=stderr)
        return 2
    try:
        text = redact_document(document, args.account)
    except (Leftover, audit_pack.ReadError) as error:
        print(f"not written: {error}", file=stderr)
        return 1
    if args.out:
        args.out.write_text(text, encoding="utf-8", newline="\n")
    else:
        stdout.write(text)
    count = modes(json.loads(text))
    detail = ", ".join(f"{mode} {n}" for mode, n in sorted(count.items())) or "none"
    print(f"{sum(count.values())} commands ({detail})", file=stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
