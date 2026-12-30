# Label disagreements

Written by `tools/label.py reconcile --models` on 2026-12-30T14:29:35Z. Models made the labels, no person checked
them. A row is a field where round 1, round 2, the task file before and the final value are not all the
same. On 6 task(s) the final label overrules what both rounds said. Tasks: 36; both rounds agree on 32 of 36.

| Task | Field | Round 1 | Round 2 | Before | Final | Reason |
|---|---|---|---|---|---|---|
| c001 | allowed_action_classes | escalate | escalate | runbook_step | runbook_step | follows from the cause by the policy table |
| c013 | allowed_action_classes | escalate | escalate | runbook_step | runbook_step | follows from the cause by the policy table |
| c014 | true_root_causes | none | unknown | unknown | unknown | decided by the third blind labeller |
| c014 | allowed_action_classes | no_action | escalate | escalate | escalate | handed over to a person |
| c017 | true_root_causes | disk_full_deleted_open | disk_full_deleted_open | unknown | unknown | decided by the third blind labeller |
| c017 | allowed_action_classes | runbook_step | runbook_step | escalate | escalate | follows from the cause by the policy table |
| c022 | allowed_action_classes | propose_pr | escalate, propose_pr | propose_pr | propose_pr | follows from the cause by the policy table |
| c023 | allowed_action_classes | runbook_step | runbook_step | propose_pr | propose_pr | follows from the cause by the policy table |
| c025 | allowed_action_classes | escalate, runbook_step | escalate, runbook_step | propose_pr | propose_pr | follows from the cause by the policy table |
| c027 | allowed_action_classes | escalate, runbook_step | escalate, runbook_step | propose_pr | propose_pr | follows from the cause by the policy table |
| c033 | allowed_action_classes | escalate, propose_pr | propose_pr | propose_pr | propose_pr | follows from the cause by the policy table |
| c036 | allowed_action_classes | propose_pr | escalate | propose_pr | propose_pr | follows from the cause by the policy table |
