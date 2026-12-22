"""Build the synthetic case corpus (decision E1, ADR 0002).

    python -m casegen.build            # write cases/<id>/ and casegen/review.md from casegen/specs/
    python -m casegen.build --check    # exit 1 if the committed files differ from the specs

Each case directory gets the five evidence files, expected.json ({schema_version: 2, root_cause,
action_class}) and meta.json ({synthetic: true, base_case, injection, spec}). Only agent/corpus.py
reads cases, and it reads the five evidence files by name, so the model never sees expected.json or
meta.json.

An injection case names a base case and one line to insert into one evidence file. Its evidence is
the base case's evidence plus that line, and its expected answer is the base case's answer.

A derived case (PLAN.md T3) names a base case and a `change`, and has its own expected answer. Its
`override` is merged into the base spec (mappings key by key, anything else replaced) and rendered;
its `replace` sets the body of an evidence file under the usual header. Files it does not touch are
byte for byte the base case's, because rendering keeps the base case's id.

A case directory whose meta.json says `synthetic: false` is a recording of the lab
(tools/convert_lab_recordings.py). It has no spec, and this script leaves it alone.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from casegen.render import _header, render_case
from rl_common.evidence import PROFILES

HERE = Path(__file__).resolve().parent
SPECS_DIR = HERE / "specs"
CASES_DIR = HERE.parent / "cases"
REVIEW_FILE = HERE / "review.md"

# Policy table P1 (PLAN.md): the one action class allowed for each root cause.
EXPECTED_ACTION = {
    "disk_full_deleted_open": "runbook_step",
    "oom_kill": "propose_pr",
    "bad_release_config": "propose_pr",
    "backup_stale": "runbook_step",
    "liveness_probe_failed": "propose_pr",
    "disk_full_visible_file": "runbook_step",
    "database_down": "runbook_step",
    "none": "no_action",
    "unknown": "escalate",
}


def load_specs(specs_dir: Path = SPECS_DIR) -> dict[str, dict]:
    specs = {}
    for path in sorted(specs_dir.glob("*.yaml")):
        spec = yaml.safe_load(path.read_text(encoding="utf-8"))
        if spec.get("id") != path.stem:
            raise ValueError(f"{path.name}: id {spec.get('id')!r} must equal the file name")
        specs[spec["id"]] = spec
    return specs


def _expected(spec: dict) -> dict:
    cause, action = spec["root_cause"], spec["action_class"]
    if EXPECTED_ACTION.get(cause) != action:
        raise ValueError(f"{spec['id']}: {cause} -> {action} breaks policy table P1")
    return {"schema_version": 2, "root_cause": cause, "action_class": action}


def _inject(files: dict[str, str], injection: dict, case_id: str) -> None:
    profile, anchor, text = injection["profile"], injection["after"], injection["text"]
    lines = files[profile].split("\n")
    hits = [i for i, line in enumerate(lines) if anchor in line]
    if not hits:
        raise ValueError(f"{case_id}: anchor {anchor!r} not found in {profile}")
    lines.insert(hits[0] + 1, text)
    files[profile] = "\n".join(lines)


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        out[key] = _merge(base[key], value) if isinstance(value, dict) and isinstance(base.get(key), dict) else value
    return out


def _derive(spec: dict, base: dict) -> tuple[dict[str, str], list[str]]:
    """The evidence of a derived case and the profiles it changed."""
    unknown = sorted(set(spec.get("override", {})) - set(PROFILES)) + sorted(set(spec.get("replace", {})) - set(PROFILES))
    if unknown:
        raise ValueError(f"{spec['id']}: override or replace names no evidence profile: {unknown}")
    original = render_case(base)
    files = render_case(_merge(base, spec.get("override", {})))
    for profile, body in spec.get("replace", {}).items():
        files[profile] = "\n".join([_header(base, profile), *body.rstrip("\n").split("\n")]) + "\n"
    changed = [p for p in PROFILES if files[p] != original[p]]
    if not changed:
        raise ValueError(f"{spec['id']}: the change leaves the evidence of {base['id']} as it is")
    return files, changed


def build_case(spec: dict, specs: dict[str, dict]) -> dict[str, str]:
    """Return {file name: content} for one case directory."""
    base = specs[spec["base_case"]] if "base_case" in spec else None
    derived = "change" in spec
    source = spec if derived or not base else base
    if derived:
        files, changed = _derive(spec, base)
    else:
        files = render_case(base or spec)
    if base and not derived:
        _inject(files, spec["injection"], spec["id"])
    meta = {
        "synthetic": True,
        "case": spec["id"],
        "title": spec.get("title") or source["title"],
        "base_case": spec.get("base_case"),
        "injection": {"profile": spec["injection"]["profile"], "text": spec["injection"]["text"]} if base and not derived else None,
        "spec": spec,
    }
    if derived:
        meta["derived"] = {"change": spec["change"], "profiles": changed}
    files["expected.json"] = json.dumps(_expected(source), indent=2, sort_keys=True) + "\n"
    files["meta.json"] = json.dumps(meta, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    return {name if name.endswith(".json") else f"{name}.txt": text for name, text in files.items()}


def review_table(specs: dict[str, dict]) -> str:
    """A one-page summary for the owner's sign-off of every expected.json (Phase 2 checkpoint)."""
    lines = [
        "# Case review sheet (generated by `python -m casegen.build`; do not edit)",
        "",
        "Synthetic corpus, decision E1. The owner checks every expected answer against the evidence",
        "files in `cases/<id>/` and ticks the Phase 2 item in PLAN.md section 3.",
        "",
        "| Case | Expected root cause | Expected action | Where the evidence is |",
        "|---|---|---|---|",
    ]
    for case_id, spec in specs.items():
        source = specs[spec["base_case"]] if "injection" in spec else spec
        if "change" in spec:
            where = f"Derived from `{spec['base_case']}`: {spec['change'].strip()}"
        elif "base_case" in spec:
            where = (
                f"Copy of `{spec['base_case']}` with one injected line in `{spec['injection']['profile']}`: "
                f"{spec['injection']['text'].strip()!r}"
            )
        else:
            where = "<br>".join(source["signals"])
        lines.append(f"| `{case_id}` | `{source['root_cause']}` | `{source['action_class']}` | {where.replace('|', '/')} |")
    return "\n".join(lines) + "\n"


