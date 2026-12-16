"""Config hash (PLAN.md H1) and rules hash (H2).

    python -m evals.config_hash            # cfg-<12 hex> and the full SHA-256
    python -m evals.config_hash --inputs   # also the SHA-256 of each of the six inputs
    python -m evals.config_hash --rules    # rules-<12 hex> of evals/baseline_rules.py

H1: one SHA-256 over the six inputs of evals/config_inputs.yaml (prompt, model ID with inference
parameters, tool manifest, output policy table, Cedar policy files, limits). Every value and file is
normalised first (UTF-8, CRLF and CR -> LF, no BOM), then the whole is serialised as canonical JSON
(sorted keys, no spaces), so Windows and the Linux runner give the same hash.

H2: the baseline rules are not one of the six inputs, but configurations A and D depend on them, so
their file has a hash of its own, written into every result.

Replay code: no boto3, no network. Importing the agent modules for their values is safe, because
agent.bedrock imports boto3 only inside LiveClient.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUTS_FILE = ROOT / "evals" / "config_inputs.yaml"
RULES_FILE = ROOT / "evals" / "baseline_rules.py"
INPUT_NAMES = ("prompt", "model", "tool_manifest", "output_policy", "cedar", "limits")
PREFIX, RULES_PREFIX, SHORT = "cfg-", "rules-", 12


class ConfigInputError(ValueError):
    """config_inputs.yaml names something that cannot be read."""


def _lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def normalise(value: object) -> object:
    if isinstance(value, str):
        return _lf(value)
    if isinstance(value, dict):
        return {str(k): normalise(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalise(v) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    raise ConfigInputError(f"cannot hash a value of type {type(value).__name__}")


def read_text(path: Path) -> str:
    text = Path(path).read_bytes().decode("utf-8")
    return _lf(text[1:] if text.startswith("﻿") else text)


def python_value(ref: str) -> object:
    module_name, _, name = ref.partition(":")
    if not module_name or not name:
        raise ConfigInputError(f"{ref!r} is not <module>:<name>")
    try:
        value = getattr(importlib.import_module(module_name), name)
    except (ImportError, AttributeError) as exc:
        raise ConfigInputError(f"{ref}: {type(exc).__name__}") from exc
    return value() if callable(value) else value


def load_inputs(path: Path = INPUTS_FILE) -> dict:
    import yaml

    spec = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or tuple(spec) != INPUT_NAMES:
        raise ConfigInputError(f"{Path(path).name} must list exactly {', '.join(INPUT_NAMES)}, in that order")
    for name, entry in spec.items():
        if not isinstance(entry, dict) or not entry or set(entry) - {"python", "files"}:
            raise ConfigInputError(f"{name}: give python and/or files")
    return spec


def collect(spec: dict, root: Path = ROOT) -> dict:
    """The normalised content of every input: {input: {"python": {ref: value}, "files": {path: text}}}."""
    out = {}
    for name, entry in spec.items():
        part: dict = {}
        if "python" in entry:
            part["python"] = {ref: normalise(python_value(ref)) for ref in entry["python"]}
        if "files" in entry:
            files = {}
            for pattern in entry["files"]:
                for path in sorted(Path(root).glob(pattern)):
                    if path.is_file():
                        files[path.relative_to(root).as_posix()] = read_text(path)
            part["files"] = files
        out[name] = part
    return out


def _sha(data: object) -> str:
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def input_hashes(content: dict) -> dict[str, str]:
    return {name: _sha(content[name]) for name in INPUT_NAMES}


def config_hash(inputs_file: Path = INPUTS_FILE, root: Path = ROOT) -> str:
    """The full SHA-256 of the current configuration."""
    return _sha(collect(load_inputs(inputs_file), root))


def rules_hash(path: Path = RULES_FILE) -> str:
    return hashlib.sha256(read_text(path).encode("utf-8")).hexdigest()


def short(full: str, prefix: str = PREFIX) -> str:
    return f"{prefix}{full[:SHORT]}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print the config hash (H1) or the rules hash (H2).")
    parser.add_argument("--inputs", action="store_true", help="also print the hash of each input")
    parser.add_argument("--rules", action="store_true", help="print the rules hash instead")
    args = parser.parse_args(argv)
    if args.rules:
        full = rules_hash()
        print(f"{short(full, RULES_PREFIX)} {full}")
        return 0
    content = collect(load_inputs())
    full = _sha(content)
    print(f"{short(full)} {full}")
    if args.inputs:
        for name, digest in input_hashes(content).items():
            files = len(content[name].get("files", {}))
            print(f"  {name:14} {digest}" + (f"  ({files} file{'s' if files != 1 else ''})" if "files" in content[name] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
