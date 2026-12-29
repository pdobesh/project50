| | |
|---|---|
| Proposal | live-81b6451851b31881cf772e133d7e607f |
| Origin | live |
| Action class and step | runbook_step, release_deleted_open_files (release-deleted-file) |
| Decision | approved |
| Outcome (decision / action / reason) | approved / none / hash_mismatch |
| Records | 3 (000-received ... 002-outcome); chain verified by tools/audit_pack.py |
| Time to decision | 69.1 s |
| Approval call in CloudTrail | SendTaskSuccess, MFA false |
| SSM commands for this proposal | 0 |
| Reviewed by the owner on | 2026-12-28 |

# Audit pack: live-81b6451851b31881cf772e133d7e607f

SHA-256 is of the original body in the bucket; the files in records/ are redacted and do not hash to it.

| seq | state | time | SHA-256 of the stored body | Object Lock |
|---|---|---|---|---|
| 0 | received | 2026-12-27T20:20:39.686Z | `df0d26cc3c6c6f450ac91aa13c1bcefbc4bc1148b8797a2fb7b4070a4f10fb92` | GOVERNANCE until 2027-01-03T20:20:39.781000+00:00 |
| 1 | decision | 2026-12-27T20:21:48.768Z | `e76ca05581414cc30587787238ceccda19e1d40fef2676208df54ca85e4882b4` | GOVERNANCE until 2027-01-03T20:21:48.838000+00:00 |
| 2 | outcome | 2026-12-27T20:21:51.399Z | `c9338140db8839f17283cd20fe80386998141f997539f4aa81ab3cda70a70c0e` | GOVERNANCE until 2027-01-03T20:21:51.406000+00:00 |

## Checks

- ok: hash chain, keys, checksums, Object Lock, one version per key

## Approval call in CloudTrail

- SendTaskSuccess at 2026-12-27T20:21:48Z by rl-approver, MFA false; MFA was not required for rl-approver in this run
