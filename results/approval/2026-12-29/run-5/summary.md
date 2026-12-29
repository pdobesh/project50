| | |
|---|---|
| Proposal | live-131883006b52c33875275599bcd1cbde |
| Origin | live |
| Action class and step | runbook_step, release_deleted_open_files (release-deleted-file) |
| Decision | timeout |
| Outcome (decision / action / reason) | timeout / none / timeout |
| Records | 2 (000-received ... 001-outcome); chain verified by tools/audit_pack.py |
| Time to decision | 123.1 s (000 to outcome, a timeout) |
| Approval call in CloudTrail | none (no decision was made) |
| SSM commands for this proposal | 0 |
| Reviewed by the owner on | 2026-12-29 |

# Audit pack: live-131883006b52c33875275599bcd1cbde

SHA-256 is of the original body in the bucket; the files in records/ are redacted and do not hash to it.

| seq | state | time | SHA-256 of the stored body | Object Lock |
|---|---|---|---|---|
| 0 | received | 2026-12-29T09:26:13.300Z | `7b027cfc8899ab965be4285dad53de16330de7cee8fd195a1ce618f886c67d90` | GOVERNANCE until 2027-01-05T09:26:15.882000+00:00 |
| 1 | outcome | 2026-12-29T09:28:16.379Z | `ee60ad0a2145b8b82261f991dcad28211554fa8cc93e4920d021a179f1f2a29e` | GOVERNANCE until 2027-01-05T09:28:16.479000+00:00 |

## Checks

- ok: hash chain, keys, checksums, Object Lock, one version per key

## Approval call in CloudTrail

- no decision record (a timeout or an invalid request): no approval call to look for
