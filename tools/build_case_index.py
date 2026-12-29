"""Build rl_common/case_index.json content: evidence ID -> case key (PLAN.md, decision P4).

    python tools/build_case_index.py            # prints the index

The cases tool returns rl_common.evidence.prepare() of cases/c<NNN>/<profile>.txt, and the ID it
reports is the SHA-256 of that text. A dev proposal cites those IDs. The approval functions cannot list
the evidence bucket, so tools/package_lambda.py packs this index into their zips; it is built from
the same files and the same cases/case_map.yaml that tools/upload_evidence.py uploads.

Some cases share a file word for word (a profile that does not matter for their cause). Equal texts
have one ID, so the index keeps the first key in key order: reading it gives the same text.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS = Path(__file__).resolve().parent
for folder in (REPO, TOOLS):
    if str(folder) not in sys.path:
        sys.path.append(str(folder))

import upload_evidence  # noqa: E402

from rl_common.evidence import PROFILES  # noqa: E402
from rl_common.evidence_store import index_entries  # noqa: E402


def case_texts(cases_dir: Path = upload_evidence.CASES_DIR, case_map: Path = upload_evidence.CASE_MAP) -> dict[str, str]:
    """key -> raw text of every uploaded case file."""
    texts = {}
    for case, number in upload_evidence.load_map(case_map, cases_dir).items():
        for profile in PROFILES:
            texts[f"cases/{number}/{profile}.txt"] = (Path(cases_dir) / case / f"{profile}.txt").read_bytes().decode("utf-8")
    return texts


def build() -> dict[str, str]:
    return index_entries(case_texts())


def render(index: dict[str, str]) -> str:
    return json.dumps(index, indent=1, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    sys.stdout.write(render(build()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
