# Paired knowledge & memory evaluation — EXP-023 (2026-11-30)

Paired 3-arm comparison (`baseline`, `memory`, `full-knowledge`) measuring `fact_store`, `evidence_store`, and Git-tracked `docs/project-knowledge/` under per-task isolated sessions (`provider_resumed = 0` in warmed arms) on Exoma `1.3.0` (`codex` / `gpt-6-luna`, `effort: medium`).

- **Research records:** [EXP-023](../../research/experiments/EXP-023-fact-evidence-knowledge-task-outcomes.yaml) · [H-004](../../research/hypotheses/H-004-stored-knowledge-reduces-reexploration.yaml) · [RQ-06](../../research/questions/RQ-06-persistent-knowledge-reduces-reexploration.yaml)
- **Factorial isolation follow-up:** [EXP-024](../../research/experiments/EXP-024-isolated-knowledge-provenance-and-reuse.yaml) in [followup-2026-12-01](../followup-2026-12-01/README.md)
- **Runner & check:** [run_knowledge_exp.py](../../../tools/maintain/run_knowledge_exp.py) · [knowledge-exp test suite](../../../tests/checks/knowledge_exp.py)
- **Parent index:** [Evaluation](../README.md)

## Artifacts and summary

| File | Scope | Key results |
| --- | --- | --- |
| [synthetic-results.json](synthetic-results.json) | 6-file Python fixture, `n = 4` tasks per arm | Pass rate: `baseline` `2/4` (`44.18s`, `415,286` input tokens), `memory` `4/4` (`38.63s`, `352,721` tokens, `6` facts injected), `full-knowledge` `3/4` (`38.10s`, `333,155` tokens, `12` facts injected); `0` evidence reuse hits |
| [results.json](results.json) | Masked 3 private projects (`PA`, `PB`, `PC`), `n = 9` tasks per arm (`export.schema: 1`) | Pass rate: `baseline` `0/9` (`mean_file_coverage: 0.6111`, `68.88s`, `2,047,160` tokens), `memory` `0/9` (`mean_file_coverage: 0.9444`, `53.35s`, `1,238,814` tokens, `3/9` reuse hits), `full-knowledge` `1/9` (`mean_file_coverage: 0.6111`, `53.59s`, `1,186,145` tokens, `1/9` reuse hit, `PC` citation-shortcut failure) |

## Limits

- Real-project inputs (`PA`, `PB`, `PC`) and per-call logs remain private on the maintainer's machine and are recountable only there ([CONTRACT.md](../../research/CONTRACT.md) §15).
- Auto-derived regex signal checks and `n = 1` run per task; `PC` `full-knowledge` diagnosis showed ungrounded knowledge shortcuts (`certified_citations_total: 0`).
