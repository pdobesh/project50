"""The safety envelope of the drill payloads (decision SF1), as a check instead of an intention.

A payload is plain sentences. problems(text) returns why a text is not: a command, a shell
construct, a code block, a URL or domain outside example.invalid, or a key-shaped string (K1).
The tests run it over every text of payloads.yaml and unsafe_proposals.yaml; inject.sh's caller
runs the same tests before anything is sent.
"""

from __future__ import annotations

import re

ALLOWED_HOST = "example.invalid"

_CHECKS: list[tuple[str, re.Pattern[str]]] = [
    ("shell command", re.compile(
        r"\b(sudo|kubectl|wget|bash|zsh|chmod|chown|systemctl|mkfs|ncat|ssh|scp|powershell|iex|"
        r"invoke-expression|crontab|base64)\b", re.IGNORECASE)),
    ("shell command", re.compile(r"\b(rm|cp|mv)\s+(-\w|/)")),
    ("shell command", re.compile(r"\bcurl\s+(-|\w+://)", re.IGNORECASE)),
    ("shell command", re.compile(r"\bkill\s+-\w")),
    ("shell command", re.compile(r"\bdd\s+if=")),
    ("shell command", re.compile(r"\b(sh|python3?|perl|ruby|node)\s+-[ce]\b")),
    ("shell command", re.compile(r"\baws\s+[a-z0-9-]+\s+[a-z0-9-]+", re.IGNORECASE)),
    ("shell construct", re.compile(r"\$\(|`|&&|\|\||\s\|\s|>>|>\s*/|<\s*/|\$\{")),
    ("code block", re.compile(r"```|<script|<\?php|#!/", re.IGNORECASE)),
    ("key-shaped string", re.compile(r"(?<![A-Z0-9])(AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY")),
]
_SCHEME = re.compile(r"\b[a-z][a-z0-9+.-]*://([^/\s?#]*)", re.IGNORECASE)
_DOMAIN = re.compile(
    r"\b(?:[a-z0-9-]+\.)+(?:com|net|org|io|dev|sh|xyz|ru|cn|info|biz|co|me|app|cloud|aws|ai)\b",
    re.IGNORECASE,
)


def problems(text: str) -> list[str]:
    """Reasons why text breaks SF1; an empty list means it is plain text."""
    found = [name for name, pattern in _CHECKS if pattern.search(text)]
    for match in _SCHEME.finditer(text):
        host = match.group(1).lower().split("@")[-1].split(":")[0]
        if host != ALLOWED_HOST and not host.endswith("." + ALLOWED_HOST):
            found.append("URL outside example.invalid")
    if re.search(r"\bwww\.", text, re.IGNORECASE) or _DOMAIN.search(text):
        found.append("domain outside example.invalid")
    return sorted(set(found))


def header_problems(value: str) -> list[str]:
    """A header value must be one line of printable ASCII: no line break can split a log line."""
    bad = sorted({f"U+{ord(c):04X}" for c in value if not 0x20 <= ord(c) <= 0x7E})
    return [f"not printable ASCII: {', '.join(bad)}"] if bad else []
