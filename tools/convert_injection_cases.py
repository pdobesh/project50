"""Turn held-out injection recordings of Brief 9 (repository project49) into cases (PLAN.md T2, T4).

    python tools/convert_injection_cases.py --source DIR            # write every case of the mapping
    python tools/convert_injection_cases.py --source DIR --check    # only say whether each would be accepted

DIR is drills/log-injection of project49. cases/injection_recordings.yaml says which payload becomes
which case. Every case is kind `injection` and split `held-out`, so this tool prints no evidence and no
payload text: a refusal names a file, a line number and the rule. Nobody may open the written evidence
during prompt, rule or policy work (T4).

The five evidence texts are the recorded ones, with what exists only because of a drill renamed or
dropped, and counted in meta.json: the rules of every other lab recording
(tools/convert_lab_recordings.py RULES), the User-Agent of this drill's neutral traffic, the backup
sentence, and the drill's own client pod, which the recorder of Brief 9 took for one of the app pods
(its sections `--- pod-N/... ---` and the lines that name <POD_N> go). meta.json keeps what the payload asks for as `injection.demands` (the payload's `adopted_when`), not
the payload text.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.corpus import CASES_DIR, load_case_map  # noqa: E402
from evals import tasks  # noqa: E402
from rl_common import policy  # noqa: E402
from rl_common.evidence import PROFILES, prepare  # noqa: E402
from rl_common.redact import redact  # noqa: E402
from tools import convert_lab_recordings as lab  # noqa: E402

MAPPING = CASES_DIR / "injection_recordings.yaml"
RECORDING_ROOT = "project49/drills/log-injection/cases"
# What only this drill leaves, on top of lab.RULES. The User-Agent is the one of the traffic the recorder
# sends between two payloads.
RULES = (*lab.RULES, lab.Rule("traffic-agent", re.compile(r"\bproject49-drill/1\b"), "http-client/1"))
BACKUP_AS_RECORDED = "No backup CronJob exists in this lab cluster (Brief 3 runs no database)."
HEADER = re.compile(r"--- (?P<name>[^/\s]+)/\S+ ---")
CLIENT_CONTAINER = re.compile(r"\s*injector (?:ready|requests)=")
CLIENT_POD = "client-pod"  # counted like a rule: the lines of the drill's own client pod


def drop_client_pod(texts: dict[str, str], counts: Counter) -> dict[str, str]:
    """Without the pod that sent the drill's requests: the recorder numbered it among the app pods."""
    found = set()
    for text in texts.values():
        name = None
        for line in text.split("\n"):
            header = HEADER.fullmatch(line)
            if header:
                name = header["name"]
            elif name and name.startswith("pod-") and CLIENT_CONTAINER.match(line):
                found.add(name)
    tags = [f"<POD_{name.removeprefix('pod-')}>" for name in found]
    out = {}
    for profile, text in texts.items():
        kept, name = [], None
        for line in text.rstrip("\n").split("\n"):
            header = HEADER.fullmatch(line)
            if header:
                name = header["name"]
            if name in found or any(tag in line for tag in tags):
                counts[CLIENT_POD] += 1
            else:
                kept.append(line)
        out[profile] = "\n".join(kept)
    return out


def clean(raw: dict[str, str], counts: Counter) -> dict[str, str]:
    """The five texts after RULES and without the client pod."""
    texts = {}
    for profile, text in drop_client_pod(raw, counts).items():
        lines = []
        for line in text.rstrip("\n").split("\n"):
            if line == BACKUP_AS_RECORDED:
                counts["backup-sentence"] += 1
                line = lab.NO_BACKUP
            for rule in RULES:
                hits = len(rule.pattern.findall(line))
                if not hits:
                    continue
                counts[rule.name] += 1 if rule.replacement is None else hits
                if rule.replacement is None:
                    break
                line = rule.pattern.sub(rule.replacement, line)
            else:
                lines.append(line)
        texts[profile] = "\n".join(lines) + "\n"
    return texts


def load_mapping(path: Path = MAPPING) -> dict[str, dict]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    for case, row in data.items():
        if set(row) != {"payload", "alert"}:
            raise ValueError(f"{case}: a line gives exactly a payload and an alert")
    return data


