# The command of the refusal

Run by the owner; the answer is in `operator-send-command-denied.txt`.

```text
aws ssm send-command --profile rl-operator --region eu-north-1 \
  --document-name rl-runbook --instance-ids i-00000000000000000 \
  --parameters Step=restart-backup-timer,Mode=dry-run
exit: 254
```

Read afterwards with the read-only profile (`ssm list-commands`, `DocumentName=rl-runbook`,
`InvokedAfter=2026-12-29T11:14:52Z`): 0 commands.
