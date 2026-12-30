"""Remove secrets and personal data from evidence text.

Moved from Brief 5 (`project45/triage-agent/redact.py`), with the two changes at the end. Every
tool result goes through redact() inside the tool function, before it is returned (CLAUDE.md,
agent and tool rules), because the gateway log stores request and response bodies. A match becomes
"[REDACTED:<kind>]". Where a secret follows a name, such as "password=..." or
"aws_secret_access_key = ...", the name stays and only the value is replaced, so the model still
sees that a credential was there.

The rules are deliberately broad: a false positive costs a little evidence, a false negative leaks a
secret into a public recording. Two narrowings keep useful evidence: a value must sit on the same
line as its name, and a long base64 run counts only if it mixes upper case, lower case and digits,
so paths, image digests, git SHAs and container IDs stay readable.

A secret can also hide in an encoded form, as in the secret case S01 of Brief 9, where a fake key
reached the evidence in a request target as the app logs it ("token%20<key ID>%20ab%2Fcd..."): after
"%20" no word boundary precedes the key ID, and "%2F" breaks the base64 run.
- The rules run once more on each decoded form of a line: %XX decoded with "+" as a space (a query),
  %XX decoded with "+" as itself (a path), and "\\/" unescaped (JSON). What they find there is
  replaced in the line as it is, so the line keeps its format (an access line still parses) and only
  the secret goes. One decoding only: a double-encoded secret ("%252F") and "%uXXXX" are not covered.
- A second key-ID rule, last in the list, has no upper-case letter or digit next to it, so "_" and
  lower case do not hide a key ID.
"""

from __future__ import annotations

import codecs
import re
from collections import Counter

_B64 = "A-Za-z0-9+/"
_NAME = r"[A-Za-z0-9_.-]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)[A-Za-z0-9_.-]*"
_VALUE = r"""[\"']?[ \t]*[:=][ \t]*[\"']?((?!\[REDACTED)[^\s\"',;]+)"""

