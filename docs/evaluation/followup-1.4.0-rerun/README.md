# Six-arm knowledge re-run on Exoma 1.4.0, 2026-12-09

Runtime under study: Exoma `1.4.0` candidate `dbc21fcc` (the `pyproject.toml` pin; the export
carries no pin, so it is taken from the run time, after the commit that staged it). Results:
[exp023b.json](exp023b.json). Research record:
[EXP-032](../../research/experiments/EXP-032-knowledge-arm-rerun-on-exoma-1-4-0.yaml).

## Method

Same tasks, arms and grading as the 1.3.3 re-run (EXP-028, `followup-1.3.3-rebaseline/exp023b.json`);
later harness commits added only a budget guard, extra export fields and a Tier-0
`context_changed` check. `codex` / `gpt-6-luna`, `effort: medium`, five-file micro-corpus,
2 tasks x 3 repeats per arm.

```text
uv run python tools/maintain/run_followup_suite.py --experiments exp023b_independent --provider codex --model gpt-6-luna --effort medium --max-workers 1 --repeats 3 --max-tokens 4500000 --checkpoint <local> --output-json <local> --export docs/evaluation/followup-1.4.0-rerun/exp023b.json
```

An earlier attempt the same day stopped at a 3,000,000-token budget guard after 49 calls and
wrote no export; it is not counted. The counted run made 54 calls (3,450,615 input+output tokens).

## Results

| Arm | Pass (CI95) | Signal | Mean s | Input tokens | Reuse |
| --- | --- | ---: | ---: | ---: | --- |
| `baseline` | 4/6 ([0.3, 0.9032]) | 0.9028 | 35.46 | 580,225 | no_prior 6 |
| `facts-only` | 6/6 ([0.6097, 1.0]) | 1.0 | 34.11 | 533,832 | no_prior 6 |
| `evidence-only` | 6/6 | 1.0 | 3.22 | 0 | hit 6 |
| `knowledge-only` | 6/6 | 1.0 | 33.79 | 517,112 | no_prior 6 |
| `evidence+knowledge` | 6/6 | 1.0 | 8.96 | 94,808 | hit 5, stale 1 |
| `full` | 6/6 | 1.0 | 3.12 | 0 | hit 6 |

## Limits

- Six evaluations per arm; the `baseline` interval overlaps every other arm.
- The single `stale` lookup in `evidence+knowledge` was not traced.
- Synthetic micro-corpus and one provider/model.
