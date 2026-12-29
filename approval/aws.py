"""AWS access of the approval functions: one cached client per service, boto3 imported on first use.

Lambda code imports only the standard library, rl_common, approval and gateway at module level
(CLAUDE.md); boto3 comes with the Lambda runtime. Tests put fakes into CLIENTS.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

CLIENTS: dict[str, object] = {}
ACCOUNT = re.compile(r"[0-9]{12}")
MISSING = {"NoSuchKey", "AccessDenied", "404", "403"}


def client(service: str):
    if service not in CLIENTS:
        import boto3
        from botocore.config import Config

        config = Config(connect_timeout=3, read_timeout=10, retries={"mode": "standard", "max_attempts": 3})
        CLIENTS[service] = boto3.client(service, config=config)
    return CLIENTS[service]


def now() -> str:
    """UTC time as 2026-12-16T10:00:00.000Z."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def account(context: object) -> str:
    """The function's own account, from its ARN: the expected owner of every bucket it touches."""
    parts = str(getattr(context, "invoked_function_arn", "")).split(":")
    if len(parts) < 5 or not ACCOUNT.fullmatch(parts[4]):
        raise ValueError("the function ARN names no account")
    return parts[4]


def error_code(exc: Exception) -> str | None:
    """The code of an AWS client error, the class name of a botocore or urllib3 error, else None."""
    response = getattr(exc, "response", None)
    if isinstance(response, dict) and isinstance(response.get("Error"), dict):
        return str(response["Error"].get("Code") or "unknown")
    if type(exc).__module__.split(".")[0] in {"botocore", "urllib3"}:
        return type(exc).__name__
    return None


def s3_reader(bucket: str, owner: str, limit: int):
    """get(key) -> bytes | None for one bucket. None: missing or not readable. Other errors raise."""

    def get(key: str) -> bytes | None:
        try:
            response = client("s3").get_object(Bucket=bucket, Key=key, ExpectedBucketOwner=owner)
            return response["Body"].read(limit + 1)
        except Exception as exc:  # noqa: BLE001 - sorted: a missing object is None, anything else raises
            if error_code(exc) in MISSING:
                return None
            raise

    return get
