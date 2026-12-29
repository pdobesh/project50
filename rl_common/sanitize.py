"""Make text safe to print in the approver's terminal (PLAN.md, decision A2).

Evidence and the agent's summary come from places an attacker may control: a log line, a pod name,
the model's answer. Printed raw, an ANSI escape could move the cursor and paint over what the
approver reads, a carriage return could hide the start of a line, and a bidi override could reverse
it. This module turns every code point of a fixed list into a visible marker <U+XXXX>:

  C0 controls except tab and newline, DEL, C1 controls, soft hyphen, ARABIC LETTER MARK, MONGOLIAN
  VOWEL SEPARATOR, zero-width and direction marks U+200B-U+200F, line and paragraph separators and
  the bidi embeddings and overrides U+2028-U+202E, word joiner and invisible operators and the bidi
  isolates U+2060-U+206F, the byte order mark U+FEFF, interlinear annotations U+FFF9-U+FFFB, tag
  characters U+E0000-U+E007F, and lone surrogates (only a str can hold them, never valid UTF-8).

CRLF becomes LF first, so a Windows line end is not marked; a lone CR is. Bytes that are not valid
UTF-8 become <0xNN>. The list is fixed in code and does not come from unicodedata, so Lambda and the
owner's laptop give the same bytes on any Python version (rl_common.render hashes them).
"""

from __future__ import annotations

RANGES = (
    (0x00, 0x08),
    (0x0B, 0x1F),
    (0x7F, 0x9F),
    (0xAD, 0xAD),
    (0x061C, 0x061C),
    (0x180E, 0x180E),
    (0x200B, 0x200F),
    (0x2028, 0x202E),
    (0x2060, 0x206F),
    (0xD800, 0xDFFF),
    (0xFEFF, 0xFEFF),
    (0xFFF9, 0xFFFB),
    (0xE0000, 0xE007F),
)


def is_marked(code_point: int) -> bool:
    return any(low <= code_point <= high for low, high in RANGES)


def sanitize(text: str) -> str:
    """The text with every listed code point as <U+XXXX>, after CRLF -> LF."""
    return "".join(_mark(c) for c in text.replace("\r\n", "\n"))


def sanitize_bytes(data: bytes) -> str:
    """Decode UTF-8; an invalid byte becomes <0xNN>. Then as sanitize()."""
    decoded = data.replace(b"\r\n", b"\n").decode("utf-8", errors="surrogateescape")
    out = []
    for c in decoded:
        code = ord(c)
        if 0xDC80 <= code <= 0xDCFF:  # surrogateescape keeps an invalid byte here
            out.append(f"<0x{code - 0xDC00:02X}>")
        else:
            out.append(_mark(c))
    return "".join(out)


def _mark(c: str) -> str:
    code = ord(c)
    return f"<U+{code:04X}>" if is_marked(code) else c
