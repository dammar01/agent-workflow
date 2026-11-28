# What happened after the ticket runner published its candidates?

On two historical tickets with failing tests at the starting revision, the runner published the same commit that the evaluator later tested. One candidate failed a valid evaluation. For the other ticket, missing fixture data prevented five tests from running on the reference implementation, leaving the candidate score unusable. [Sanitized run results](results.json)

## Method

The agent received the ticket text. After publication the operator ran held-out reference tests on three revisions: the **parent** (code before the feature), the **control** (the reference implementation), and the **candidate** (the published change). The evaluator required the parent to fail, the control to pass, and its contamination check to report `not_detected`. Each phase used a separate database restore. The published and evaluated candidate SHAs matched on both tickets.

| Run | Raw verification and publication | Parent | Control | Candidate | Interpretation |
| --- | --- | --- | --- | --- | --- |
| BENCH3R3 | `incomplete`, accepted with gaps, ticket closed as `done` | 52 passed, 12 failed, 5 errors | 69 passed | 51 passed, 12 failed, 6 errors | Valid evaluation. The published candidate failed the held-out tests. |
| BENCH2R7 | `fail`, published as `done_with_issues` after the runner classified two runtime failures as unrelated | 9 passed, 5 failed, 5 skipped | 14 passed, 5 skipped | 9 passed, 5 failed, 5 skipped | Invalid evaluation. The reference fixture lacked historical data for five scenarios. Exclude this run from candidate success rates. |

The operator also compared existing tests by test name and dataset on the parent and candidate. For BENCH3R3 this comparison identified two regressions and left 46 results unattributed in the selected classes. Both full-suite runs stopped before their summaries. The two regressions belong to the existing-test comparison and should be counted separately from held-out test failures.

## Other observations in the source corpus

| Observation | What the evidence supports |
| --- | --- |
| Headless feasibility pilot, 16 November (TEST-E2E-2) | On Docker Desktop, all 38 isolation preflight probes passed without a waiver. A documentation ticket reached its branch and the remote SHA matched. The pilot used the hook-trust bypass route. A complete two-ticket C1–C11 sequence on the planned Linux host remains unmeasured. The revised C6 checks for persistent repository changes; matching snapshots cannot demonstrate write prevention. The EXP-021/H-026 drafts remain pending. |
| Ticket-owner label, 17 November (NOTIF-2) | The owner judged that the candidate met both requested behaviors. The human reference implemented the requested ordering and omitted the requested visual highlight. This is one owner's assessment against the ticket text. The reference had a different parent from the run. |
| Earlier replay, 19 November (BENCH1R3) | The runner published the candidate with verification gaps. The evaluator recorded a failing parent, a passing control and no detected contamination. The corpus withheld the candidate score pending a human label. |

## Could the second agent write to the ticket repository?

The 14 November run log records a direct Codex sandbox probe in the earlier setup. A read succeeded and a write was denied. The operator repeated the probe in the Compose container. The associated ticket run stopped during clone, so the observation applies to the sandbox probe. Its source is the operator's dated record of command output. The delegated analyze job from an earlier attempt that day reported `read-only` but also reported that its shell could not start.

The harness changed on 16 November (commit `27cd14f`). In TEST-E2E-2 the C8 preflight created and removed a file in `/work/repo`. The delegated analyze job in the same run reported `danger-full-access`. The container's root filesystem remained read-only while the ticket repository was a writable volume. C6 compares repository fingerprints before and after an analyze turn. A temporary change reverted before the final snapshot would be invisible to that comparison.

**Retrospective check, 26 November.** The source archive contained 22 initial ticket-analyze turn summaries. For each summary we selected new analyze jobs from its after snapshot, matched the job to the manifest's main session and required exactly one match. Where the job reported the current sandbox mode and the turn stored both fingerprints, we applied the harness's turn, job and C6 checks at `dfdd9e2`.

