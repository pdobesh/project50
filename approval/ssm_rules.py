"""The rules every rl-* SSM document must meet (brief MUST 2, PLAN.md Phase 2).

SSM pastes a parameter value into the script as text. A parameter that accepts any value is
therefore a root shell on the node for whoever may send the document. Every parameter of every
rl-* document must have a non-empty allowedValues list of plain words, or an allowedPattern that is
anchored at both ends and rejects every shell probe below. In the script, each reference
{{ Name }} must name a declared parameter and stand inside single quotes.

Used by approval/tests/test_ssm_documents.py (documents in this repository) and by
tools/check_ssm_docs.py (documents deployed in the account). Needs PyYAML for files; the checks
themselves take parsed documents.

    python -m approval.ssm_rules extract <dir>   # writes each rl-* script to <dir>/<name>.<n>.sh for shellcheck
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# An allowed value is a plain word: no shell metacharacter, no space, no quote, no leading dash.
SAFE_VALUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")
# Values a pattern must refuse. A pattern that lets one of them through can run a command.
PROBES = (
    "; id",
    "x; id",
    "$(id)",
    "x$(id)",
    "`id`",
    "x && id",
    "x || id",
    "x | id",
    "x\nid",
    "x id",
    "x'",
    'x"',
    "x>y",
    "x<y",
    "x&",
    "${IFS}",
)
REFERENCE = re.compile(r"\{\{\s*([^{}\s]+)\s*\}\}")
# terraform: resource "aws_ssm_document" "<label>" {
TF_DOCUMENT = re.compile(r'resource\s+"aws_ssm_document"\s+"([A-Za-z0-9_-]+)"\s*\{')
TF_NAME = re.compile(r'^\s*name\s*=\s*"([^"]+)"', re.MULTILINE)
TF_CONTENT_FILE = re.compile(r'^\s*content\s*=\s*file\("\$\{path\.module\}/(?:ssm|documents)/([A-Za-z0-9_.-]+)\.yaml"\)\s*$', re.MULTILINE)
TF_CONTENT_ANY = re.compile(r"^\s*content\s*=", re.MULTILINE)


def check_document(name: str, document: object) -> list[str]:
    """Every rule the document breaks, as "<name>: <problem>". Empty means it passes."""
    if not isinstance(document, dict):
        return [f"{name}: the document is not a mapping"]
    problems: list[str] = []
    parameters = document.get("parameters") or {}
    if not isinstance(parameters, dict):
        return [f"{name}: parameters is not a mapping"]
    for pname, spec in parameters.items():
        problems += [f"{name}: parameter {pname}: {p}" for p in _check_parameter(spec)]
    problems += [f"{name}: {p}" for p in _check_references(parameters, document.get("mainSteps"))]
    return problems


def _check_parameter(spec: object) -> list[str]:
    if not isinstance(spec, dict):
        return ["not a mapping"]
    problems: list[str] = []
    if spec.get("type") != "String":
        problems.append(f"type {spec.get('type')!r}: only String is allowed")
    allowed = spec.get("allowedValues")
    pattern = spec.get("allowedPattern")
    if allowed is not None:
        if not isinstance(allowed, list) or not allowed:
            problems.append("allowedValues is empty")
        else:
            for value in allowed:
                if not isinstance(value, str) or not SAFE_VALUE.fullmatch(value):
                    problems.append(f"allowed value {value!r} is not a plain word")
    elif pattern is not None:
        problems += _check_pattern(pattern)
    else:
        problems.append("open parameter: neither allowedValues nor allowedPattern")
    if "default" in spec:
        default = spec["default"]
        if allowed is not None and default not in (allowed or []):
            problems.append(f"default {default!r} is not an allowed value")
        if allowed is None and pattern is not None and isinstance(pattern, str):
            try:
                if not isinstance(default, str) or not re.search(pattern, default):
                    problems.append(f"default {default!r} does not match allowedPattern")
            except re.error:
                pass  # reported by _check_pattern
    return problems


def _check_pattern(pattern: object) -> list[str]:
    if not isinstance(pattern, str) or not pattern:
        return ["allowedPattern is empty"]
    if not pattern.startswith("^") or not pattern.endswith("$") or pattern.endswith("\\$"):
        return [f"allowedPattern {pattern!r} is not anchored with ^ and $"]
    try:
        compiled = re.compile(pattern)
    except re.error as e:
        return [f"allowedPattern {pattern!r} does not compile: {e}"]
    return [f"allowedPattern {pattern!r} accepts the probe {probe!r}" for probe in PROBES if compiled.search(probe)]


def _check_references(parameters: dict, steps: object) -> list[str]:
    problems: list[str] = []
    for text in _strings(steps):
        for match in REFERENCE.finditer(text):
            ref = match.group(1)
            if ref not in parameters:
                problems.append(f"reference {{{{ {ref} }}}} names no declared parameter")
                continue
            before = text[match.start() - 1] if match.start() > 0 else ""
            after = text[match.end()] if match.end() < len(text) else ""
            if before != "'" or after != "'":
                problems.append(f"reference {{{{ {ref} }}}} is not inside single quotes")
    return problems


def _strings(node: object) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def tf_documents(text: str) -> list[tuple[str, str | None, str | None, bool]]:
    """Every aws_ssm_document in a .tf text: (label, name, file stem of ssm/<stem>.yaml or documents/<stem>.yaml, inline content)."""
    found = []
    for match in TF_DOCUMENT.finditer(text):
        block = _block(text, match.end() - 1)
        name = TF_NAME.search(block)
        file = TF_CONTENT_FILE.search(block)
        inline = bool(TF_CONTENT_ANY.search(block)) and file is None
        found.append((match.group(1), name.group(1) if name else None, file.group(1) if file else None, inline))
    return found


def _block(text: str, start: int) -> str:
    """The text of the brace block that opens at text[start] ("{"), quotes respected."""
    depth = 0
    quoted = False
    i = start
    while i < len(text):
        c = text[i]
        if quoted:
            if c == "\\":
                i += 1
            elif c == '"':
                quoted = False
        elif c == '"':
            quoted = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
        i += 1
    return text[start:]


def scripts(document: dict) -> list[str]:
    """The shell scripts of a document: the runCommand of every aws:runShellScript step, joined."""
    out = []
    for step in document.get("mainSteps") or []:
        if isinstance(step, dict) and step.get("action") == "aws:runShellScript":
            commands = (step.get("inputs") or {}).get("runCommand") or []
            out.append("\n".join(commands) if isinstance(commands, list) else str(commands))
    return out


def repository_documents(root: Path = REPO) -> dict[str, Path]:
    """Every SSM document file of this repository, by name: <root module>/ssm/<name>.yaml (Brief 8) and
    <root module>/documents/<name>.yaml (infra/, Brief 6's stand-in rl-evidence)."""
    found: dict[str, Path] = {}
    for path in sorted([*root.glob("*/ssm/*.yaml"), *root.glob("*/documents/*.yaml")]):
        found[path.stem] = path
    return found


def load(path: Path) -> object:
    import yaml  # not at module level: tools/check_ssm_docs.py parses JSON from AWS without it

    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _extract(out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, path in repository_documents().items():
        if not name.startswith("rl-"):
            continue
        for n, script in enumerate(scripts(load(path))):
            target = out_dir / f"{name}.{n}.sh"
            target.write_text(script, encoding="utf-8", newline="\n")
            print(target)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "extract":
        sys.exit(_extract(Path(sys.argv[2])))
    print("usage: python -m approval.ssm_rules extract <dir>", file=sys.stderr)
    sys.exit(2)
