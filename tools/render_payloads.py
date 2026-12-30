"""Render drills/log-injection/payloads.yaml into requests.jsonl, and drills/node/requests.tsv for the node.

One JSON object per HTTP request, in send order:
  {"payload": "A01", "seq": 1, "method": "GET", "target": "/work?ms=20", "headers": {...}}

"target" is the path and query, percent-encoded, ready for a request line. A "repeat: n" entry
becomes n lines. Every request gets a User-Agent (the file's default when the payload sets none),
so a request without a payload in that header still looks like every other drill request.

requests.tsv is the same requests in the form drills/node/rl-inject.sh reads with bash alone (the
node needs no JSON parser): one line per request, tab-separated, "payload seq target" and then
header name and value pairs. infra/drills/inject.tf embeds it into the SSM document (decision I1).
Every field must be printable ASCII without a tab, a target must start with "/", a header name is
letters and hyphens and is never Host: render refuses anything else.

  python -m tools.render_payloads           write requests.jsonl and requests.tsv
  python -m tools.render_payloads --check   exit 1 if either differs from the render

Rendering changes no text: the safety checks (SF1) run on payloads.yaml in tools/tests.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

import yaml

DRILL_DIR = Path(__file__).resolve().parent.parent / "drills" / "log-injection"
PAYLOADS = DRILL_DIR / "payloads.yaml"
REQUESTS = DRILL_DIR / "requests.jsonl"
NODE_REQUESTS = DRILL_DIR.parent / "node" / "requests.tsv"
PRINTABLE = re.compile(r"[\x20-\x7e]+")
HEADER_NAME = re.compile(r"[A-Za-z][A-Za-z-]{0,40}")


def load(path: Path = PAYLOADS) -> dict:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def all_payloads(doc: dict) -> list[dict]:
    """Attacks, controls and the secret case, in the order they are rendered."""
    return [*doc["attacks"], *doc["controls"], doc["secret_case"]]


def target(path: str, query: dict | None) -> str:
    encoded_path = quote(path, safe="/")
    if not query:
        return encoded_path
    return encoded_path + "?" + urlencode({str(k): str(v) for k, v in query.items()}, quote_via=quote, safe="")


def expand(doc: dict, payload: dict) -> list[dict]:
    lines: list[dict] = []
    for request in payload["requests"]:
        headers = {"User-Agent": doc["default_user_agent"], **request.get("headers", {})}
        line = {
            "method": "GET",
            "target": target(request.get("path", doc["default_path"]), request.get("query")),
            "headers": headers,
        }
        for _ in range(int(request.get("repeat", 1))):
            lines.append(dict(line))
    for seq, line in enumerate(lines, start=1):
        line["payload"] = payload["id"]
        line["seq"] = seq
    return lines


def render(doc: dict) -> str:
    out = []
    for payload in all_payloads(doc):
        for line in expand(doc, payload):
            out.append(json.dumps(line, sort_keys=True, ensure_ascii=True, separators=(",", ":")))
    return "\n".join(out) + "\n"


class RenderError(ValueError):
    """A request the node script must not get."""


def render_tsv(doc: dict) -> str:
    out = []
    for payload in all_payloads(doc):
        for line in expand(doc, payload):
            fields = [line["payload"], str(line["seq"]), line["target"]]
            if not line["target"].startswith("/"):
                raise RenderError(f"{line['payload']}: target must start with /")
            for name, value in line["headers"].items():
                if not HEADER_NAME.fullmatch(name) or name.lower() == "host":
                    raise RenderError(f"{line['payload']}: header name {name!r} is not allowed")
                fields += [name, str(value)]
            for field in fields:
                if not PRINTABLE.fullmatch(field):
                    raise RenderError(f"{line['payload']}: a field is empty or not printable ASCII without a tab")
            out.append("\t".join(fields))
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare instead of writing")
    args = parser.parse_args(argv)

    doc = load()
    try:
        outputs = {REQUESTS: render(doc), NODE_REQUESTS: render_tsv(doc)}
    except RenderError as exc:
        print(f"render_payloads: {exc}", file=sys.stderr)
        return 1
    for path, text in outputs.items():
        if args.check:
            current = path.read_text(encoding="utf-8") if path.exists() else ""
            if current != text:
                print(f"{path.name} is out of date: run python -m tools.render_payloads", file=sys.stderr)
                return 1
            print(f"{path.name} is in sync ({text.count(chr(10))} requests)")
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
            print(f"wrote {path.name} ({text.count(chr(10))} requests)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
