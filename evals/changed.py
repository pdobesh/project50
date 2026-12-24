"""Decide inside the `evals` job whether a change needs the replay and the gate (PLAN.md W2).

    python -m evals.changed --base <sha>      # prints relevant=true|false, for $GITHUB_OUTPUT

The workflow has no path filter: a filter would leave the required check pending on a pull request
that touches nothing relevant. The job always runs, and this step only decides whether the replay is
needed. Fail safe: an unknown base (empty, all zeros for a new branch, not in the clone) or a git
error counts as relevant.
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS_FILE = ROOT / "evals" / "relevant_paths.txt"


def patterns(path: Path = PATTERNS_FILE) -> list[str]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def changed_files(base: str | None, head: str = "HEAD", cwd: Path = ROOT) -> list[str] | None:
    """Files changed between the merge base of `base` and `head`; None when that cannot be known.
    A renamed file counts under both names: renaming a release file away is a release change."""
    if not base or set(base) == {"0"}:
        return None
    try:
        out = subprocess.run(["git", "diff", "--name-only", "--no-renames", "-z", f"{base}...{head}"],
                             cwd=cwd, capture_output=True, check=True).stdout.decode("utf-8", "surrogateescape")
    except (OSError, subprocess.CalledProcessError):
        return None
    return [name for name in out.split("\0") if name]  # -z: git quotes no name


def relevant(files: list[str] | None, globs: list[str]) -> bool:
    if files is None:
        return True
    return any(fnmatch.fnmatchcase(f, g) for f in files for g in globs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print relevant=true|false for the evals job.")
    parser.add_argument("--base", nargs="?", const="", default="")
    args = parser.parse_args(argv)
    files = changed_files(args.base)
    print(f"relevant={'true' if relevant(files, patterns()) else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
