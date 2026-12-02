# Verification boundary continuity (2026-11-26)

Deterministic replay testing whether a recorded verification failure survives process interruption and diagnostic handoff across verification boundaries.

- **Research records:** [EXP-022](../../research/experiments/EXP-022-first-failure-at-verification-boundaries.yaml) · [H-027](../../research/hypotheses/H-027-first-failure-survives-verification-boundaries.yaml) · [RQ-07a](../../research/questions/RQ-07a-trajectories-for-failure-diagnosis.yaml)
- **Follow-up on Exoma `1.3.0`:** [EXP-025](../../research/experiments/EXP-025-extended-verification-boundary-continuity.yaml) in [followup-2026-12-01](../followup-2026-12-01/README.md) (`verification_continuity_t0` / `EXP-022b`)
- **Runner:** [verify_continuity_probe.py](../../../tools/maintain/verify_continuity_probe.py)
- **Parent index:** [Evaluation](../README.md)

## Artifacts

| File | Scope | Summary |
| --- | --- | --- |
| [results.json](results.json) | Baseline Exoma `1.2.3` (`1c9d086`) reuse + post-`1.2.3` (`6bd48a3`) handoff on Windows / CPython `3.13.11` | `0/2` boundary conditions met: interrupted retry launched `0` times (`retry_reused: true`, `interruption_exit: 73`); handoff recorded `0/2` exact matches in `prepare` and `reviewer` projections despite `2` accessible logs and `2` open findings |
| [candidate.json](candidate.json) | Candidate wheels built from patched trees (`84f34e8` backport on `1c9d086`, `012df41` main on `6bd48a3`) | `2/2` conditions met: both `normal` and `loss` (`exit 73`) retries launched `B` once (`retry_status: failed`, `retry_reused: false`), unrelated reuse held, and `handoff` matched `2/2` in both `prepare` and `reviewer` projections |

## Limits

- Controlled Windows subprocess fixtures with fixed provider review text; live host transport, job recovery, and a live reviewer were not exercised.
- Temporary raw probe logs are cleaned after each run; wheel SHA-256 and tree digests are retained in the JSON receipts.
