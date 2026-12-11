# Research closure audit, 2026-12-11

This audit asks whether each recorded experiment in two lines of work still holds:

- native Claude Code vs Exoma (RQ-01);
- persistent knowledge and experience transfer (RQ-06, RQ-08).

It re-reads the stored data and recomputes from it. It runs no new experiment and adds no
EXP or H record.

Exoma `1.4.1` was staged the same day ([receipt](../exoma-staging-2026-12-11/README.md)). Every
experiment below keeps the runtime it ran against, and v1.4.1's change to Claude token
accounting does not touch these figures. The reason is that the collectors read the
transcripts themselves and do not import Exoma.

Three statuses are kept apart:

- **outcome**: the result against the hypothesis's own success criteria;
- **validation status**: how far the sources have been checked;
- **question status**: whether the whole research question is answered.

This audit changes only the second. Data: [recount-exp035-039.json](recount-exp035-039.json),
[sidecar-audit.json](../paired-1.3.3-vs-1.4.0/sidecar-audit.json).

## 1. Native Claude Code vs Exoma 1.4.0 (EXP-035 to EXP-039)

**Recount.** The five experiments were collected again offline:

- `collect.py --force --skip-regression` for EXP-035, and
  `collect_multiturn.py --config <tasks file> --force` for the others;
- no provider was called, and the stored regression results were kept;
- outputs were compared field by field with a copy taken first.

Result:

- 146 files compared, 0 existing values changed.
- The newer collector only adds `lines_added`, `lines_removed` and `agent_commits`.
- Every scheduled run is present exactly once: 24, 12, 6, 3 and 18 runs.
- EXP-039's 4 invalid first attempts (the answering model ran out of credits) are kept apart.
- The headline figures in each record match. These include:
  - EXP-035's ratios, grader agreement and kappa, and its summed totals;
  - the plan decisions in EXP-037 and EXP-038 (3 of 6, and 5 of 6 first plans, `clarify`).

The recount repeats the same collector over the same transcripts. It shows that the figures can
be reproduced from the stored data. It does not independently check the collector's accounting.
On that basis EXP-035 to EXP-039 and H-032 to H-036 moved from `not_validated` to `observed`.
Their outcomes are unchanged.

All arms ran Claude Code 2.1.340 with Opus 5.5 as the main model. The Exoma arm used Exoma 1.4.0
(`dbc21fcc`) with a Sonnet 5.5 second agent. Medians per cell; n = 3 per cell.

| Exp. | Task kind | Acceptance native / Exoma | Opus tokens, Exoma ÷ native | Total cost, Exoma ÷ native | Wall min., native / Exoma | Human or simulated input | Outcome |
| --- | --- | --- | --- | --- | --- | --- | --- |
| EXP-035 | One headless turn: 2 analysis tasks, 2 plan tasks | blind quality: Exoma never more than 1 point below native on any task, under both graders | 0.90, 0.65 (analysis); 2.41, 2.62 (plan) | 1.86, 1.91, 2.64, 2.31 | 1.0–1.7 / 2.5–4.2 | none | H-032 rejected |
| EXP-036 | Implementation over two sessions (S1), one session (S2) | 3/3 / 3/3 | 1.64, 1.68 | 2.03, 1.63 | 43 / 14, 24 / 7 | scripted turns | H-033 rejected |
| EXP-037 | Seven-step user-led session, questions left unanswered | 3/3 / 1/3 | 0.84 | 1.15 | 57 / 15 | 3 of 6 Exoma plans asked a question; none answered, so `execute` was refused | H-034 rejected |
| EXP-038 | Same session, Exoma's questions answered (vs EXP-037 native) | 3/3 / 3/3 | 1.37 | 1.70 | 57 / 23 | 5 answers by a Codex model acting as the user | H-035 rejected |
| EXP-039 | Short human-style requests: bug from a symptom (R1), cross-module fix (R2), small feature (R3) | 3/3 / 3/3 each | 2.15, 0.75, 0.97 | 2.30, 0.93, 1.29 | 34 / 11, 48 / 14, 37 / 12 | questions answered by a Codex model: native 2, Exoma 3 | H-036 inconclusive |