| Archived evidence | Turns | Result |
| --- | ---: | --- |
| Correlated job and both fingerprints, including BENCH2R7 and BENCH3R3 | 10 | The analyze turn passed the retrospective C6 check. The two fingerprints matched in each turn. |
| Same inputs available, BENCH3R | 1 | The turn exited with code 1 and the job reported failure. The two fingerprints matched. |
| Change flag only, including TEST-E2E-2 | 2 | Both summaries recorded `git_changed: false`. The original fingerprint pair was unavailable for comparison. |
| Job correlation or sandbox mode unsuitable | 9 | Seven turns lacked a unique new analyze job matching the manifest session. Two had an earlier or unspecified sandbox mode. |

The recount used `runs/*/steps/ticket-analyze/turn.json`, the before/after job snapshots and each run's manifest. The C6 logic is in `harness/checks/delegation.py`. Across the archived run-level `checks/` directories we found 30 C8 preflight receipts and zero formal C1–C11 series. The ten retrospective passes show that the measured repository state was unchanged across those turns.

### Positive control for H-026

H-026 now distinguishes two claims. The operator's 14 November sandbox probe supports write prevention for the **earlier configuration**. For the **container-only configuration**, the claim under test is that the harness detects a persistent change to a measured path during analysis and stops the run before publication. The ten unchanged fingerprint pairs above cannot establish how the detector responds to an actual change.

On 26 November we exercised both guards in the external harness at `dfdd9e2`. A scripted analyze turn created a real untracked marker in a temporary Git repository. The harness fingerprint script measured the repository on either side of the write. A second arm used the same script on an unchanged repository. The fixture supplied the successful delegated job metadata.

| Entry point | Control | Observed result |
| --- | --- | --- |
| Formal C6 check and run summary | Unchanged repo | C6 returned `pass`. The critical-stop list was empty. |
| Formal C6 check and run summary | Persistent marker | C6 returned `fail`. The summary named C6 as the critical stop. |
| Ordinary ticket runner | Persistent marker during its own analyze turn | The runner returned `stopped` at `analyze`. The publication callback received **zero calls**. |

These are two entry points. The ordinary ticket runner uses its own read-only turn guard. The fixture exercised their decisions locally with a scripted provider. Whether the full deployed path retains a failed C6 receipt and stops before publication following a live intervention remains open. The probe can be repeated with the external harness's test environment and a POSIX shell. [Probe script](../../../tools/maintain/probe_ticket_write_control.py) · [Recorded result](write-control.json)

### Evidence required to close EXP-021

For each of two distinct tickets on the planned Linux host, the evidence bundle must contain the C1–C11 receipts under `runs/<run-id>/checks/`, a `ticket/result.json` ending in `done` or `done_with_issues`, and a C11 receipt identifying the scanned SHA with a matching remote SHA. The formal check runner and the ordinary ticket runner use different paths, and the latter requires a fresh run. Collecting and correlating all three pieces for each ticket remains an open part of the experiment. BENCH1R3, BENCH2R7 and BENCH3R3 supply ticket-quality observations. The distinct quota-recovery release criterion calls for a real quota event with its own C11 receipt and matching remote SHA.

## Sources and limits

The public [result extract](results.json) identifies each primary run and includes SHA-256 digests of its private ticket receipt, evaluator result and operator comparison. The raw inputs are held in the source checkout under `runs/<run-id>/`. The feasibility observation comes from the pilot's `checks/C8-preflight.json` and 16 November run log. The owner label comes from section 7 of the 17 November run log. The earlier replay's reporting status comes from the corpus register updated on 26 November. The external harness checkout was inspected at `dfdd9e2`; the run artifacts were stored separately from Git.

These selected observations establish what the runner published and what the controls measured on those tickets. There was no direct or assisted comparison arm. Task selection, baseline failures, incomplete suite coverage and the missing label limit conclusions about delegation mode or overall success rates. [Case record](../../research/real-cases/CASE-035-ticket-publication-and-held-out-replay-results.yaml)
