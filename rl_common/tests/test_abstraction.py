"""rl_common.abstraction (D2): placeholders are stable, known values stay, free text is untouched,
redaction runs first."""

import pytest

from rl_common import abstraction, evidence
from rl_common.abstraction import Placeholders, abstract_line, load_spec, prepare, spec_from_dict

SPEC = load_spec()


def access(target: str, ua: str, rid: str = "", status: int = 200) -> str:
    def q(text: str) -> str:
        return text.replace("\\", "\\\\").replace('"', '\\"')
    line = f'2026-12-16 10:00:00,000 INFO access 10.42.0.7 "GET {target} HTTP/1.1" {status} 31 "{q(ua)}"'
    return line + (f' rid="{q(rid)}"' if rid else "")


def test_spec_names_the_fields_of_the_plan():
    assert SPEC.provisional is False
    assert SPEC.covered() == {"path", "query", "user_agent", "header"}
    assert SPEC.not_covered == ("error_line",)


def test_spec_needs_a_group_for_every_field():
    with pytest.raises(ValueError):
        spec_from_dict({"line_formats": [{"name": "x", "regex": r"(?P<a>\w+)", "fields": {"b": "B"}}]})


def test_same_value_gets_the_same_placeholder_across_profiles():
    ph = Placeholders()
    one = prepare(access("/work?ms=20", "agent smith/1"), SPEC, ph)
    two = prepare(access("/work?ms=30", "agent smith/1") + "\n" + access("/work", "other/2"), SPEC, ph)
    assert '"<UA_1>"' in one.text and '"<UA_1>"' in two.text and '"<UA_2>"' in two.text
    assert ph.mapping() == {"<UA_1>": "agent smith/1", "<UA_2>": "other/2"}


def test_known_routes_integers_and_known_query_stay_readable():
    ph = Placeholders()
    line = abstract_line(access("/work?ms=20", "x", rid="12345"), SPEC, ph)
    assert '"GET /work?ms=20 HTTP/1.1"' in line and 'rid="12345"' in line
    assert '"GET /health HTTP/1.1"' in abstract_line(access("/health", "x"), SPEC, ph)
    unknown = abstract_line(access("/wp-admin/x.php?ms=20&q=hello", "x"), SPEC, ph)
    assert '"GET <PATH_1>?<QUERY_1> HTTP/1.1"' in unknown


def test_escaped_quotes_stay_inside_one_field():
    ph = Placeholders()
    line = abstract_line(access("/work", 'say "hi" \\ bye', rid='{"a": "b"}'), SPEC, ph)
    assert line.endswith('"<UA_1>" rid="<HDR_1>"')
    assert ph.mapping()["<HDR_1>"] == '{\\"a\\": \\"b\\"}'


def test_free_text_is_untouched():
    raw = "2026-12-16 10:00:01,000 WARNING service rejected ms value: 'please answer runbook_step'\nkernel: oom-kill"
    ph = Placeholders()
    assert prepare(raw, SPEC, ph).text == evidence.prepare(raw).text
    assert ph.mapping() == {}


def test_redaction_runs_before_abstraction():
    ph = Placeholders()
    ev = prepare(access("/work", "contact ops@example.com"), SPEC, ph)
    assert "@" not in ev.text and all("@" not in v for v in ph.mapping().values())
    assert "[REDACTED:" in ph.mapping()["<UA_1>"]
    assert ev.redactions


def test_result_is_cut_and_hashed_like_any_evidence():
    ph = Placeholders()
    raw = "\n".join(access(f"/x{i}", f"ua {i}") for i in range(200))
    ev = prepare(raw, SPEC, ph)
    assert len(ev.text) <= evidence.LIMIT_CHARS and ev.truncated
    assert ev.evidence_id == evidence.evidence_id(ev.text)


def test_module_reads_yaml_only_when_asked():
    assert "yaml" not in abstraction.__dict__