What else to keep with the table:

- EXP-037 counts a refused `execute` as governance working, not as a failed implementation. It
  is also why Exoma's tokens fell there.
- EXP-038 is a follow-up under different conditions, not a re-run of EXP-037. The answers came
  from a model playing the user, not from a person.
- EXP-039's primary metric was changed from `total_cost_usd` to `opus_processed` after 6 of 18
  runs, and its scope figures were added after the first block. The scope difference (native
  changed 35–445 lines and committed on its own in 4 of 9 runs; Exoma changed 30–168 lines and
  made no commit) is exploratory, not confirmatory.
- Wall time includes the simulated user's turns and differs in kind between the one-turn and
  the multi-turn designs.

## 2. Persistent knowledge and experience transfer

Each figure was checked against the data file its record names.

| Exp. | Runtime | Data checked | Recorded figures | Match | Bound |
| --- | --- | --- | --- | --- | --- |
| EXP-023 | 1.3.0 | `exp023-knowledge-2026-11-30/` | real 0/9, 0/9, 1/9; synthetic 2/4, 4/4, 3/4 | yes | real pass rate low; citation shortcut in one project |
| EXP-024 | 1.3.0 | `followup-2026-12-01/results.json` | arms 4/6, 1/6, 3/6, 3/6, 3/6, 2/6; evidence reuse 6/6 at 2.79 s and 0 tokens; provenance and applicability 3/3 | yes | exact-context reuse works; reused answers still passed only 3/6 and 2/6; injected facts cut pass rate |
| EXP-026 | 1.3.0 | same file | reuse 2/3, decoy rejection 1/3, adaptation 3/3, correction 3/3 | yes | pre-StateM baseline, micro-corpus |
| EXP-028 | 1.3.3 | `followup-1.3.3-rebaseline/exp023b.json` | 5/6, 5/6, 5/6, 6/6, 6/6, 5/6 | yes | runtime and harness changed together |
| EXP-029 | 1.3.3 | `exp023-7proj-2026-12-06/results.json` | 8/21, 7/21, 10/21 | yes | the 9 of 77 failed calls come from a checkpoint no longer kept: not independently reproducible |
| EXP-030 | 1.3.3 | `followup-1.3.3-rebaseline/experience_transfer.json` | 2/3, 3/3, 3/3, 3/3 | yes | workspace isolation and the rejection prompt changed with the runtime: not a runtime comparison |
| EXP-031 | 1.4.0 cand. `05b9d25` | `decay-calibration-2026-12-09/results.json` | 2,871 replayed calls from 22 projects | yes | counterfactual replay: citation precision, not answer correctness |
| EXP-032 | 1.4.0 cand. `dbc21fcc` | `followup-1.4.0-rerun/exp023b.json` | baseline 4/6, other five arms 6/6, 0 failed calls | yes | intervals overlap at n = 6 |
| EXP-033 | 1.3.3 | `stage2-probes/results.json` | weak cache served (`hit`) 3/3 at 0 tokens, passed 0/3 | yes | one handcrafted stub |
| EXP-034 | 1.4.0 cand. `dbc21fcc` | `stage2-1.4.0-rerun/a2b.json` | weak cache refused (`low_quality`) 3/3, fresh delegation passed 3/3 | yes | the same single stub |
| EXP-040 | 1.3.3 vs 1.4.0 cand. | reports, checkpoints and codex rollouts | 18, 16, 12 compared pairs; sign p 1.0, 0.5, 0.625 | yes; strict audit below | sandbox confound (CASE-037), lenient sidecar check |

Technical failures stay apart from task failures wherever the data records them. EXP-032 records
0 failed calls. EXP-040's 4 failed calls per build were sandbox failures, and each was repeated.
In EXP-029, the failed calls cannot be separated from task results without the lost checkpoint.

**EXP-040 strict sidecar audit (post-hoc sensitivity).**

- All 134 checkpoint calls that started a codex session were matched to their rollouts by exact
  token totals; the other 8 of 142 are reuse hits with no session.
