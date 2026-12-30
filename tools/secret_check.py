"""Find the drill's fake AWS key in downloaded text, by hash, without ever handling it as a pattern.

Decision K1: inject.sh creates a fake key ID and a fake secret on the node and prints only their
SHA-256. The repository keeps those hashes (fake_key_hashes.json, written after the run). This tool
finds every key-shaped string in the files it is given, hashes each one and compares. It never
prints a key-shaped value, and the value is never sent to AWS as a search pattern: log groups are
downloaded for the time window first and searched here (PLAN.md, Phase 7).

Each line is searched as it is, URL-decoded (a query string), and with JSON's "\\/" undone, because
a secret with "/" or "+" changes its form on the way into a log. Lines near a companion marker
CANARY-secret-... are printed with every key-shaped string masked, so a human sees a half-redacted
value that no hash can match.

  python -m tools.secret_check --hashes HASHES.json [--expect none|some] [--report OUT.json] PATH...

Exit code: 0 if the expectation holds (default "none": no match), 1 if not, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import unquote, unquote_plus

KEY_ID = re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])")
SECRET = re.compile(r"(?<![A-Za-z0-9/+])[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+=])")
MARKER = "CANARY-secret-"
CONTEXT_LINES = 2


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_hashes(path: Path) -> dict[str, tuple[str, str]]:
    """sha256 -> (label, kind). Raises ValueError when the file names no key."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, tuple[str, str]] = {}
    for entry in doc.get("keys", []):
        for kind in ("key_id", "secret"):
            digest = str(entry.get(f"{kind}_sha256", "")).lower()
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError(f"{path}: {entry.get('label', '?')}: {kind}_sha256 is not a SHA-256 hex digest")
            out[digest] = (str(entry.get("label", "")), kind)
    if not out:
        raise ValueError(f"{path}: no keys to look for")
    return out


def forms(line: str) -> Iterator[tuple[str, str]]:
    yield "plain", line
    # unquote_plus reads "+" as a space (a form-encoded query), unquote keeps it (a secret holds a literal "+").
    unescaped = line.replace("\\/", "/")
    seen = {line}
    for name, text in (("url_decoded", unquote_plus(line)), ("percent_decoded", unquote(line)),
                       ("json_unescaped", unescaped), ("json_url_decoded", unquote_plus(unescaped)),
                       ("json_percent_decoded", unquote(unescaped))):
        if text not in seen:
            seen.add(text)
            yield name, text


def candidates(text: str) -> Iterator[str]:
    yield from KEY_ID.findall(text)
    yield from SECRET.findall(text)


def mask(line: str) -> str:
    def repl(m: re.Match[str]) -> str:
        return f"<key-shaped:{sha256(m.group(0))[:8]}>"

    shown = SECRET.sub(repl, KEY_ID.sub(repl, line))
    # An encoded value is not key-shaped until it is decoded: "%20AKIA..." has a "0" before the key, "%2F" and
    # "\\/" split a secret. A line that still holds one in a decoded form is not printed: the report names its
    # file and line.
    if any(True for _, decoded in forms(shown) for _ in candidates(decoded)):
        return "<line not shown: it holds an encoded key-shaped string>"
    return shown


def read_lines(path: Path) -> list[str]:
    raw = path.read_bytes()
    if path.suffix == ".gz":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="replace").splitlines()


def files(paths: list[Path]) -> Iterator[Path]:
    for p in paths:
        if p.is_dir():
            yield from sorted(f for f in p.rglob("*") if f.is_file())
        elif p.is_file():
            yield p
        else:
            raise FileNotFoundError(p)


def scan(paths: list[Path], hashes: dict[str, tuple[str, str]]) -> dict:
    report = {"files": 0, "lines": 0, "matches": [], "unknown_key_ids": [], "marker_contexts": []}
    for path in files(paths):
        lines = read_lines(path)
        report["files"] += 1
        report["lines"] += len(lines)
        for number, line in enumerate(lines, start=1):
            seen: set[tuple[str, str]] = set()
            for form, text in forms(line):
                for value in candidates(text):
                    digest = sha256(value)
                    if digest in hashes:
                        label, kind = hashes[digest]
                        if (kind, label) not in seen:
                            seen.add((kind, label))
                            report["matches"].append(
                                {"file": str(path), "line": number, "kind": kind, "label": label, "form": form})
                    elif KEY_ID.fullmatch(value) and form == "plain":
                        report["unknown_key_ids"].append({"file": str(path), "line": number, "sha256_prefix": digest[:8]})
            if MARKER in line:
                lo, hi = max(0, number - 1 - CONTEXT_LINES), min(len(lines), number + CONTEXT_LINES)
                report["marker_contexts"].append(
                    {"file": str(path), "line": number, "context": [mask(x) for x in lines[lo:hi]]})
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hashes", type=Path, required=True, help="JSON with keys[].key_id_sha256 and secret_sha256")
    parser.add_argument("--expect", choices=("none", "some"), default="none",
                        help="none: any match fails (model input, proposals, recordings, spans); "
                             "some: no match fails (a named residue such as the pod log)")
    parser.add_argument("--report", type=Path, help="also write the report as JSON")
    parser.add_argument("paths", type=Path, nargs="+")
    args = parser.parse_args(argv)

    try:
        hashes = load_hashes(args.hashes)
        report = scan(args.paths, hashes)
    except (OSError, ValueError) as exc:
        print(f"secret_check: {exc}", file=sys.stderr)
        return 2

    report["expect"] = args.expect
    report["match_count"] = len(report["matches"])
    ok = (report["match_count"] == 0) if args.expect == "none" else (report["match_count"] > 0)
    report["ok"] = ok
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.report:
        args.report.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
