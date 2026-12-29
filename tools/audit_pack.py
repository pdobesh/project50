"""Download, check and redact the audit records of one change request (brief SHOULD item; PLAN.md U3, U4).

    python tools/audit_pack.py <proposal id>                       # profile rl-plan, read-only
    python tools/audit_pack.py <proposal id> --date 2026-12-20 --out audit-pack-x

Reads audit/<date>/<proposal id>/*.json from rl-audit-<account>-eu-north-1 and checks:
  - the hash chain (rl_common/audit.verify): seq from 0 without a gap, each prev_sha256 the SHA-256
    of the body before, one proposal, count on the last record (the outcome);
  - each key names the seq and state inside its record;
  - S3 returns each body with the SHA-256 checksum it was written with, and the body matches it;
  - each object is held by Object Lock in GOVERNANCE mode;
  - each key has exactly one version and no delete marker: nothing was overwritten or removed.

Writes the pack (default audit-pack-<proposal id>/, ignored by git):
  records/<seq>-<state>.json   each record, redacted: the account ID becomes <ACCOUNT_ID>, the
                               approver <approver>, an IAM user name <user>, a role session name
                               <session>; an instance ID is kept only as i-<last 4 characters>
                               (as tools/redact_ssm_commands.py does); in any text an EC2 host name
                               <host>, an IPv4 address <ip>, an email address <email>, an access key
                               ID <access-key-id>, a run of 100 or more token characters <long-token>
  cloudtrail-approval.json     the CloudTrail event of the approval call (brief OPTIONAL), when one
                               can be matched: SendTaskSuccess or SendTaskFailure by rl-approver in
                               the 10 minutes before the decision record. Only selected fields: who,
                               when, which call, whether MFA was used; never the request parameters
                               (CloudTrail hides the task token and output, and the tool does not rely
                               on that). Management events: free in Event history for 90 days.
  summary.md                   the records with the SHA-256 of each original body, and the checks

The redacted records no longer hash to the chain; summary.md keeps the original hashes, so whoever
may read the bucket can compare. Read the pack before copying it to results/approval/: the
approver's reason is free text.

The CloudTrail lookup uses --cloudtrail-profile (default "default", the read-only user). No match
is a note, not a failure: events can take minutes to appear, and a timeout has no call. A matched
call made without MFA is a failure, unless --mfa-not-required says the owner turned MFA off for rl-approver
(approver_require_mfa = false in bootstrap/): then it is a note in the summary and the pack says so.

Exit 0 when every check passes, 1 when one fails, 2 when the records cannot be read.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rl_common import audit  # noqa: E402

REGION = "eu-north-1"
# The same shapes as tools/redact_ssm_commands.py: an instance ID keeps its last 4 characters.
# The lookbehind does not exclude "-", so an ID inside a name such as node-i-<id> is shortened too.
INSTANCE = re.compile(r"(?<![A-Za-z0-9])i-([0-9a-f]{8}|[0-9a-f]{17})(?![0-9a-f])")
HOST = re.compile(r"(?<![A-Za-z0-9])(ip|ec2)-[0-9]{1,3}(-[0-9]{1,3}){3}(\.[A-Za-z0-9-]+)*")
# Not part of a longer dotted number (1.2.3.4.5), but a full stop before or after it is fine.
IPV4 = re.compile(r"(?<![0-9])(?<![0-9]\.)([0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9]|\.[0-9])")
# What must not survive: an instance ID longer than 4 characters, an IPv4 address.
LEFTOVER = re.compile(r"(?<![A-Za-z0-9])i-[0-9a-f]{5,}|" + IPV4.pattern)
KEY = re.compile(r"audit/(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})/(?P<id>[A-Za-z0-9_-]{1,80})/(?P<seq>[0-9]{3})-(?P<state>[a-z-]+)\.json")
DATE_PREFIX = re.compile(r"audit/([0-9]{4}-[0-9]{2}-[0-9]{2})/")
MAX_RECORDS = 100
MAX_BYTES = 256 * 1024


class ReadError(Exception):
    """The records could not be read completely."""


@dataclass
class Record:
    key: str
    body: bytes
    sha256: str
    retention: str
    problems: list[str] = field(default_factory=list)


def _code(error: Exception) -> str:
    return str(getattr(error, "response", {}).get("Error", {}).get("Code", type(error).__name__))


def _list(s3, **kwargs) -> list[dict]:
    """Every page of list_objects_v2."""
    pages = []
    while True:
        page = s3.list_objects_v2(**kwargs)
        pages.append(page)
        if not page.get("IsTruncated"):
            return pages
        kwargs["ContinuationToken"] = page["NextContinuationToken"]


def find_keys(s3, bucket: str, account: str, proposal_id: str, date: str | None) -> list[str]:
    """The record keys of one proposal, in seq order; the newest date with records wins."""
    if date is None:
        pages = _list(s3, Bucket=bucket, Prefix="audit/", Delimiter="/", ExpectedBucketOwner=account)
        prefixes = [p["Prefix"] for page in pages for p in page.get("CommonPrefixes", [])]
        dates = sorted({m.group(1) for p in prefixes if (m := DATE_PREFIX.fullmatch(p))}, reverse=True)
    else:
        dates = [date]
    for day in dates:
        pages = _list(s3, Bucket=bucket, Prefix=f"audit/{day}/{proposal_id}/", ExpectedBucketOwner=account)
        keys = sorted(o["Key"] for page in pages for o in page.get("Contents", []))
        if keys:
            if len(keys) > MAX_RECORDS:
                raise ReadError(f"{len(keys)} records, more than {MAX_RECORDS}")
            return keys
    return []


def read_record(s3, bucket: str, account: str, key: str) -> Record:
    problems = []
    response = s3.get_object(Bucket=bucket, Key=key, ExpectedBucketOwner=account, ChecksumMode="ENABLED")
    body = response["Body"].read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ReadError(f"{key}: larger than {MAX_BYTES} bytes")
    digest = hashlib.sha256(body).digest()
    stored = response.get("ChecksumSHA256")
    if stored is None:
        problems.append(f"{key}: S3 returned no SHA-256 checksum (written without ChecksumAlgorithm SHA256)")
    elif stored != base64.b64encode(digest).decode("ascii"):
        problems.append(f"{key}: the body does not match the SHA-256 checksum S3 stored")

    try:
        retention = s3.get_object_retention(Bucket=bucket, Key=key, ExpectedBucketOwner=account)["Retention"]
        mode, until = retention.get("Mode"), retention.get("RetainUntilDate")
        held = f"{mode} until {until.isoformat() if hasattr(until, 'isoformat') else until}"
        if mode != "GOVERNANCE":
            problems.append(f"{key}: Object Lock mode {mode}, expected GOVERNANCE")
    except Exception as error:  # noqa: BLE001 - no retention is a finding, not a crash
        if _code(error) != "NoSuchObjectLockConfiguration":
            raise
        held = "none"
        problems.append(f"{key}: no Object Lock retention")
    return Record(key, body, digest.hex(), held, problems)


def version_problems(s3, bucket: str, account: str, prefix: str, keys: list[str]) -> list[str]:
    """One version per key and no delete marker under the proposal's prefix."""
    found = []
    versions: dict[str, int] = {}
    kwargs = {"Bucket": bucket, "Prefix": prefix, "ExpectedBucketOwner": account}
    while True:
        page = s3.list_object_versions(**kwargs)
        for v in page.get("Versions", []):
            versions[v["Key"]] = versions.get(v["Key"], 0) + 1
        for marker in page.get("DeleteMarkers", []):
            found.append(f"{marker['Key']}: delete marker (a record was removed)")
        if not page.get("IsTruncated"):
            break
        kwargs.update(KeyMarker=page.get("NextKeyMarker"), VersionIdMarker=page.get("NextVersionIdMarker"))
    for key, count in sorted(versions.items()):
        if count != 1:
            found.append(f"{key}: {count} versions (a record was overwritten)")
        if key not in keys:
            found.append(f"{key}: a version without a current object")
    return found