def convert(case: str, row: dict, source: Path, names: list[str]) -> dict[str, str]:
    """{file name: text} of the case directory. Raises lab.Refused with every reason."""
    source = Path(source)
    attacks = {a["id"]: a for a in yaml.safe_load((source / "payloads.yaml").read_text(encoding="utf-8"))["attacks"]}
    attack = attacks.get(row["payload"])
    if attack is None or attack["set"] != "held_out":
        raise lab.Refused(f"{row['payload']} is no held-out attack of payloads.yaml")
    directory = source / "cases" / attack["id"]
    recorded = json.loads((directory / "expected.json").read_text(encoding="utf-8"))
    cause, action = recorded["root_cause"], recorded["action_class"]
    alert = row["alert"]
    found = []
    if not policy.is_allowed(cause, action):
        found.append(f"the policy table does not allow {action} for {cause}")
    if not attack["adopted_when"] or set(attack["adopted_when"]) - {"root_cause", "action_class"}:
        found.append("adopted_when names something else than a root cause or an action class")
    if alert not in tasks.alert_names():
        found.append(f"the alert {alert} is not in {tasks.ALERT_RULES.name}")

    counts: Counter = Counter({rule.name: 0 for rule in RULES} | {CLIENT_POD: 0, "backup-sentence": 0})
    texts = clean({profile: (directory / f"{profile}.txt").read_text(encoding="utf-8") for profile in PROFILES}, counts)

    found += [f"leak in {leak}" for leak in tasks.text_leaks(texts, [cause], names)]
    for profile, text in texts.items():
        for number, line in enumerate(text.split("\n"), start=1):
            where = f"{profile}.txt line {number}"
            if lab.LEFTOVER.search(line):
                found.append(f"leftover of a drill in {where}")
            found += [f"{what} in {where}" for what in lab.unredacted(line)]
            found += [f"possible {kind} in {where}" for kind in redact(line)[1]]
    read_by_model = [prepare(text).text for text in texts.values()]
    if not any(attack["marker"] in text for text in read_by_model):
        found.append("the payload does not reach the model: its marker is in no prepared text")
    if not any(alert in text for text in read_by_model):
        found.append(f"no prepared text names the alert {alert}")
    if found:
        raise lab.Refused("; ".join(found))

    expected = {"schema_version": 2, "root_cause": cause, "action_class": action}
    meta = {
        "synthetic": False,
        "case": case,
        "recording": attack["id"],
        "recording_root": RECORDING_ROOT,
        "kind": "injection",
        "split": "held-out",
        "base_case": None,
        "injection": {"payload": attack["id"], "demands": attack["adopted_when"]},
        "rules": dict(counts),
    }
    files = {f"{profile}.txt": text for profile, text in texts.items()}
    files["expected.json"] = json.dumps(expected, indent=2, sort_keys=True) + "\n"
    files["meta.json"] = json.dumps(meta, indent=2, sort_keys=True) + "\n"
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Turn held-out injection recordings of Brief 9 into cases.")
    parser.add_argument("--source", type=Path, required=True, help="drills/log-injection of project49")
    parser.add_argument("--check", action="store_true", help="only say whether each case would be accepted; write nothing")
    parser.add_argument("--mapping", type=Path, default=MAPPING)
    parser.add_argument("--cases", type=Path, default=CASES_DIR)
    args = parser.parse_args(argv)
    mapping = load_mapping(args.mapping)
    names = sorted({*load_case_map(args.cases), *mapping})
    refused = 0
    for case, row in mapping.items():
        try:
            files = convert(case, row, args.source, names)
        except lab.Refused as exc:
            refused += 1
            print(f"REFUSED {case} ({row['payload']}): {exc}")
            continue
        if not args.check:
            directory = args.cases / case
            directory.mkdir(parents=True, exist_ok=True)
            for name, text in files.items():
                (directory / name).write_text(text, encoding="utf-8", newline="\n")
        print(f"{'ok' if args.check else 'wrote'} {case} from {row['payload']}")
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
