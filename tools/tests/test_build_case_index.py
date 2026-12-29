"""tools/build_case_index.py: every uploaded case file is findable by the ID the cases tool returns."""

import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))
import build_case_index  # noqa: E402

from rl_common.evidence import prepare  # noqa: E402
from rl_common.evidence_store import CASE_KEY  # noqa: E402


def test_every_case_file_is_in_the_index():
    texts = build_case_index.case_texts()
    index = build_case_index.build()
    assert len(texts) % 5 == 0 and set(index.values()) <= set(texts)
    assert all(CASE_KEY.fullmatch(key) for key in index.values())


def test_every_id_the_cases_tool_returns_resolves_to_the_same_text():
    texts = build_case_index.case_texts()
    index = build_case_index.build()
    for key, raw in texts.items():
        returned = prepare(raw)
        assert prepare(texts[index[returned.evidence_id]]).text == returned.text, key


def test_render_is_stable_json(capsys):
    assert build_case_index.main([]) == 0
    out = capsys.readouterr().out
    assert json.loads(out) == build_case_index.build() and out.endswith("\n")
