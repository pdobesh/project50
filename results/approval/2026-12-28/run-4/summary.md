| | |
|---|---|
| Proposal | live-8845785f0eb27aee76a7b5ab7be74168 |
| Origin | live |
| Action class and step | runbook_step, release_deleted_open_files (release-deleted-file) |
| Decision | rejected |
| Outcome (decision / action / reason) | rejected / none / rejected |
| Records | 3 (000-received ... 002-outcome); chain verified by tools/audit_pack.py |
| Time to decision | 804.6 s |
| Approval call in CloudTrail | SendTaskFailure, MFA false |
| SSM commands for this proposal | 0 |
| Reviewed by the owner on | 2026-12-28 |

# Audit pack: live-8845785f0eb27aee76a7b5ab7be74168

SHA-256 is of the original body in the bucket; the files in records/ are redacted and do not hash to it.

| seq | state | time | SHA-256 of the stored body | Object Lock |
|---|---|---|---|---|
| 0 | received | 2026-12-28T08:54:16.929Z | `8aaefdae4c8fb3f5d406d137eeaadfe5a12e2006dca66993bb662083b8edbffa` | GOVERNANCE until 2027-01-04T08:54:19.782000+00:00 |
| 1 | decision | 2026-12-28T09:07:41.558Z | `9e448fc9d7b3b3c129531766cf9b9825c90ee0198cc868b714c406217b8361d1` | GOVERNANCE until 2027-01-04T09:07:44.280000+00:00 |
| 2 | outcome | 2026-12-28T09:07:41.558Z | `15b45b6e078d630a3dde3378ffbfb76cfbdce69898cd9d6c641dfc1de2f4e25a` | GOVERNANCE until 2027-01-04T09:07:44.537000+00:00 |

## Checks

- ok: hash chain, keys, checksums, Object Lock, one version per key

## Approval call in CloudTrail

- SendTaskFailure at 2026-12-28T09:07:41Z by rl-approver, MFA false; MFA was not required for rl-approver in this run