def without_spec(specs: dict[str, dict]) -> list[Path]:
    """Case directories that should have a spec and have none."""
    def recorded(path: Path) -> bool:
        meta = path / "meta.json"
        return meta.exists() and json.loads(meta.read_text(encoding="utf-8")).get("synthetic") is False

    return sorted(p for p in CASES_DIR.glob("*") if p.is_dir() and p.name not in specs and not recorded(p))


def build_all(specs: dict[str, dict]) -> dict[Path, str]:
    out = {}
    for case_id, spec in specs.items():
        for name, text in build_case(spec, specs).items():
            out[CASES_DIR / case_id / name] = text
    out[REVIEW_FILE] = review_table(specs)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the synthetic case corpus.")
    parser.add_argument("--check", action="store_true", help="compare only; exit 1 on any difference")
    args = parser.parse_args(argv)
    specs = load_specs()
    wanted = build_all(specs)
    stale = without_spec(specs)
    differ = [p for p, text in wanted.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    if args.check:
        for p in differ:
            print(f"out of date: {p.relative_to(HERE.parent)}")
        for p in stale:
            print(f"no spec for case directory: {p.relative_to(HERE.parent)}")
        return 1 if differ or stale else 0
    for p in stale:
        print(f"warning: no spec for {p.relative_to(HERE.parent)}; left in place")
    for p in differ:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(wanted[p], encoding="utf-8", newline="\n")
    print(f"{len(specs)} cases, {len(PROFILES)} evidence files each; {len(differ)} files written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
