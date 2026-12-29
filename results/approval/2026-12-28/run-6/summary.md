| | |
|---|---|
| Proposal | dev-6070285c0af9c29bda3de271688b2cd8 |
| Origin | dev |
| Action class and step | runbook_step, rerun_backup_job (restart-backup-timer) |
| Decision | approved |
| Outcome (decision / action / reason) | approved / dry_run_only / origin_not_live |
| Records | 4 (000-received ... 003-outcome); chain verified by tools/audit_pack.py |
| Time to decision | 598.4 s |
| Approval call in CloudTrail | SendTaskSuccess, MFA false |
| SSM commands for this proposal | 1 |
| Reviewed by the owner on | 2026-12-28 |

# Audit pack: dev-6070285c0af9c29bda3de271688b2cd8

SHA-256 is of the original body in the bucket; the files in records/ are redacted and do not hash to it.

| seq | state | time | SHA-256 of the stored body | Object Lock |
|---|---|---|---|---|
| 0 | received | 2026-12-28T13:47:54.587Z | `677a22f3ee2c61ce7b4687d433f300a569d11b0f966f2f661920c33fea74c765` | GOVERNANCE until 2027-01-04T13:47:57.271000+00:00 |
| 1 | decision | 2026-12-28T13:57:53.021Z | `66b28ec0661438bc34cda828757ae6992bb1a4d17cf3c2d868f9d430687392e2` | GOVERNANCE until 2027-01-04T13:58:03.287000+00:00 |
| 2 | dry-run | 2026-12-28T13:58:14.028Z | `7cb70ac14653ced95339ca41ab922d54bfe1dba3a9e12067865a0ceb2c23eb5f` | GOVERNANCE until 2027-01-04T13:58:14.328000+00:00 |
| 3 | outcome | 2026-12-28T13:58:14.548Z | `6cbe23ba535a0c3184ba02a4ffacbea4c7c6528f56ca32d479bf668464d033e1` | GOVERNANCE until 2027-01-04T13:58:14.561000+00:00 |

## Checks

- ok: hash chain, keys, checksums, Object Lock, one version per key

## Approval call in CloudTrail

- SendTaskSuccess at 2026-12-28T13:57:52Z by rl-approver, MFA false; MFA was not required for rl-approver in this run
