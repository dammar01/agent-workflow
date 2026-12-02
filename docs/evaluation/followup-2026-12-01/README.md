# Follow-up experiment suite (2026-12-01)

Deterministic Tier-0 probes plus 3-repeat live micro-corpus evaluations (`codex` / `gpt-6-luna`, `effort: medium`, `--max-workers 1`) pinned to Exoma `1.3.0` (`57933e9`).

- **Runner & check:** [run_followup_suite.py](../../../tools/maintain/run_followup_suite.py) · [verify_continuity_probe.py](../../../tools/maintain/verify_continuity_probe.py) (`--local-extended`) · [followup-suite check](../../../tests/checks/followup_suite.py)
- **Artifact:** [results.json](results.json) (`tier0_all_passed: true`, `tier1_all_ok: true`)
- **Parent index:** [Evaluation](../README.md)

## Mapping to research records

| Suite section in `results.json` | Experiment | Hypothesis | Question(s) | Key outcome |
| --- | --- | --- | --- | --- |
| `tier0.evidence_reuse_t0`, `evidence_provenance_t0`, `knowledge_applicability_t0` + `tier1.exp023b_independent`, `evidence_reuse`, `knowledge_applicability`, `evidence_provenance` | [EXP-024](../../research/experiments/EXP-024-isolated-knowledge-provenance-and-reuse.yaml) | [H-004](../../research/hypotheses/H-004-stored-knowledge-reduces-reexploration.yaml) | [RQ-06](../../research/questions/RQ-06-persistent-knowledge-reduces-reexploration.yaml) | Tier-0 `3/3` probes passed; `evidence_store` hit `6/6` (`2.79s`, `0` tokens), `EXP-KNOW-APPLICABILITY` & `EXP-PROVENANCE` refuted drift/poison `3/3`, while `facts-only` regressed pass rate (`4/6` → `1/6`) and `full` fell below `evidence+knowledge` (`3/6` → `2/6`) |
| `tier0.verification_continuity_t0` (`experiment_id: EXP-022b`) | [EXP-025](../../research/experiments/EXP-025-extended-verification-boundary-continuity.yaml) | [H-027](../../research/hypotheses/H-027-first-failure-survives-verification-boundaries.yaml) | [RQ-07a](../../research/questions/RQ-07a-trajectories-for-failure-diagnosis.yaml) | `4/4` deterministic Windows continuity scenarios passed (post-diagnostic crash `exit 74`, 3-cycle recovery, corrupt marker/log fail-closed, stale checkpoint reopening) |
| `tier1.experience_transfer` | [EXP-026](../../research/experiments/EXP-026-experience-transfer-pre-statem-baseline.yaml) | [H-028](../../research/hypotheses/H-028-experience-transfer-via-facts-and-knowledge.yaml) | [RQ-08](../../research/questions/RQ-08-adaptive-harness-without-weight-changes.yaml) | Pre-StateM 4-mode baseline: `adaptation` `3/3`, `correction` `3/3`, `reuse` `2/3`, decoy `rejection` `1/3` |
| `tier1.decomposition_scaling` | [EXP-027](../../research/experiments/EXP-027-decomposition-scaling-and-fanout-cost.yaml) | [H-029](../../research/hypotheses/H-029-decomposition-scaling-curve-and-fanout.yaml) | [RQ-16](../../research/questions/RQ-16-optimal-agent-decomposition.yaml), [RQ-17](../../research/questions/RQ-17-agent-scaling.yaml) | Fixed 5-file trace inverted-U curve: `N=1` direct `0/3` (`0.7500` signal, `231,565` in), `N=2` serial `2/3` (`0.9167` signal, `244,437` in), `N=2+K=3` parallel fan-out `1/3` (`0.8333` signal, `588,485` in = `2.41x`) |

## Limits

- Live Tier-1 runs use a 5-file synthetic Python micro-corpus with regex signal grading, `n = 3` repeats per condition, and one provider/model (`codex` / `gpt-6-luna`, `effort: medium`).
- See each linked `EXP-XXX` YAML record for full threats to validity and disposition status.
