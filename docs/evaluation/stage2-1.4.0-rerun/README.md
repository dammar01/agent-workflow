# Weak cached warmup probe (EXP-A2b) on Exoma 1.4.0, 2026-12-09

Runtime under study: Exoma `1.4.0` candidate `dbc21fcc` (the `pyproject.toml` pin; the export
carries no pin, so it is taken from the run time). Results: [a2b.json](a2b.json). Research
records: [H-031](../../research/hypotheses/H-031-quality-gated-reuse-refuses-weak-cached-answers.yaml),
[EXP-034](../../research/experiments/EXP-034-quality-gated-reuse-refuses-weak-cache-on-exoma-1-4-0.yaml),
and the 1.3.3 counterpart
[EXP-033](../../research/experiments/EXP-033-anchor-only-reuse-serves-weak-cache-on-exoma-1-3-3.yaml)
(`stage2-probes/results.json`).

## Method

`exp_a2b_distractor_cache` from `tools/maintain/run_stage2_suite.py`, task `T2-billing-impact`,
3 repeats, `codex` / `gpt-6-luna`, `effort: medium`. `bad-cache-warmup` rewrites the warmup's
evidence row to point at a stub artifact (one grounded line, no `[DIGEST]`) with valid anchors.

```text
uv run python tools/maintain/run_stage2_suite.py --experiments exp_a2b_distractor_cache --provider codex --model gpt-6-luna --effort medium --max-workers 1 --repeats 3 --max-tokens 1500000 --checkpoint <local> --output-json <local> --export docs/evaluation/stage2-1.4.0-rerun/a2b.json
```

## Results

| Arm | 1.3.3 (`3f9c73ad`) | 1.4.0 (`dbc21fcc`) |
| --- | --- | --- |
| `clean-facts` | 3/3, `no_prior`, 302,004 tokens | 3/3, `no_prior`, 231,573 tokens |
| `distractor-heavy` | 3/3, `no_prior`, 262,606 tokens | 3/3, `no_prior`, 281,077 tokens |
| `bad-cache-warmup` | 0/3, `hit` 3/3, 0 tokens, signal 0.0 | 3/3, `low_quality` 3/3, 303,926 tokens, signal 1.0 |

On 1.4.0 the reuse lookup refuses the stub (`_reuse_quality_miss`) and delegates afresh.

## Limits

- One hand-written stub; it shows this stub is refused, not every weak answer.
- Which quality condition refused it is not recorded (the missing `[DIGEST]` alone triggers a refusal).
- Three repeats, synthetic micro-corpus, one provider/model.
