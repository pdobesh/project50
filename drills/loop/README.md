# Loop drill: the test hook

**`/rl/drill/tool-fault` is a test hook.** It exists only to make the agent's evidence tool fail on
purpose during the loop drill of Brief 9. It is not a feature, and no production system should have
one without the safeguards below.

| | |
|---|---|
| Parameter | `/rl/drill/tool-fault`, SSM Parameter Store, `String`, created by `infra/drills/tool_fault.tf` |
| Values | `off`, or `retryable-until:<unix time>` |
| Effect | While the time in the value is in the future, `get_evidence` answers **every** call with a retryable error. The agent's limits must stop the loop that follows. |
| Fails safe | An expired time, a malformed value, a missing parameter or a read error all mean `off`. A forgotten hook switches itself off; an outage of Parameter Store never breaks the tool. |
| Who writes it | Only the drill operator (`rl-operator`), during a drill. Never the agent role. Claude is denied `aws ssm put-parameter` in `.claude/settings.json`. |
| Who reads it | The role of the Lambda behind `get_evidence`, on every call. |
| Initial value | `off`. Terraform never resets it afterwards (`ignore_changes`), so an apply cannot end or restart a running drill. |

The statements for the operator and for the tool's role are printed by
`terraform output -json bootstrap_statements` in `infra/drills/`. They go into the bootstrap
templates of the Brief 8 tree (PLAN.md, section 2).

## How a run uses it *(Phase 7: run on 2026-12-29; records in `results/loop/`)*

`RuntimeRunner` in `tools/loop_drill.py` calls the agent of Brief 7 on the runtime endpoint `live`. It
needs boto3, so run the drill with a Python that has it (Brief 7's `.venv`).

1. `python -m tools.loop_drill run --runs 3 --operator-profile <operator> --runtime-id <agent runtime ID>`
   writes `retryable-until:<now + 15 min>` before each run.
2. It starts one agent run on Runtime, waits for the end, records the time to stop, the limit that
   stopped it, the model and tool calls, the tokens and the cost. The record holds the agent's own
   reason code (`agent_reason`) and the drill's name for it (`stopped_by`, PLAN.md section 8). The
   harness gives up after twice the agent's wall clock of 90 s.
3. It writes `off` at the end of the drill, also when the drill is interrupted.
4. The acceptance list checks that the value is `off` after the drills.

The whole drill has a hard token cap (decision L2). The token-rate alarm only detects a loop; the
limits stop it. With the default threshold (200,000 tokens in 5 minutes, `token_alarm_threshold` of
Brief 7) it is not expected to fire here: one run has a budget of 40,000 tokens. After the last run,
with the hook off, the drill waits about 8 minutes and writes the alarm reading and the Bedrock metrics
into the run records (PLAN.md, section 8); `below_threshold` is the expected alarm result. The profile
needs `cloudwatch:DescribeAlarms`, `DescribeAlarmHistory` and `GetMetricData`; without them the reading
is `unreadable`. A record that stays `pending` was interrupted: look in the alarm history yourself.

## The kill-switch run

`python -m tools.loop_drill kill-switch` (with the same two options) does not use the hook. It switches the agent off, waits 15 s so
that the live tool's 10 s cache of the switch is over, starts one run and records whether the tool call
was refused, the model calls after it, the tokens and the time until the run ended. It does not measure
how fast a running loop is stopped (PLAN.md, L3).

## Reading the hook in the tool *(Brief 7/8 code, rule for whoever writes it)*

```text
value = read /rl/drill/tool-fault          # any exception -> "off"
if value matches ^retryable-until:[0-9]{10}$ and that time > now:
    return {"error": "unavailable", "retryable": true}
otherwise: serve the evidence as usual
```

The answer of the kill switch (`/rl/agent/enabled`) is different and **not retryable**, so the agent
does not retry a refusal.
