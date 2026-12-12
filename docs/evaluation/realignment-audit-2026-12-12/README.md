# Realignment audit: EXP-024 to EXP-027 (2026-12-12)

Phase 0 of the research realignment (DEC-088, DEC-089). It re-reads four experiments the
realignment named against their records and the stored data, with the twelve audit items the
realignment asked for. No new experiment was run and no figure was recomputed; the 2026-12-11
closure audit ([README](../research-closure-2026-12-11/README.md)) already recounted EXP-024
and EXP-026, and EXP-025 and EXP-027 are read here from their records only.

All four ran on Exoma 1.3.0 through `tools/maintain/run_followup_suite.py` and count their
figures from [`followup-2026-12-01/results.json`](../followup-2026-12-01/results.json).

## What each experiment is

The realignment handoff described these experiments from an earlier summary. The records say:

| EXP | Handoff description | What the record tests |
| --- | --- | --- |
| [EXP-024](../../research/experiments/EXP-024-isolated-knowledge-provenance-and-reuse.yaml) | historical knowledge utilization | a six-arm factorial of `fact_store`, `evidence_store` and promoted knowledge, plus provenance and applicability probes |
| [EXP-025](../../research/experiments/EXP-025-extended-verification-boundary-continuity.yaml) | recovery feasible through the happy path | four deterministic fail-closed probes of verification continuity (crash, multi-cycle recovery, corruption, stale checkpoint); not strategy recovery |
| [EXP-026](../../research/experiments/EXP-026-experience-transfer-pre-statem-baseline.yaml) | historical knowledge effectiveness | a four-mode experience-transfer baseline (reuse, rejection, adaptation, correction) without a no-memory arm |
| [EXP-027](../../research/experiments/EXP-027-decomposition-scaling-and-fanout-cost.yaml) | N=2 beat N=2+K | a fixed-task decomposition curve: N=1 0/3, N=2 serial 2/3, N=2+K fan-out 1/3 at +140.8% input tokens |

## The twelve audit items

Items 1–2 and 9–12 are the record's own fields; items 3–8 are its `audit` block (schema 4).

| Item | EXP-024 | EXP-025 | EXP-026 | EXP-027 |
| --- | --- | --- | --- | --- |
| 1 Research question | RQ-06 | RQ-07a | RQ-08 | RQ-16, RQ-17 |
| 2 Hypothesis | H-004 | H-027 | H-028 | H-029 |
| 3 Configuration | Exoma 1.3.0; codex `gpt-6-luna`, effort medium, 1 worker, 3 repeats, graph leads off | Exoma 1.3.0; 0-token local fixture runner, no model | as EXP-024, fresh session per scenario | as EXP-024; Exoma arms on a 2-community graph, fan-out on for N=2+K |
| 4 Baseline | `baseline` arm: no facts, no prior evidence, no knowledge | none (deterministic probes of one build) | none (modes compared side by side) | `N1_direct`, a direct Codex call without Exoma |
| 5 Model and agent | codex `gpt-6-luna`; no Claude second agent | none | codex `gpt-6-luna` | codex `gpt-6-luna` |
| 6 Task dataset | 5-file synthetic micro-corpus; 2 tasks x 3 repeats per arm, plus probes | 4 hand-built Git fixtures | 4 hand-built scenarios x 3 repeats | 1 fixed task x 3 repeats per arm |
| 7 Evaluation criteria | file coverage + all regex signal groups; T1 matching calibrated; not stated as fixed before the run | all fail-closed assertions; not stated as fixed before | coverage + regex signals; not stated as fixed before | 100% coverage + 4 signal groups; not stated as fixed before |
| 8 Raw results | stored: `results.json`; closure audit match | stored: `results.json`; not recounted | stored: `results.json`; closure audit match | stored: `results.json`; not recounted |
| 9 Metrics and analysis | pass rate, signal, duration, input tokens per arm | assertions passed per scenario | pass rate per mode | pass rate, signal, input tokens per arm |
| 10 Limitations | 4 threats in the record, incl. T2 prompt missing a signal group | 2 threats: synthetic corruption, no live crash | 2 threats: n=3, regex signals, no StateM ablation | 2 threats: one task, 5 files, 1 model |
| 11 Supported conclusions | evidence reuse at 0 tokens when context matches; probes 3/3; facts lowered pass rate on 1.3.0 only | fail-closed held 4/4 under injected failures | adaptation and correction 3/3; rejection 1/3 | N=2 serial best of three arms on this task |
| 12 Unanswered | whether the facts gap is variance (EXP-028: facts-only 5/6); larger repositories | live host crash; organic failure frequency | harness vs runtime cause of 1/3 rejection (EXP-030 points to harness) | larger repositories, modification tasks, more repeats |

## Variable isolation

- **EXP-024** isolates facts, evidence and knowledge by arm, but its 1.3.0 facts effect did not
  reproduce on 1.3.3 with a corrected prompt (EXP-028), so runtime and harness are confounded
  across the two runs.
- **EXP-025** isolates one injected failure per fixture by construction; it says nothing about
  an agent's strategy after a failed attempt.
- **EXP-026** does not isolate one variable: scenarios differ by task and seeded facts, and has no
  no-memory arm, so it cannot attribute an effect to historical knowledge.
- **EXP-027** varies decomposition but its arms also differ by wrapper, graph leads and policy.

## What this means for the workstreams

- WS-01 (historical knowledge): no experiment separates retention, retrieval and application.
  EXP-024 separates storage mechanisms; EXP-026 measures transfer modes; neither has a
  knowledge-off arm on real tasks. EXP-029 and EXP-040 (closure audit) remain the closest.
- WS-03 (adaptive recovery): **no experiment exists.** EXP-025 is verification continuity.
- WS-04 (efficiency): EXP-027 is one task on 5 files; EXP-035 to EXP-039 are the larger
  comparison and found no premium-load saving in the tested conditions.

## Limits of this audit

- EXP-025 and EXP-027 were read from their records; their figures were not recounted.
- Agent configuration is as recorded; the provider's model version is not pinned beyond its name.
- Audit fields were drafted from the records by an agent and checked against the schema; the
  maintainer's review of the migration's status proposals is pending.
