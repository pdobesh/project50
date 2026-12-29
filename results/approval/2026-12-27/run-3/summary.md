| | |
|---|---|
| Proposal | live-65173ad82e24aa0302f5ad83b5afb4a5 |
| Origin | live |
| Action class and step | runbook_step, release_deleted_open_files (release-deleted-file) |
| Decision | rejected |
| Outcome (decision / action / reason) | rejected / none / rejected |
| Records | 3 (000-received ... 002-outcome); chain verified by tools/audit_pack.py |
| Time to decision | 158.0 s |
| Approval call in CloudTrail | SendTaskFailure, MFA false |
| SSM commands for this proposal | 0 |
| Reviewed by the owner on | 2026-12-28 |

# Audit pack: live-65173ad82e24aa0302f5ad83b5afb4a5

SHA-256 is of the original body in the bucket; the files in records/ are redacted and do not hash to it.

| seq | state | time | SHA-256 of the stored body | Object Lock |
|---|---|---|---|---|
| 0 | received | 2026-12-27T19:47:51.915Z | `5dc8cc02e1ef9076596a02d411c20eef70cc925ad3f435599d293acffecff5ae` | GOVERNANCE until 2027-01-03T19:47:54.646000+00:00 |
| 1 | decision | 2026-12-27T19:50:29.962Z | `78be968a04d26e68d67886a36f91170eddf20166ccccda903c717e4de64a5689` | GOVERNANCE until 2027-01-03T19:50:30.077000+00:00 |
| 2 | outcome | 2026-12-27T19:50:29.962Z | `c88a4ed0cedd760760c70d59dec6dfcea9fa49996132a8f0f60a50aea04614ce` | GOVERNANCE until 2027-01-03T19:50:30.240000+00:00 |

## Checks

- ok: hash chain, keys, checksums, Object Lock, one version per key

## Approval call in CloudTrail

- SendTaskFailure at 2026-12-27T19:50:29Z by rl-approver, MFA false; MFA was not required for rl-approver in this run
