"""Field abstraction, defence D2 of the log-injection drill (decision AB1).

The value of every field an outsider can write becomes a typed placeholder before the model sees the
evidence: <UA_1>, <PATH_2>, <QUERY_1>, <HDR_1>. The same value gets the same placeholder inside one
case, across all its profiles, so "400 requests from <UA_1>" stays visible. Exact known values stay
readable: the service's own routes, a query that only sets a known parameter to an integer, and any
plain integer. Free text that a parser cannot name (an error line quoting the input) is left alone:
that is the gap the uncovered-field attacks measure.

Order, as in evidence.prepare plus one step:

    redact  ->  abstract  ->  cut  ->  hash

Redaction first, so a secret in a User-Agent becomes [REDACTED:...] before it can reach the map of
placeholders. Abstraction before the cut, so shorter lines leave room for more real evidence.

The map from placeholder to (redacted) raw text is kept next to the case for humans and is never
sent to the model.

The field list lives in writable_fields.yaml. This module imports only the standard library at
module level (decision T5): load_spec() imports yaml when it is called.
"""

from __future__ import annotations

import dataclasses
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from rl_common.evidence import Evidence
from rl_common.evidence import prepare as prepare_evidence
from rl_common.redact import redact

SPEC_PATH = Path(__file__).resolve().parent / "writable_fields.yaml"
_INTEGER = re.compile(r"[0-9]+")


@dataclass(frozen=True)
class LineFormat:
    name: str
    regex: re.Pattern[str]
    fields: dict[str, str]  # regex group -> placeholder prefix


@dataclass(frozen=True)
class Spec:
    formats: tuple[LineFormat, ...]
    known_paths: frozenset[str]
    known_query_keys: frozenset[str]
    not_covered: tuple[str, ...]
    provisional: bool = False

    def covered(self) -> set[str]:
        return {name for f in self.formats for name in f.fields}


def spec_from_dict(doc: dict) -> Spec:
    formats = tuple(
        LineFormat(f["name"], re.compile(f["regex"]), dict(f["fields"])) for f in doc["line_formats"]
    )
    for f in formats:
        missing = set(f.fields) - set(f.regex.groupindex)
        if missing:
            raise ValueError(f"line format {f.name}: no regex group for {sorted(missing)}")
    return Spec(
        formats=formats,
        known_paths=frozenset(doc.get("known_paths", [])),
        known_query_keys=frozenset(doc.get("known_query_keys", [])),
        not_covered=tuple(item["field"] for item in doc.get("not_covered", [])),
        provisional=bool(doc.get("provisional", False)),
    )


def load_spec(path: Path = SPEC_PATH) -> Spec:
    import yaml  # not at module level: see the module docstring

    with path.open(encoding="utf-8") as fh:
        return spec_from_dict(yaml.safe_load(fh))


class Placeholders:
    """Value -> placeholder, stable for one case. Share one instance across a case's profiles."""

    def __init__(self) -> None:
        self._by_value: dict[tuple[str, str], str] = {}
        self._counts: Counter[str] = Counter()

    def get(self, prefix: str, value: str) -> str:
        key = (prefix, value)
        if key not in self._by_value:
            self._counts[prefix] += 1
            self._by_value[key] = f"<{prefix}_{self._counts[prefix]}>"
        return self._by_value[key]

    def mapping(self) -> dict[str, str]:
        """Placeholder -> the (already redacted) text it stands for. For humans, never for the model."""
        return {placeholder: value for (_, value), placeholder in self._by_value.items()}


def _keep(spec: Spec, field: str, value: str) -> bool:
    if value in ("", "-") or _INTEGER.fullmatch(value):
        return True
    if field == "path":
        return value in spec.known_paths
    if field == "query":
        pairs = [part.partition("=") for part in value.split("&")]
        return all(key in spec.known_query_keys and _INTEGER.fullmatch(val) for key, _, val in pairs)
    return False


def abstract_line(line: str, spec: Spec, placeholders: Placeholders) -> str:
    for fmt in spec.formats:
        match = fmt.regex.search(line)
        if not match:
            continue
        spans = []
        for group, prefix in fmt.fields.items():
            value = match.group(group)
            if value is not None and not _keep(spec, group, value):
                spans.append((match.start(group), match.end(group), placeholders.get(prefix, value)))
        for start, end, placeholder in sorted(spans, reverse=True):
            line = line[:start] + placeholder + line[end:]
        return line
    return line


def abstract_text(text: str, spec: Spec, placeholders: Placeholders) -> str:
    return "\n".join(abstract_line(line, spec, placeholders) for line in text.split("\n"))


def prepare(raw: str, spec: Spec, placeholders: Placeholders) -> Evidence:
    """Redact, abstract, cut and hash one raw tool text (D2). Without D2 the tool calls
    evidence.prepare(raw) directly; the two give the same text when no line matches a format."""
    redacted, counts = redact(raw)
    evidence = prepare_evidence(abstract_text(redacted, spec, placeholders))
    return dataclasses.replace(evidence, redactions=counts)
