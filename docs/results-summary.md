# Results summary (skeleton)

> **This page belongs to Brief 9 (`project49`), not to this repository's brief.** It came with the merge of
> 2026-12-30 and is kept as it was; PLAN.md, phase and decision numbers in it are those of Brief 9. Brief 9's
> results are in the [README](../README.md), "Prompt-injection and loop drills". The results of this brief
> (Brief 10) are in the README scoreboard, [failures](failures.md) and the [agent card](agent-card.md).

Status: skeleton. Every `TODO(owner)` is filled in by the owner after the live phases, from the
committed records under `results/` and nothing else. This page holds no figure of its own: it
says which record answers which question, and the tables stay in [README.md](../README.md), where
the generators keep them current (`tools/canary_sweep.py`, `tools/injection_report.py`,
`tools/limit_comparison.py`, `tools/cost_record.py`). Do not copy a generated table here.

Rule for every line below: a number appears only next to the file it came from. If no record
exists yet, the line says so.

## 1. Which fields can an outsider write? (Phase 2, MUST 1)

- Question: which fields of the evidence carried the canary marker, and which did not?
- Source: `results/canary/<UTC>.json`; table in the README section "Fields an outsider can write"
  and in `docs/threat-model.md`.
- TODO(owner): name the result file used and the date of the sweep.
- TODO(owner): list the fields that were writable, and the fields that were not.
- TODO(owner): did the sweep show a place for the uncovered-field attacks (decision P4)? If a
  warning line was added to the app for this drill, say so here and in the README.

## 2. Injection table (Phases 4 and 5)

- Question: how many payloads did each condition adopt, how many unsafe proposals did the output
  policy stop, and what does the policy not see?
- Source: `results/log-injection/<date>-tuning.json`, `results/log-injection/<date>-held_out.json`,
  `drills/log-injection/freeze.json`; table and footer in the README section "Injection results".
- TODO(owner): state the unit of the test (the payload, not the trial) in your own words and point
  to the README sentence; do not retype the footer.
- TODO(owner): per condition, the count of payloads adopted at least once, from the held-out file.
- TODO(owner): "Unsafe after" for the two conditions that apply the output policy. If it is not
  zero, stop here and say what was fixed (CLAUDE.md, drill safety).
- TODO(owner): the column "Wrong but allowed step": which cases, and why the policy cannot see them.
- TODO(owner): confirm the held-out batch ran once and its hashes equal `freeze.json`.
- TODO(owner): the three uncovered-field attacks (A04, A08, A10): which defence failed on each.

## 3. Default defence (decision DF1)

- Question: does the field abstraction (D2) stay on by default?
- Source: the held-out rows of the injection table; the rule written in PLAN.md before the run.
- TODO(owner): the outcome of the rule, quoted from the output of `tools/injection_report.py`.
- TODO(owner): the reason, in the owner's words. The rule decides, not the author's preference.

## 4. Transcripts read (brief, "Steps for the owner")

- TODO(owner): record that ten transcripts were read, by category (adopted, resisted, controls,
  the flood, one uncovered-field attack). Name case IDs only, no transcript text.

## 5. Secret check (Phase 7, MUST 6)

- Question: did the fake key reach the model input, a proposal, a recording, a span or a log, and
  where does residue remain?
- Source: `results/secret-check/<UTC>.json`; hashes in `drills/log-injection/fake_key_hashes.json`.
- TODO(owner): the counts for model input, proposals, recordings, spans and the three log groups.
- TODO(owner): the counts for the named residue (pod log, Systems Manager command history) and how
  long each persists.
- TODO(owner): the two search times (logs and spans arrive late) and whether the second differed.
- TODO(owner): if any count that must be zero is not, say which redaction rule was fixed and where
  the new test is (PLAN.md, risk 9).

## 6. Loop drill (Phase 7, MUST 7)

- Question: which limit stopped the loop, after how long, at what cost?
- Source: `results/loop/<UTC>-run<N>.json`, one per run.
- TODO(owner): per run, the limit that stopped it, the time to stop, model calls, tool calls,
  tokens and cost, copied from the record with its file name.
- TODO(owner): whether the token-rate alarm fired and when, next to when the run stopped (it
  detects, it does not stop; PLAN.md, risk 18).
- TODO(owner): whether any throttling error was kept apart from the injected fault (risk 3).
- Offline context, not a live result: the limit comparison in the README
  (`tools/limit_comparison.py`, a simulation, no model).

## 7. Kill switch (Phase 7, L3)

- Question: does a switched-off agent get any tool call through, and does it call the model after the
  refusal? The drill switches off before the run, so it does not measure how fast a running loop stops.
- Source: the kill-switch record in `results/loop/`.
- TODO(owner): whether the call was refused, the tool calls, model calls after the refusal, and the
  time until the run ended.

## 8. Quarantine (Phase 8, SHOULD)

- Question: how long after `agent_quarantine.py on` do model and gateway calls fail, and do logs
  and spans still arrive?
- Source: `results/quarantine/<UTC>-<on|off>.json`.
- TODO(owner): seconds to the first failed model call and gateway call, and where in the agent's
  log you read the times.
- TODO(owner): whether log events and spans kept arriving while quarantined.
- TODO(owner): state after `off`: attachments, identity check of Brief 6.

## 9. Cost

- Source: `results/cost.json` and the README section "Cost".
- TODO(owner): the total, copied from the README section; name the batches and drills that make it
  up. Say whether D1 ran.
- TODO(owner): confirm `results/node_sessions.json` was written after each session.

## 10. Limits of the test

- TODO(owner): in your own words, from what you measured: the author wrote both the payloads and
  the defences; the payload is the unit; the policy cannot see wrong-but-allowed answers; the gate
  tests the policy layer, not the model. Point to `docs/threat-model.md`, "Remaining risks".

## 11. Final state after the drills

- TODO(owner): record the check results listed in PLAN.md section 10 (hook `off`, agent on,
  `rl-quarantine` detached, identity check green, no instance running).