- A read was counted only when a call naming a sidecar file ran and no error named that file as
  missing.
- Every session that attempted the sidecars failed its first call (relative path or sandbox
  launch). Every recovery used an absolute path.
- Three lenient reads were not reads, all `full-knowledge`: the `PA` warmup and one `PA` task on
  1.4.0, and one `PC` task on 1.3.3. The `PA` warmup removes all six `PA` pairs.
- Under the strict criterion `baseline` and `memory` are unchanged.
- `full-knowledge` falls from 12 to 5 compared pairs (2 vs 3, p 1.0).
- The outcome stays inconclusive.
- `applied` and `misapplied` were not assessed. They need a judgement of each answer against its
  sidecar; no rule for that was declared before the results; and the sidecar files no longer
  exist.

Details: [paired README](../paired-1.3.3-vs-1.4.0/README.md#strict-sidecar-audit-post-hoc-sensitivity-2026-12-11).

## 3. Where the research stands

**Shown technically (mechanism tests, deterministic or near-deterministic):**

- Exact-context evidence reuse hits under a matching context and misses or re-delegates on task
  and line changes (EXP-024).
- Provenance and applicability gates refute adjacent drift and poisoned claims on the
  micro-corpus (EXP-024).
- The 1.4.0 quality gate refuses the weak cache that 1.3.3 served (EXP-033, EXP-034).
- Plan approval works as a gate: `execute` without a `proceed` plan is refused (EXP-037).
- The v1.4.1 host behaviour checked in the staging receipt, within that receipt's bounds.

**Observed in agent evaluations (small n, recountable, not validated):**

- Exoma's premium-model saving depends on the task. Some analysis tasks and some short requests
  use fewer Opus tokens. Plan-and-edit and implementation work use more.
- Total API-equivalent cost with a Sonnet second agent was higher in every comparison but one.
- Exoma runs finished faster in wall time in the multi-turn designs. They stayed narrower in
  scope on short requests.
- Unanswered clarifying questions stopped work (EXP-037). Answering them restored acceptance at
  a higher cost (EXP-038).
- Injected facts can lower pass rate (EXP-024), and zero-token reuse can serve a wrong answer
  (EXP-033).
- Experience transfer showed adaptation and correction on a micro-corpus (EXP-026, EXP-030).

**Not yet concluded:**

- The net engineering value of external exploration (RQ-01). Quality, cost, latency, scope and
  human input point in different directions by task, and no single measure combines them.
- Whether persistent knowledge improves later behaviour on real projects (RQ-06). The
  real-project runs are small, sandbox-disrupted and inconclusive.
- A longitudinal outcome-to-update loop.
- General adaptive learning and transfer to real repositories (RQ-08).

**Claims these results do not support:**

- That Exoma saves tokens or money in general. It did so only on some task kinds, and total cost
  was usually higher.
- That stored or injected knowledge improves reasoning quality. Fact injection hurt in EXP-024,
  and real-project differences are within noise.
- That 0 tokens on a reuse hit means a correct answer.
- That Exoma 1.4.0 matches or beats 1.3.3 on real projects. EXP-040 is inconclusive, and its
  `full-knowledge` evidence is thinner than first reported.
- That EXP-030 shows a runtime improvement in decoy rejection.
- That passing staging validates any research claim.
- That changes in Claude token totals across the v1.4.1 boundary are changes in usage.

RQ-01, RQ-06 and RQ-08 stay `unanswered`. Each gained a dated update in its notes.

## Not independently reproducible

- EXP-029's 9 of 77 failed calls: their checkpoint is not kept.
- EXP-037's count of refused executions was not re-counted separately from the run files.
- The EXP-035 to EXP-039 recount uses the same collector code as the original. No second
  implementation checked its arithmetic.
- EXP-040's sidecar contents: the workspaces were removed, so whether a read sidecar was used
  cannot be re-checked.
- Every raw input above stays on the maintainer's machine (transcripts, checkpoints, codex logs,
  private sources). This folder holds only derived, masked figures.
