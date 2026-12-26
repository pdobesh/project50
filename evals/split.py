"""Which case of cases/ is `dev` (CLAUDE.md, evaluation rules): the tools that print by case ask here.

Not in agent/corpus.py: that module loads the evidence for the model and names no answer file.
"""

from __future__ import annotations

import json
from pathlib import Path


def is_dev(case_dir: Path) -> bool:
    """Whether the case is `dev`, as tools/migrate_brief5_cases.py tags it: a recording says its split,
    every other case is dev. Without meta.json nobody knows, so it is not."""
    try:
        meta = json.loads((Path(case_dir) / "meta.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    return meta.get("split") == "dev" if "recording" in meta else True
