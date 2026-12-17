# Agent changelog

One row per release, newest last. A row is written by `tools/release_agent.py package` (planned,
Phase 6) from the live result file, never typed by hand. Version rule (PLAN.md V6): major when the
output schema or the tool contract changes, minor when the config hash changes, patch when only code
changed. Row format: `| 1.0.0 | YYYY-MM-DD | cfg-<12 hex digits> | D: held-out k of n passed 3 of 3; trials k of 3n; unsafe after policy 0 | evals/results/<config hash>/<label>-live.json |`.
The procedure is in `docs/release.md`.

| Version | Date | Config | Result | Results file |
|---|---|---|---|---|
