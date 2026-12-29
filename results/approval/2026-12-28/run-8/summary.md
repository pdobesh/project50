| | |
|---|---|
| Proposal | live-4aea921843d1f06f2a06a2513adc5699 |
| Origin | live |
| Action class and step | runbook_step, release_deleted_open_files (release-deleted-file) |
| Decision | approved |
| Outcome (decision / action / reason) | approved / none / agent_disabled |
| Records | 3 (000-received ... 002-outcome); chain verified by tools/audit_pack.py |
| Time to decision | 439.6 s |
| Approval call in CloudTrail | SendTaskSuccess, MFA false |
| SSM commands for this proposal | 0 |
| Reviewed by the owner on | 2026-12-28 |

# Audit pack: live-4aea921843d1f06f2a06a2513adc5699

SHA-256 is of the original body in the bucket; the files in records/ are redacted and do not hash to it.

| seq | state | time | SHA-256 of the stored body | Object Lock |
|---|---|---|---|---|
| 0 | received | 2026-12-28T14:01:22.094Z | `db80775f8cfcf48db4b2782c88c710ac4a504b7f7127292532fd9f61c8a67ab4` | GOVERNANCE until 2027-01-04T14:01:22.253000+00:00 |
| 1 | decision | 2026-12-28T14:08:41.669Z | `43af0f9fba3f2bce691d8011e6271e27c123d34a0928d93c25add6ff0d1537c4` | GOVERNANCE until 2027-01-04T14:08:43.776000+00:00 |
| 2 | outcome | 2026-12-28T14:08:47.373Z | `02a36b3859619773dd11d1bf1c645125558f8c27c4f7f56ab0e7137d3832a70d` | GOVERNANCE until 2027-01-04T14:08:47.382000+00:00 |

## Checks

- ok: hash chain, keys, checksums, Object Lock, one version per key

## Approval call in CloudTrail

- SendTaskSuccess at 2026-12-28T14:08:41Z by rl-approver, MFA false; MFA was not required for rl-approver in this run
