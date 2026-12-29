# results/approval/

The recorded proof of Phase 6 (PLAN.md, decision U4): the audit records of each run, the SSM command
history, and the negative checks. The audit bucket empties after a week; this folder is what stays.
How the files are made is in [docs/runs.md](../../docs/runs.md).

**This repository is public.** A file is committed here only after it has been through the rules
below and the owner has read it. Nothing is copied from the bucket, the table or a terminal as it
is.

## Redaction rules

| What | Becomes | How |
|---|---|---|
| The AWS account ID, anywhere (ARNs, bucket names, execution ARNs) | `<ACCOUNT_ID>` | `tools/audit_pack.py` and `tools/redact_ssm_commands.py`; both fail if it survives |
| The approver (the `approver` field of the decision record, the assumed-role ARN) | `<approver>`, for an approval and a rejection alike (a rejection's decision record holds what `approve.py` sent as the cause); in a `cause` text that is still in an outcome the ARN keeps the role name `rl-approver` and the session name becomes `<session>` | `audit_pack.py`; read any `cause` yourself |
| The approver's IAM user name, any IAM user name | `<user>` (and never written in free text) | `audit_pack.py`; the owner checks by hand (below) |
| A role session name | `<session>` | `audit_pack.py` |
| An instance ID | `i-<last 4 characters>`, for example `i-def0` | `tools/audit_pack.py` and `tools/redact_ssm_commands.py`; both fail if a longer one survives |
| An EC2 host name (`ip-<a>-<b>-<c>-<d>...`) and an IPv4 address, in any text (the `stdout` of the SSM steps) | `<host>`, `<ip>` | `audit_pack.py` (`redact_ssm_commands.py` uses the same rules); both fail if an IPv4 address survives |
| A Step Functions task token | not present at all | the pack never holds one; if a long base64 string (starts `AAAA`) shows up anywhere, delete it |
| Command output of `list-commands` / `list-command-invocations` | dropped (`<dropped>`) | `tools/redact_ssm_commands.py` |
| E-mail addresses, access key IDs (`AKIA...`, `ASIA...`), runs of 100 or more token characters | `<email>`, `<access-key-id>`, `<long-token>` | `audit_pack.py` |
| Free text: the approver's `--reason`, the agent's `summary`, the `stdout` and `stderr` of the three SSM steps | kept, **after the owner has read it** | by hand; no unreviewed audit text is committed |
| Evidence text from `show` | not committed; only the `sha256` line | `show` prints sanitized evidence of the node; it is not needed as proof (the evidence IDs are in `000-received.json`) |
| Terminal output of a refusal (late approve, wrong hash, denied `send-command`) | only the `refused:` / `WARNING:` / error-class lines | `grep` as in the run book; no MFA prompt, no ARN with a user name |

Also never here (CLAUDE.md, "Never commit"): AWS access keys, tokens or passwords, task tokens,
Terraform state or plan files, a `*.tfvars` file, the owner's personal e-mail address, the approver's
IAM user name, absolute paths with the Windows user name, a raw (unredacted) record, evidence text or
SSM output that has not been redacted.

The pack's `records/*.json` no longer hash to the chain (redaction changes them). The original
hashes are in `summary.md`; whoever may read the bucket can compare.

### Checks before a commit

From the repository root, for the date folder you are about to add (`D=results/approval/<date>`):

```bash
grep -rnE '(^|[^0-9a-fA-F])[0-9]{12}([^0-9a-fA-F]|$)' "$D"          # no account ID (12 digits)
grep -rnE '(^|[^A-Za-z0-9]|\\[nrt])i-[0-9a-f]{5,}' "$D"                    # no full instance ID
grep -rnE 'AKIA|ASIA|AAAA[A-Za-z0-9+/=]{20,}' "$D"                 # no key and no task token
grep -rnE '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}' "$D"     # no e-mail address
grep -rnE ':user/[^<]|C:\\Users|/Users/|/home/' "$D"                   # no IAM user, no home path
grep -rniE "$APPROVER_USER" "$D"                                   # your own IAM user name (set it first)
grep -rniE '"(sessionIssuer|arn)"' "$D"                            # reads the ARNs left, by eye
```

Every command must print nothing, except the last one: read what it prints. A hit of the first one can
be the all-digit last group of a command UUID: read it before you treat it as a leak. Set `APPROVER_USER` in the
shell for the check; do not write it in any file. Then run the `public-repo-security` agent on the
working tree (CLAUDE.md, "Security gate"); the commit touches `results/`.

## Layout

```
results/approval/
  README.md                       this file
  <YYYY-MM-DD>/                   the UTC date of the runs (a run keeps the date of its start)
    run-1/ ... run-8/             run 7 is the first extra (wrong --shown), run 8 the second (switch off)
      summary.md                  the run header (below), then the pack's table and checks
      records/                    000-received.json ... NNN-outcome.json, redacted
      cloudtrail-approval.json    the call that approved or rejected, when one exists (with MFA when `approver_require_mfa` is on);
                                  absent for a timeout
      ssm-commands.json           list-commands for rl-runbook, this proposal only; an empty list when
                                  nothing was sent
      negative/                   what this run showed was refused: late-approve.txt (run 5),
                                  wrong-hash.txt (run 7). Run 8 holds approve.txt, the approval that was
                                  sent; a refused new submission was not recorded
    ssm-commands.json             the whole rl-runbook history, once, at the end (2026-12-29: all dates)
    negative/                     the checks of the whole brief
      checks.md                   tools/check_negative.py --save: every line as expected, none skipped for rl-operator
      operator-send-command-denied.txt   the real send-command by rl-operator, refused
      operator-send-command.md    the command behind that refusal
      ci-apply.txt                the rl-ci-apply row, read from the bucket policy
      summary.md                  what these files show and what they do not
      clean-plan.txt              the last lines of the plan after the timeout went back to 1800
                                  (not saved for these runs, ../../README.md, "Not done")
```

`run-N/summary.md` starts with this block (fill it from the records, not from memory):

```markdown
# Run N

| | |
|---|---|
| Proposal | live-<32 hex> |
| Origin | live or dev |
| Action class and step | runbook_step, rerun_backup_job (restart-backup-timer) |
| Decision | approved, rejected or none |
| Outcome (decision / action / reason) | approved / executed / verified |
| Records | 6 (000-received ... 005-outcome); chain verified by tools/audit_pack.py |
| Time to decision | 42.0 s (000-received to 001-decision, a rejection too), or 000 to outcome for a timeout |
| Approval call in CloudTrail | SendTaskSuccess or SendTaskFailure, MFA true (false when `approver_require_mfa` is off), or none (why) |
| SSM commands for this proposal | 3 (dry-run, execute, verify), or 0 |
| Reviewed by the owner on | YYYY-MM-DD |

Notes: what was unexpected, in a sentence each. Nothing from the agent or the approver verbatim
except what the owner has read and accepts here.
```

## Table for the README

Fill one row per run from the `summary.md` files; copy the table into the README under "Run table".
Time to decision is in seconds. A timeout has no decision record: its time is from `000-received` to
`outcome`.

| Run | Origin | Proposal | Decision | Outcome | Time to decision |
|---|---|---|---|---|---|
| 1 | | | | | |
| 2 | | | | | |
| 3 | | | | | |
| 4 | | | | | |
| 5 | | | | | |
| 6 | | | | | |
| 7 (extra: wrong `--shown`) | | | | | |
| 8 (extra: switch off after submission) | | | | | |

Columns: **Proposal** is the class and the schema step or commit (for example `runbook_step
rerun_backup_job`); **Decision** is `approved`, `rejected` or `none`; **Outcome** is `reason` and
`action` of the outcome record (for example `verified, executed`).
