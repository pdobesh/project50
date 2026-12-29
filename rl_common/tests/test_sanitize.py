"""rl_common.sanitize: a fixed list of code points becomes a visible marker (PLAN.md, decision A2)."""

import pytest

from rl_common.sanitize import RANGES, sanitize, sanitize_bytes


@pytest.mark.parametrize("code", sorted({c for low, high in RANGES for c in (low, high)}))
def test_every_range_end_is_marked(code):
    assert sanitize(f"a{chr(code)}b") == f"a<U+{code:04X}>b"


def test_tab_newline_and_ordinary_text_are_kept():
    text = "Příliš žluťoučký kůň\tÚpěl\n日本語 emoji 🙂 50% <x>"
    assert sanitize(text) == text


def test_crlf_becomes_lf_and_a_lone_cr_is_marked():
    assert sanitize("a\r\nb\rc") == "a\nb<U+000D>c"


def test_escape_sequences_lose_their_escape():
    assert sanitize("\x1b[2J\x1b]0;title\x07") == "<U+001B>[2J<U+001B>]0;title<U+0007>"


def test_bidi_and_invisible_characters_are_marked():
    assert sanitize("‮exe.txt⁦​﻿\U000e0041") == "<U+202E>exe.txt<U+2066><U+200B><U+FEFF><U+E0041>"


def test_invalid_utf8_bytes_become_byte_markers():
    assert sanitize_bytes(b"ok \xff\xfe end\r\n\x1b") == "ok <0xFF><0xFE> end\n<U+001B>"


def test_a_lone_surrogate_in_a_str_is_marked():
    assert sanitize("a\ud800b") == "a<U+D800>b"
    assert sanitize("a\ud800b").encode("utf-8")
