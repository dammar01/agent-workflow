# Supplemental 7-project EXP-023 evaluation — Exoma 1.3.3 (2026-12-06)

Supplemental masked real-project cohort (`PA`–`PG`, `n = 21` tasks per arm across 7 single-project runs, `codex` / `gpt-6-luna`, `effort: medium`) on Exoma `1.3.3` (`3f9c73ad`), merged via `tools/maintain/run_knowledge_exp.py --merge` with `--checkpoint` call accounting.

- **Prior 3-project Exoma 1.3.0 cohort:** [EXP-023 (2026-11-30)](../exp023-knowledge-2026-11-30/README.md) · [EXP-023 research record](../../research/experiments/EXP-023-fact-evidence-knowledge-task-outcomes.yaml) · [RQ-06](../../research/questions/RQ-06-persistent-knowledge-reduces-reexploration.yaml)
- **Runner & checks:** [run_knowledge_exp.py](../../../tools/maintain/run_knowledge_exp.py) · [knowledge-exp test suite](../../../tests/checks/knowledge_exp.py)
- **Merged export:** [results.json](results.json) (`export.schema: 1`, `projects_count: 7`)

## Pooled results (`n = 21` tasks per arm)

| Arm | Pass (95% Wilson CI) | Mean Signal | Mean FileCov | Mean Sec | Eval Input Tok | Cached Tok | Output Tok | Facts Inj | Ev Reused | Cert Cites | Eval Calls OK |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline` | `8/21` (`0.3810`, `[0.2075, 0.5912]`) | `0.5555` | `0.7381` | `66.54` | `5,298,236` | `4,564,864` | `54,582` | `0` | `0` | `591/631` | `20/21` |
| `memory` | `7/21` (`0.3333`, `[0.1719, 0.5463]`) | `0.6032` | `0.8333` | `56.44` | `3,772,881` | `3,189,760` | `43,607` | `57` | `3` | `627/650` | `19/21` (warm `5/7`) |
| `full-knowledge` | `10/21` (`0.4762`, `[0.2834, 0.6763]`) | `0.6349` | `0.7857` | `68.58` | `3,722,526` | `3,105,408` | `48,820` | `58` | `1` | `677/715` | `17/21` (warm `7/7`) |

By task kind (`diagnosis` `n = 14`, `near_repeat` `n = 7`):
- `diagnosis` pass rate: `baseline` `7/14` (`0.5000`), `memory` `4/14` (`0.2857`), `full-knowledge` `8/14` (`0.5714`).
- `near_repeat` pass rate: `baseline` `1/7` (`0.1429`), `memory` `3/7` (`0.4286`), `full-knowledge` `2/7` (`0.2857`).

## Call-level accounting (checkpoint)

From the paired 77-call JSONL checkpoint (`63` eval + `14` warmup calls across `PA`–`PG`):
- **Total calls:** `68/77` `ok=true` (`9` failed calls: `4` `explore`, `5` `analyze`; `baseline` eval `1` fail, `memory` eval `2` fail + warmup `2` fail, `full-knowledge` eval `4` fail + warmup `0` fail).
- **Total runtime & tokens (including warmups):** `5,782.53s` wall time, `15,805,609` input tokens (`13,492,096` cached), `182,129` output tokens, `14,047` reasoning tokens.

## Limits & interpretation

- **Overlapping pass-rate CIs & sample size:** 95% Wilson intervals overlap across all three arms at `n = 21`; differences support directional token/signal/citation gains (`-28.8%` to `-29.7%` eval input tokens, `+0.048` to `+0.079` mean signal, `591` → `677` certified citations) rather than statistically significant pass-rate separation.
- **Unexplained technical call failures (`9/77`):** 9 delegated calls returned `ok=false` (~`29–43s`, `0` tokens), disproportionately affecting `full-knowledge` (`4/21` eval failures, including `2/3` in `PD`) and `memory` warmups (`2/7` failures in `PC`, `PD`). The checkpoint recorded `ok`, latency, and token counters without raw error text; temporary workspaces were cleaned up at run end. Later result (2026-12-10, [CASE-037](../../research/real-cases/CASE-037-codex-windows-sandbox-confounds-real-project-runs.yaml)): these failures match a codex Windows sandbox failure in `%TEMP%` workspaces, and calls that returned may also have run without reading their sidecar facts and knowledge, which this run did not record; [EXP-040](../../research/experiments/EXP-040-paired-real-project-exoma-1-3-3-vs-1-4-0.yaml) repeats the comparison with that detected.
- **Provider session resumes & low reuse:** `provider_resumed_count` was `6` in `baseline`, `3` in `memory`, and `0` in `full-knowledge`; `evidence_reused_count` remained low (`3/21` in `memory`, `1/21` in `full-knowledge`).
- **Supplemental scope:** Runs were executed sequentially per project (`PA`–`PG`) rather than one combined multi-project batch; [RQ-06](../../research/questions/RQ-06-persistent-knowledge-reduces-reexploration.yaml) remains unanswered for longitudinal and multi-project causal generalization, and private inputs remain recountable on the maintainer machine only.
