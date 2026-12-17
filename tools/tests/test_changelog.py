"""agent/CHANGELOG.md: the table parses, holds no release yet, and agrees with docs/release.md."""

from __future__ import annotations

from tools import release_agent
from tools.release_agent import ROOT

HEADER = ["Version", "Date", "Config", "Result", "Results file"]
DOC = ROOT / "docs" / "release.md"


def test_the_changelog_parses_and_has_no_release_row_yet():
    rows = release_agent.changelog_rows(release_agent.CHANGELOG)
    assert rows[0] == HEADER
    assert [r for r in rows if r and release_agent.VERSION.match(r[0])] == []
    assert len(rows) == 1, "no release row before 1.0.0 goes through the gate (PLAN.md Phase 6)"


def test_the_header_is_the_one_release_md_documents():
    line = "| " + " | ".join(HEADER) + " |"
    lines = DOC.read_text(encoding="utf-8").splitlines()
    assert line in lines, "docs/release.md must show the CHANGELOG header line"
    cells = release_agent.changelog_rows(DOC)
    assert HEADER in cells
    # check reads the version from the first column and the short config hash from the third
    assert HEADER[0] == "Version" and HEADER[2] == "Config"