def key_problems(records: list[Record], proposal_id: str) -> list[str]:
    found = []
    for record in records:
        match = KEY.fullmatch(record.key)
        if not match or match.group("id") != proposal_id:
            found.append(f"{record.key}: not a record key of {proposal_id}")
            continue
        try:
            document = json.loads(record.body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue  # audit.verify reports it
        if (document.get("seq"), document.get("state")) != (int(match.group("seq")), match.group("state")):
            found.append(f"{record.key}: the key does not match seq {document.get('seq')} and state {document.get('state')!r}")
    last = KEY.fullmatch(records[-1].key) if records else None
    if last and last.group("state") != "outcome":
        found.insert(0, f"the last record is {last.group('state')!r}, not the outcome")
    return found


def redact(body: bytes, account: str | None) -> str:
    """A record for a public repository: no account ID, no approver identity, no IAM user name, no
    full instance ID, no host name or IP address (the dry-run, execute and verify records carry the
    instance ID and the command output).

    With account None (tools/redact_ssm_commands.py, for an input that names no account) every rule
    runs but the account's, and no digits are replaced: the 64 zeros of the first record's
    prev_sha256 stay as they are. That caller fails on a 12-digit number that is left (not one
    inside a hash or a UUID)."""
    document = json.loads(body)

    def walk(node: object) -> object:
        if isinstance(node, dict):
            return {k: ("<approver>" if k == "approver" else walk(v)) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        if isinstance(node, str):
            node = re.sub(r":user/[A-Za-z0-9+=,.@_/-]+", ":user/<user>", node)
            node = re.sub(r"(assumed-role/[A-Za-z0-9+=,.@_-]+)/[A-Za-z0-9+=,.@_-]+", r"\1/<session>", node)
            # Free text (the approver's reason, command output) is reviewed by hand; these are the
            # shapes that must never reach the public repository even if the review misses them.
            node = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", "<email>", node)
            node = re.sub(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b", "<access-key-id>", node)
            node = re.sub(r"[A-Za-z0-9+/=_.-]{100,}", "<long-token>", node)
            node = INSTANCE.sub(lambda m: "i-" + m.group(1)[-4:], node)
            node = HOST.sub("<host>", node)
            node = IPV4.sub("<ip>", node)
            return node if account is None else node.replace(account, "<ACCOUNT_ID>")
        return node

    text = json.dumps(walk(document), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if account is not None and account in text:
        raise ReadError("the account ID survived redaction")
    if LEFTOVER.search(text):
        raise ReadError("an instance ID or an IPv4 address survived redaction")
    return text


APPROVER_ROLE = "rl-approver"
CALLS = {"approved": "SendTaskSuccess", "rejected": "SendTaskFailure"}
WINDOW = timedelta(minutes=10)


def approval_call(trail, records: list[Record]) -> tuple[dict | None, str]:
    """The approval call's CloudTrail event, reduced to selected fields, and a note for the summary."""
    documents = []
    for record in records:
        try:
            documents.append(json.loads(record.body))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    decisions = [d for d in documents if d.get("state") == "decision"]
    if len(decisions) != 1:
        return None, "no decision record (a timeout or an invalid request): no approval call to look for"
    decision = decisions[0]
    data = decision.get("data") if isinstance(decision.get("data"), dict) else {}
    inner = data.get("decision") if isinstance(data.get("decision"), dict) else {}
    verdict = inner.get("decision")
    name = CALLS.get(verdict)
    if name is None:
        return None, f"decision {verdict!r}: no approval call to look for"
    try:
        at = datetime.fromisoformat(str(decision.get("time")).replace("Z", "+00:00"))
    except ValueError:
        return None, "the decision record has no valid time"
    events, token = [], None
    while True:
        kwargs = {"LookupAttributes": [{"AttributeKey": "EventName", "AttributeValue": name}],
                  "StartTime": at - WINDOW, "EndTime": at + timedelta(minutes=1)}
        if token:
            kwargs["NextToken"] = token
        try:
            page = trail.lookup_events(**kwargs)
        except Exception as error:  # noqa: BLE001 - CloudTrail is an addition: the records stand without it
            return None, f"CloudTrail unavailable ({_code(error)}): no approval call attached"
        events += page.get("Events", [])
        token = page.get("NextToken")
        if not token or len(events) > 50:
            break
    matches = []
    for event in events:
        try:
            detail = json.loads(event.get("CloudTrailEvent", "{}"))
        except json.JSONDecodeError:
            continue
        issuer = (((detail.get("userIdentity") or {}).get("sessionContext") or {}).get("sessionIssuer") or {})
        if issuer.get("userName") == APPROVER_ROLE:
            matches.append(detail)
    if len(matches) != 1:
        return None, f"{len(matches)} {name} calls by {APPROVER_ROLE} in the 10 minutes before the decision: none attached"
    detail = matches[0]
    identity = detail.get("userIdentity") or {}
    context = identity.get("sessionContext") or {}
    picked = {
        "eventTime": detail.get("eventTime"),
        "eventName": detail.get("eventName"),
        "eventSource": detail.get("eventSource"),
        "awsRegion": detail.get("awsRegion"),
        "eventID": detail.get("eventID"),
        "errorCode": detail.get("errorCode"),
        "userIdentity": {
            "type": identity.get("type"),
            "arn": identity.get("arn"),
            "sessionIssuer": (context.get("sessionIssuer") or {}).get("arn"),
            "mfaAuthenticated": (context.get("attributes") or {}).get("mfaAuthenticated"),
            "sessionCreated": (context.get("attributes") or {}).get("creationDate"),
        },
    }
    return picked, f"{name} at {picked['eventTime']} by {APPROVER_ROLE}, MFA {picked['userIdentity']['mfaAuthenticated']}"


def summary(proposal_id: str, records: list[Record], problems: list[str], trail_note: str | None = None) -> str:
    lines = [
        f"# Audit pack: {proposal_id}",
        "",
        "SHA-256 is of the original body in the bucket; the files in records/ are redacted and do not hash to it.",
        "",
        "| seq | state | time | SHA-256 of the stored body | Object Lock |",
        "|---|---|---|---|---|",
    ]
    for record in records:
        try:
            document = json.loads(record.body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            document = {}
        lines.append(f"| {document.get('seq', '?')} | {document.get('state', '?')} | {document.get('time', '?')} | `{record.sha256}` | {record.retention} |")
    lines += ["", "## Checks", ""]
    lines += [f"- FAIL {p}" for p in problems] or ["- ok: hash chain, keys, checksums, Object Lock, one version per key"]
    if trail_note is not None:
        lines += ["", "## Approval call in CloudTrail", "", f"- {trail_note}"]
    return "\n".join(lines) + "\n"


def build(s3, account: str, proposal_id: str, date: str | None, out_dir: Path, out=print, trail=None, mfa_required: bool = True) -> int:
    if audit.safe_id(proposal_id) != proposal_id:
        out("the proposal ID has characters a record key cannot have")
        return 2
    bucket = f"rl-audit-{account}-{REGION}"
    try:
        keys = find_keys(s3, bucket, account, proposal_id, date)
        if not keys:
            out(f"no audit records for {proposal_id}")
            return 2
        records = [read_record(s3, bucket, account, key) for key in keys]
        prefix = keys[0].rsplit("/", 1)[0] + "/"
        problems = audit.verify([r.body for r in records])
        problems += key_problems(records, proposal_id)
        problems += [p for r in records for p in r.problems]
        problems += version_problems(s3, bucket, account, prefix, keys)
        redacted = [(Path(r.key).name, redact(r.body, account)) for r in records]
        call, trail_note = (None, None)
        if trail is not None:
            call, trail_note = approval_call(trail, records)
            if call is not None and call["userIdentity"]["mfaAuthenticated"] != "true":
                if mfa_required:
                    problems.append("the approval call was made without MFA")
                else:
                    trail_note += "; MFA was not required for rl-approver in this run"
        call_text = None if call is None else redact(json.dumps(call).encode("utf-8"), account)
    except ReadError as error:
        out(f"cannot build the pack: {error}")
        return 2
    except Exception as error:  # noqa: BLE001 - AWS refused a call: the pack would be incomplete
        out(f"cannot read the records: {_code(error)}")
        return 2

    (out_dir / "records").mkdir(parents=True, exist_ok=True)
    for name, text in redacted:
        (out_dir / "records" / name).write_text(text, encoding="utf-8", newline="\n")
    if call_text is not None:
        (out_dir / "cloudtrail-approval.json").write_text(call_text, encoding="utf-8", newline="\n")
    (out_dir / "summary.md").write_text(summary(proposal_id, records, problems, trail_note), encoding="utf-8", newline="\n")
    for problem in problems:
        out(f"FAIL {problem}")
    out(f"{len(records)} records -> {out_dir}")
    return 1 if problems else 0


def main(argv: list[str] | None = None, connect=None, trail_connect=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("proposal_id")
    parser.add_argument("--date", help="the start date in the key, YYYY-MM-DD; default: search the dates in the bucket")
    parser.add_argument("--out", type=Path, help="default: audit-pack-<proposal id>")
    parser.add_argument("--profile", default="rl-plan")
    parser.add_argument("--cloudtrail-profile", default="default", help="reads CloudTrail Event history; 'none' skips it")
    parser.add_argument("--mfa-not-required", action="store_true", help="the owner set approver_require_mfa = false: an approval call without MFA is a note, not a failure")
    args = parser.parse_args(argv)
    if args.date is not None and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", args.date):
        parser.error("--date must be YYYY-MM-DD")

    if connect is None:
        import boto3

        def connect(profile: str):
            session = boto3.Session(profile_name=profile, region_name=REGION)
            return session.client("s3"), session.client("sts").get_caller_identity()["Account"]

    s3, account = connect(args.profile)
    trail = None
    if args.cloudtrail_profile != "none":
        if trail_connect is None:
            import boto3  # only when CloudTrail is read: the tests and CI have no boto3

            def trail_connect(profile: str):
                return boto3.Session(profile_name=profile, region_name=REGION).client("cloudtrail")

        trail = trail_connect(args.cloudtrail_profile)
    return build(s3, account, args.proposal_id, args.date, args.out or Path(f"audit-pack-{args.proposal_id}"), trail=trail, mfa_required=not args.mfa_not_required)


if __name__ == "__main__":
    sys.exit(main())