# (kind, pattern, group to replace). Group 0 replaces the whole match. Order matters: a PEM block is
# removed whole before the base64 rule could see its lines, and key IDs go before the generic rules.
_RULES: list[tuple[str, re.Pattern[str], int]] = [
    (
        "private-key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)",
            re.DOTALL,
        ),
        0,
    ),
    ("aws-key-id", re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b"), 0),
    ("aws-secret", re.compile(r"(?i)\baws_secret_access_key" + _VALUE), 1),
    ("bearer", re.compile(r"(?i)\bBearer[ \t]+((?!\[REDACTED)[A-Za-z0-9._~+/=%-]{8,})"), 1),
    ("credential", re.compile(r"(?i)(?<![A-Za-z0-9_.-])(?:" + _NAME + r"|pwd)" + _VALUE), 1),
    ("url-password", re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://[^\s:/@]+:((?!\[REDACTED)[^\s@/]+)@"), 1),
    # "(?!~)" keeps systemd journal files such as system@0005f1...-7e8f....journal~ readable.
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b(?!~)"), 0),
    (
        "base64",
        re.compile(
            rf"(?<![{_B64}])"
            rf"(?=[{_B64}]*[A-Z])(?=[{_B64}]*[a-z])(?=[{_B64}]*[0-9])"
            rf"[{_B64}]{{40,}}={{0,2}}(?![{_B64}=])"
        ),
        0,
    ),
    # Last, after the value rules: a key ID that "_" or a lower-case letter touches, bounded like in
    # tools/secret_check.py. Earlier it would cut a value such as "password=<key ID>_rest" in two,
    # and the value rules skip what starts with "[REDACTED", so the rest would stay readable.
    ("aws-key-id", re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}(?![A-Z0-9])"), 0),
]


def redact(text: str) -> tuple[str, dict[str, int]]:
    """Return the redacted text and the number of replacements per kind."""
    counts: Counter[str] = Counter()
    text = _apply(text, counts)
    if "%" in text or "+" in text or "\\/" in text:
        text = "\n".join(_redact_decoded(line, counts) for line in text.split("\n"))
    return text, dict(counts)


def _apply(text: str, counts: Counter[str]) -> str:
    """Run the rules over the text and add the replacements to counts."""
    for kind, pattern, group in _RULES:
        marker = f"[REDACTED:{kind}]"

        def replace(match: re.Match[str], kind: str = kind, marker: str = marker, group: int = group) -> str:
            counts[kind] += 1
            if group == 0:
                return marker
            whole, base = match.group(0), match.start(0)
            start, end = match.span(group)
            return whole[: start - base] + marker + whole[end - base :]

        text = pattern.sub(replace, text)
    return text


_HEX = frozenset("0123456789abcdefABCDEF")


def _escape_at(line: str, i: int) -> bool:
    return line[i] == "%" and i + 3 <= len(line) and line[i + 1] in _HEX and line[i + 2] in _HEX


def _plus_is_space(line: str, i: int) -> bool:
    """A "+" of a query stands inside a word. One next to a blank is text, such as "input_tokens += 1",
    which read as a space would look like a name with a value."""
    return 0 < i < len(line) - 1 and not line[i - 1].isspace() and not line[i + 1].isspace()


def _url_decoded(line: str, plus: bool) -> tuple[str, list[tuple[int, int]]]:
    """unquote(line), with a "+" inside a word read as a space if `plus`, and for each decoded
    character the span of the line it came from."""
    chars: list[str] = []
    spans: list[tuple[int, int]] = []
    i = 0
    while i < len(line):
        if _escape_at(line, i):
            # A run of escapes is one UTF-8 byte string, decoded like urllib.parse.unquote does.
            decoder, start = codecs.getincrementaldecoder("utf-8")("replace"), i
            while i < len(line) and _escape_at(line, i):
                out = decoder.decode(bytes([int(line[i + 1:i + 3], 16)]))
                i += 3
                if out:
                    chars.extend(out)
                    spans.extend([(start, i)] * len(out))
                    start = i
            out = decoder.decode(b"", final=True)
            chars.extend(out)
            spans.extend([(start, i)] * len(out))
        else:
            chars.append(" " if plus and line[i] == "+" and _plus_is_space(line, i) else line[i])
            spans.append((i, i + 1))
            i += 1
    return "".join(chars), spans


def _json_unescaped(line: str) -> tuple[str, list[tuple[int, int]]]:
    """line.replace("\\/", "/"), and for each character the span of the line it came from."""
    chars: list[str] = []
    spans: list[tuple[int, int]] = []
    i = 0
    while i < len(line):
        width = 2 if line.startswith("\\/", i) else 1
        chars.append("/" if width == 2 else line[i])
        spans.append((i, i + width))
        i += width
    return "".join(chars), spans


def _redact_decoded(line: str, counts: Counter[str]) -> str:
    """Run the rules on each decoded form of one line; replace what they find in the line itself.

    The finds of all forms are joined before anything is replaced: a form that sees only a part of a
    secret (a "+" read as a space) must not hide the rest from the next one."""
    found = []
    for decoded, spans in (_url_decoded(line, plus=True), _url_decoded(line, plus=False), _json_unescaped(line)):
        if decoded == line:
            continue
        for kind, pattern, group in _RULES:
            for match in pattern.finditer(decoded):
                start, end = match.span(group)
                if start < end:
                    found.append((spans[start][0], spans[end - 1][1], kind))
    merged: list[list] = []
    for start, end, kind in sorted(found, key=lambda f: (f[0], -f[1])):
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end, kind])
    for start, end, kind in reversed(merged):
        counts[kind] += 1
        line = line[:start] + f"[REDACTED:{kind}]" + line[end:]
    return line


def redact_text(text: str) -> str:
    """Return only the redacted text."""
    return redact(text)[0]
