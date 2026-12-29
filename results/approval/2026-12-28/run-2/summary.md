| | |
|---|---|
| Proposal | live-c08270da4967f5aa5c612136019bf72d |
| Origin | live |
| Action class and step | runbook_step, release_deleted_open_files (release-deleted-file) |
| Decision | approved |
| Outcome (decision / action / reason) | approved / executed / verified |
| Records | 6 (000-received ... 005-outcome); chain verified by tools/audit_pack.py |
| Time to decision | 1025.5 s |
| Approval call in CloudTrail | SendTaskSuccess, MFA false |
| SSM commands for this proposal | 3 |
| Reviewed by the owner on | 2026-12-29 |

# Audit pack: live-c08270da4967f5aa5c612136019bf72d

SHA-256 is of the original body in the bucket; the files in records/ are redacted and do not hash to it.

| seq | state | time | SHA-256 of the stored body | Object Lock |
|---|---|---|---|---|
| 0 | received | 2026-12-28T15:46:56.167Z | `1f42d22be7f4392e0d16c31ac4904b0c6bb63aa0fa9c0a55fb822ffca8feeb4c` | GOVERNANCE until 2027-01-04T15:46:58.682000+00:00 |
| 1 | decision | 2026-12-28T16:04:01.657Z | `02ad06ef0a42759d99d8db53d4435ac0ac15bdce9e4848121bd6af17f66d780b` | GOVERNANCE until 2027-01-04T16:04:04.418000+00:00 |
| 2 | dry-run | 2026-12-28T16:04:14.758Z | `cc7c08942b1e6ae7b13fdf4b594025b1aae78032b7075af1ee68d2bf80fed932` | GOVERNANCE until 2027-01-04T16:04:14.862000+00:00 |
| 3 | execute | 2026-12-28T16:04:20.394Z | `3d733d7c1c665b87c47a56956aba0dc3fa4e75c328077b89de40de283be6858d` | GOVERNANCE until 2027-01-04T16:04:20.400000+00:00 |
| 4 | verify | 2026-12-28T16:04:25.894Z | `a62af054178f26b521e6ff7d5c98f9c913bfc11921ec0e5ba19edbb6422d4e22` | GOVERNANCE until 2027-01-04T16:04:25.925000+00:00 |
| 5 | outcome | 2026-12-28T16:04:26.078Z | `8aa1d4a58e6fb52a9f72f95899d214c08d997f0e42d9047adea32faca33eda83` | GOVERNANCE until 2027-01-04T16:04:26.085000+00:00 |

## Checks

- ok: hash chain, keys, checksums, Object Lock, one version per key

## Approval call in CloudTrail

- SendTaskSuccess at 2026-12-28T16:04:01Z by rl-approver, MFA false; MFA was not required for rl-approver in this run
