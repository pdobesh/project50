# project50: release gate and scoreboard for a triage agent

A learning project (Brief 10 of a series). A regression suite of evaluation tasks that every change
of prompt, model, tools, output policy, Cedar policies or limits must pass before release. Graders
are code. Every task runs three times. The GitHub Actions job `evals` is a required check of `main`:
it always runs, needs no AWS access and replays recorded model answers. A new agent version is to
reach the AgentCore endpoint `live` only through this gate; the first release through it, 1.0.0, has
not been made yet ([docs/release.md](docs/release.md)).

The plan, the decisions and the state of the work are in [PLAN.md](PLAN.md). The rules for working in
this repository are in [CLAUDE.md](CLAUDE.md). Further pages, still drafts where a live run is missing:
[agent card](docs/agent-card.md), [control mapping](docs/mapping.md),
[AgentCore coverage](docs/agentcore-coverage.md), [buy or build](docs/buy-or-build.md).

## Scoreboard

Four configurations on the same tasks: A, the baseline rules only; B, the agent with tools through
the cases gateway; C, the agent in one single-shot call; D, the rules first and the agent only where
the rules answer `unknown`. Counts are "k of n". The scoreboard has two tables, the held-out tasks and
then all tasks; `python tools/replay.py --markdown` renders them from the committed results, and the
`evals` job fails when they differ.

<!-- scoreboard:start (rendered by tools/replay.py --markdown; do not edit) -->
No live evaluation of the current configuration yet.
<!-- scoreboard:end -->

The evidence of every task is synthetic or comes from drills on a lab node; no task holds customer
data, a real secret or a public IP address.

<!-- cost_report:start (written by tools/cost_report.py, do not edit by hand) -->

## Agent, live

Not written yet: `python tools/cost_report.py --readme` writes this part from the run records.

<!-- cost_report:end -->

## Reproduce the numbers

No AWS account is needed. Until the first live evaluation there are no recordings: the replay says
so, and the gate passes with a warning. Python 3.12, in a fresh clone:

```bash
git clone https://github.com/pdobesh/project50 && cd project50
python3.12 -m venv .venv
. .venv/bin/activate               # Windows: .venv\Scripts\activate
python -m pip install --require-hashes --no-deps -r requirements-ci.txt
python -m evals.tasks validate     # the tasks: schema, files, leak test
python tools/replay.py             # replay the recordings of the current config hash, print the scoreboard
python tools/replay.py --gate --base origin/main   # every rule of the release gate
python -m pytest                   # the unit tests
```

`--base` names the commit to compare with, so the gate can tell whether the change is a release.
Without it rule 7 only warns before the first release and fails once there is a reference
(`evals/gate/reference.json`).

`python -m evals.config_hash --inputs` prints the config hash and its six inputs. Recordings live
under `evals/recordings/<config hash>/`, results under `evals/results/<config hash>/`.
