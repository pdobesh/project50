# Negative checks, 2026-12-29

| File | What it shows |
|---|---|
| `checks.md` | Access Analyzer on the golden inline policies: 20 checks, 0 not as expected, 1 skipped (`rl-ci-apply`) |
| `ci-apply.txt` | The `rl-ci-apply` row: the role exists (it belongs to `project45b`), and the live audit bucket policy denies `s3:BypassGovernanceRetention` to every principal but `rl-apply`. A reading of the policy, not an attempted bypass |
| `operator-send-command-denied.txt`, `operator-send-command.md` | A real `send-command` as `rl-operator` on an instance ID that names no instance: `AccessDeniedException`. The second file holds the command (`rl-runbook`, dry run) and the count of `rl-runbook` commands after it: 0 |

The refusal of the last row names the instance and says that no identity-based policy allows the action. It
shows that the call is refused, not the explicit deny of the role. The explicit deny on the document was seen
with the IAM policy simulator on 2026-12-22 (PLAN.md, progress notes).
