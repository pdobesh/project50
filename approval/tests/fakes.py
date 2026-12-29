"""In-memory stand-ins for the AWS clients the approval functions and tools/approve.py use.

They check the arguments the code must pass (expected bucket owner, checksum, conditional write)
and answer errors the way botocore does: an exception with response["Error"]["Code"].
"""

from __future__ import annotations

import io
import re

ACCOUNT = "111122223333"
REGION = "eu-north-1"
EVIDENCE_BUCKET = f"rl-evidence-{ACCOUNT}-{REGION}"
AUDIT_BUCKET = f"rl-audit-{ACCOUNT}-{REGION}"
TABLE = "rl-proposals"


class AwsError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class Context:
    invoked_function_arn = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:rl-approval-test"


class FakeS3:
    def __init__(self):
        self.objects: dict[tuple[str, str], bytes] = {}
        self.puts: list[dict] = []

    def get_object(self, Bucket, Key, ExpectedBucketOwner):  # noqa: N803 - boto3 argument names
        if ExpectedBucketOwner != ACCOUNT:
            raise AwsError("AccessDenied")
        if (Bucket, Key) not in self.objects:
            raise AwsError("NoSuchKey")
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def put_object(self, Bucket, Key, Body, ContentType, ChecksumAlgorithm, IfNoneMatch, ExpectedBucketOwner):  # noqa: N803
        assert ExpectedBucketOwner == ACCOUNT and ChecksumAlgorithm == "SHA256" and IfNoneMatch == "*"
        self.puts.append({"Bucket": Bucket, "Key": Key})
        if (Bucket, Key) in self.objects:
            raise AwsError("PreconditionFailed")
        self.objects[(Bucket, Key)] = Body

    def keys(self, bucket: str, prefix: str = "") -> list[str]:
        return sorted(k for b, k in self.objects if b == bucket and k.startswith(prefix))


_SET = re.compile(r"([#\w]+) = (if_not_exists\((\w+), (:\w+)\)|:\w+)")


class FakeDynamo:
    def __init__(self):
        self.items: dict[str, dict] = {}

    def put_item(self, TableName, Item, ConditionExpression=None):  # noqa: N803
        assert TableName == TABLE
        pid = Item["proposal_id"]["S"]
        if ConditionExpression == "attribute_not_exists(proposal_id)" and pid in self.items:
            raise AwsError("ConditionalCheckFailedException")
        self.items[pid] = dict(Item)

    def update_item(self, TableName, Key, UpdateExpression, ConditionExpression=None, ExpressionAttributeNames=None, ExpressionAttributeValues=None):  # noqa: N803
        assert TableName == TABLE
        names = ExpressionAttributeNames or {}
        values = ExpressionAttributeValues or {}
        pid = Key["proposal_id"]["S"]
        item = self.items.get(pid)
        if ConditionExpression == "#s = :received":
            if item is None or item.get("status") != values[":received"]:
                raise AwsError("ConditionalCheckFailedException")
        elif ConditionExpression == "attribute_exists(proposal_id)":
            if item is None:
                raise AwsError("ConditionalCheckFailedException")
        elif ConditionExpression is not None:
            raise AssertionError(f"unknown condition {ConditionExpression}")
        item = item if item is not None else {"proposal_id": {"S": pid}}
        set_part, _, remove_part = UpdateExpression.partition(" REMOVE ")
        for name, value, nested_attr, nested_value in _SET.findall(set_part.removeprefix("SET ")):
            attr = names.get(name, name)
            if nested_attr:
                item.setdefault(attr, values[nested_value])
            else:
                item[attr] = values[value]
        for attr in filter(None, (a.strip() for a in remove_part.split(","))):
            item.pop(names.get(attr, attr), None)
        self.items[pid] = item

    def get_item(self, TableName, Key, ConsistentRead=False):  # noqa: N803
        item = self.items.get(Key["proposal_id"]["S"])
        return {"Item": dict(item)} if item else {}

    def scan(self, TableName, FilterExpression, ProjectionExpression, ExpressionAttributeNames, ExpressionAttributeValues, ExclusiveStartKey=None):  # noqa: N803
        wanted = ExpressionAttributeValues[":w"]
        shown = {"proposal_id", "origin", "status", "waiting_since", "record"}
        return {"Items": [{k: v for k, v in i.items() if k in shown} for i in self.items.values() if i.get("status") == wanted]}


class FakeSSM:
    def __init__(self, value: str | None = "true", error: str | None = None):
        self.value, self.error = value, error

    def get_parameter(self, Name):  # noqa: N803
        assert Name == "/rl/agent/enabled"
        if self.error:
            raise AwsError(self.error)
        if self.value is None:
            raise AwsError("ParameterNotFound")
        return {"Parameter": {"Value": self.value}}


class FakeEC2:
    def __init__(self, ids: list[str], error: str | None = None):
        self.ids, self.error = ids, error

    def get_paginator(self, name):
        assert name == "describe_instances"
        return self

    def paginate(self, Filters):  # noqa: N803
        assert {"Name": "tag:Project", "Values": ["project44"]} in Filters
        assert {"Name": "instance-state-name", "Values": ["running"]} in Filters
        if self.error:
            raise AwsError(self.error)
        return [{"Reservations": [{"Instances": [{"InstanceId": i}]} for i in self.ids]}]


class FakeSFN:
    def __init__(self, error: str | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.error = error

    def send_task_success(self, taskToken, output):  # noqa: N803
        self.calls.append(("success", {"taskToken": taskToken, "output": output}))
        if self.error:
            raise AwsError(self.error)

    def send_task_failure(self, taskToken, error, cause):  # noqa: N803
        self.calls.append(("failure", {"taskToken": taskToken, "error": error, "cause": cause}))
        if self.error:
            raise AwsError(self.error)


class FakeSNS:
    def __init__(self, error: str | None = None):
        self.published: list[dict] = []
        self.error = error

    def publish(self, **kwargs):
        if self.error:
            raise AwsError(self.error)
        self.published.append(kwargs)
        return {"MessageId": "m-1"}
