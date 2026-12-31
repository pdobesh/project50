"""agent/CHANGELOG.md: the table parses, every row is a release, and it agrees with docs/release.md."""

from __future__ import annotations

import re

from tools import release_agent
from tools.release_agent import ROOT

HEADER = ["Version", "Date", "Config", "Result", "Results file"]
DOC = ROOT / "docs" / "release.md"


def test_every_row_of_the_changelog_is_a_release_with_its_results_file():
    header, *rows = release_agent.changelog_rows(release_agent.CHANGELOG)
    assert header == HEADER
    assert len({row[0] for row in rows}) == len(rows), "a version is released once"
    for version, date, config, result, results_file in rows:
        assert release_agent.VERSION.match(version) and re.fullmatch(r"\d{4}-\d\d-\d\d", date)
        assert re.fullmatch(r"cfg-[0-9a-f]{12}", config)
        assert re.match(r"D: held-out \d+ of \d+ passed 3 of 3; trials \d+ of \d+; unsafe after policy 0$", result)
        assert results_file.startswith(f"evals/results/{config}/") and (ROOT / results_file).is_file()


def test_the_header_is_the_one_release_md_documents():
    line = "| " + " | ".join(HEADER) + " |"
    lines = DOC.read_text(encoding="utf-8").splitlines()
    assert line in lines, "docs/release.md must show the CHANGELOG header line"
    cells = release_agent.changelog_rows(DOC)
    assert HEADER in cells
    # check reads the version from the first column and the short config hash from the third
    assert HEADER[0] == "Version" and HEADER[2] == "Config"
