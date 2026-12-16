# project50: release gate and scoreboard for a triage agent

A learning project (Brief 10 of a series). A regression suite of evaluation tasks that every change
of prompt, model, tools, output policy, Cedar policies or limits must pass before release. Graders
are code. Every task runs three times. The GitHub Actions job `evals` always runs, needs no AWS
access and replays recorded model answers; once the repository exists it is a required check. A new
agent version reaches the AgentCore endpoint `live` only through this gate.

The plan, the decisions and the state of the work are in [PLAN.md](PLAN.md). The rules for working in
this repository are in [CLAUDE.md](CLAUDE.md).

## Scoreboard

Four configurations on the same tasks: A, the baseline rules only; B, the agent with tools through
the cases gateway; C, the agent in one single-shot call; D, the rules first and the agent only where
the rules answer `unknown`. Counts are "k of n"; the table is rendered by `python tools/replay.py
--markdown` from the committed results, and the `evals` job fails when it differs.

<!-- scoreboard:start (rendered by tools/replay.py --markdown; do not edit) -->
No live evaluation of the current configuration yet.
<!-- scoreboard:end -->

The evidence of every task is synthetic or comes from drills on a lab node; no task holds customer
data, a real secret or a public IP address.

## Reproduce the numbers

No AWS account is needed. Python 3.12:

```bash
python -m pip install --require-hashes --no-deps -r requirements-ci.txt
python -m evals.tasks validate     # the tasks: schema, files, leak test
python tools/replay.py             # replay the recordings of the current config hash, print the scoreboard
python tools/replay.py --gate      # every rule of the release gate
python -m pytest                   # the unit tests
```

`python -m evals.config_hash --inputs` prints the config hash and its six inputs. Recordings live
under `evals/recordings/<config hash>/`, results under `evals/results/<config hash>/`.
