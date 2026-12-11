# Paired real-project comparison, Exoma 1.3.3 vs 1.4.0, 2026-12-10

Runtimes under study: Exoma `1.3.3` (`3f9c73ad`, through a `uv run --with` overlay) and the
`1.4.0` candidate (`dbc21fcc`, the `pyproject.toml` pin); each report records its build
(`exoma.version`, `exoma.commit`). Results: [results-1.3.3.json](results-1.3.3.json),
[results-1.4.0.json](results-1.4.0.json), and the task-by-task pairing [compare.json](compare.json).
Research records: [EXP-040](../../research/experiments/EXP-040-paired-real-project-exoma-1-3-3-vs-1-4-0.yaml),
[H-037](../../research/hypotheses/H-037-exoma-1-4-0-matches-1-3-3-on-real-projects.yaml),
[CASE-037](../../research/real-cases/CASE-037-codex-windows-sandbox-confounds-real-project-runs.yaml).

## Method

Three private projects (masked `PA`, `PB`, `PC`), six frozen tasks each (one `near_repeat`, five
`diagnosis`), arms `baseline`, `memory`, `full-knowledge`, `codex` / `gpt-6-luna`,
`effort: medium`. `PA` and `PB` were read from a frozen copy (fixed HEAD plus a copy of facts and
knowledge); `PC` was read live and its source fingerprint matched across both builds' runs. Per
project the two builds ran back to back in alternating order.

```text
uv run [--with "exoma @ git+https://github.com/dammar01/Exoma.git@3f9c73ad…"] python tools/maintain/run_knowledge_exp.py --mode real --projects-root <frozen root> --projects <name> --tasks-file <frozen tasks> --provider codex --model gpt-6-luna --effort medium --workspace-root <root outside %TEMP%> --max-tokens 9000000 --checkpoint <local> --output-json <local>
uv run python tools/maintain/run_knowledge_exp.py --merge <PA> <PB> <PC> --output-json results-<build>.json
uv run python tools/maintain/run_knowledge_exp.py --compare results-1.3.3.json results-1.4.0.json --output-json compare.json
```

A `memory`/`full-knowledge` call or warmup whose codex tool outputs showed no text from its
sidecars (`unread`), or that failed with a codex sandbox launch sign, was repeated up to twice
with the workspace's Exoma state restored (CASE-037). A pair is compared when both calls
returned and, in those arms, both read their sidecars after a warmup that did; a codex
`shell_fallback` stays in as a covariate. An earlier attempt is not counted: its detector
missed absolute-path and multi-file reads and `knowledge.json`, and two projects' sources
changed between the builds' runs.

## Results

Compared pairs, 1.3.3 (A) against 1.4.0 (B); deltas are B minus A per compared task.

| Arm | Compared / pairs | Excluded | Pass A | Pass B | A only | B only | Sign p | Signal Δ | Input tokens Δ |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline` | 18/18 | – | 7 | 7 | 3 | 3 | 1.0 | 0.000 | +17,464 |
| `memory` | 16/18 | `sidecar_unread` 2 | 11 | 9 | 2 | 0 | 0.5 | -0.062 | +17,731 |
| `full-knowledge` | 12/18 | `warmup_invalid` 6 | 6 | 8 | 1 | 3 | 0.625 | +0.056 | -9,301 |

Pairs without a `shell_fallback` on either side: `baseline` 5 (1 vs 1), `memory` 5 (5 vs 3,
p 0.5), `full-knowledge` 2 (2 vs 1) — too few to read. The 6 excluded `full-knowledge` pairs are
all `PB`: the 1.3.3 warmup failed to read its sidecars in three attempts (confirmed in the codex
logs). On the `near_repeat` task, `memory` reused (`hit`) on all three projects on both builds;
in `full-knowledge` 1.3.3 recorded `no_prior` / `hit` / `no_prior` and 1.4.0
`context_changed` / `context_changed` / `hit` for `PA` / `PB` / `PC`.

Per arm over all 18 tasks (Wilson 95%):

| Arm | 1.3.3 | 1.4.0 | Mean active input tokens 1.3.3 / 1.4.0 |
| --- | --- | --- | --- |
| `baseline` | 7/18 [0.203, 0.6138] | 7/18 [0.203, 0.6138] | 273,675 / 291,138 |
| `memory` | 12/18 [0.4375, 0.8372] | 10/18 [0.3372, 0.7544] | 266,929 / 284,518 |
| `full-knowledge` | 11/18 [0.3862, 0.797] | 13/18 [0.4913, 0.875] | 237,012 / 247,231 |

Call accounting from the local checkpoints (all attempts, warmups included):

| | 1.3.3 | 1.4.0 |
| --- | ---: | ---: |
| Calls (ok / failed) | 70 (66 / 4) | 72 (68 / 4) |
| Repeated attempts | 10 | 12 |
| Sidecars `read` / `unread` / `empty` | 36 / 12 / 18 | 37 / 13 / 18 |
| Sandbox `none` / `launch_failed` / `shell_fallback` | 14 / 15 / 37 | 14 / 14 / 40 |
| Input tokens (cached) | 16,316,254 (13,835,648) | 17,233,504 (14,468,096) |

`empty` calls are all `baseline`, which has no sidecar content by design; every failed attempt
was `sandbox_unavailable` and was repeated.

## Strict sidecar audit (post-hoc sensitivity, 2026-12-11)

The table above stays the result. This audit was defined after it was known, so it is a
sensitivity analysis, not a replacement. [sidecar-audit.json](sidecar-audit.json) is produced
offline from the two reports, the local checkpoints and codex's own rollout logs:

```text
uv run python tools/maintain/audit_sidecar_reads.py --report-a results-1.3.3.json --checkpoint-a <local 1.3.3 checkpoint> --report-b results-1.4.0.json --checkpoint-b <local 1.4.0 checkpoint> --output-json sidecar-audit.json
```

Every checkpoint call that ran a codex session was matched to its rollout by exact token totals
(input and cached input) under a workspace naming its arm: all 134 such calls matched, with 0
output-token mismatches. The other 8 of the 142 checkpoint calls are `near_repeat` reuse hits,
which start no session. A report row is tied to its call only when exactly one call has its
token totals, and a project's warmup is taken from the run its own sessions belong to. A call counts as a strict
`read` when a tool call that names `runtime/{leads,facts,knowledge}.json` ran (no sandbox launch
failure), returned JSON-looking output, and no error names that file as missing. The first
version of the rule also treated a bare "does not exist" in the output as a failure; reading the
logs showed 9 such calls had read knowledge whose own prose contains that phrase, so the rule
was narrowed to errors naming the file before any pair was recomputed. The experiment
workspaces, and with them the sidecar files, no longer exist, so the content of a read cannot be
re-checked.

Memory/knowledge-arm calls (warmups and retries included):

| | 1.3.3 | 1.4.0 |
| --- | ---: | ---: |
| Calls with a session / reuse hits | 48 / 4 | 50 / 4 |
| Strict `read` / attempted, not read | 35 / 13 | 35 / 15 |
| First sidecar call failed (relative path or sandbox launch) | 48 | 50 |
| Recovered by a later absolute-path read | 35 | 35 |
| Lenient `read` that is not a strict read | 1 | 2 |

Every session that attempted the sidecars failed its first call, and every recovery used an
absolute path. The three lenient-only reads are all `full-knowledge` calls: on 1.4.0 the `PA`
warmup and `PA` task 2, on 1.3.3 `PC` task 0. Each failed with path-not-found or a launch failure.
The `PA` 1.4.0 warmup is why all six `PA` `full-knowledge` pairs drop out below; `PC` task 0 is
the one task-level exclusion. The JSON lists both by project (`strict_only_exclusions`,
`lenient_only_reads`).

Compared pairs under the strict criterion (warmup and task call must both strictly read):

| Arm | Compared / pairs | Excluded | Pass A | Pass B | A only | B only | Sign p |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `baseline` | 18/18 | – | 7 | 7 | 3 | 3 | 1.0 |
| `memory` | 16/18 | `sidecar_unread` 2 | 11 | 9 | 2 | 0 | 0.5 |
| `full-knowledge` | 5/18 | `warmup_invalid` 6, `warmup_not_strictly_read` 6, `sidecar_not_strictly_read` 1 | 2 | 3 | 0 | 1 | 1.0 |

`baseline` and `memory` are unchanged. `full-knowledge` falls from 12 to 5 compared pairs, leaving
too few to read. The direction of the original conclusion (no detectable difference between the
builds) does not change; its evidence for `full-knowledge` is weaker than the original table
suggests. `served` beyond the tool output, `applied` and `misapplied` were not assessed: they
need a judgement of each answer against its sidecar, no such rule was declared before the
results were seen, and the sidecar files are gone.

Other local checkpoints from this comparison (`full`, `frz`, `paired`, `val2`, `mini`, and an
`old-run1` copy) belong to earlier or partial attempts described under Method. They are not
part of the compared pairs.

## Limits

- 12-18 compared pairs per arm; `baseline`, untouched by stored knowledge, already flips 6 of 18
  pairs between runs, so the knowledge-arm differences are within run-to-run noise.
- Most calls on both builds were disrupted by the codex Windows sandbox (CASE-037); disrupted
  calls that read their sidecars are compared.
- The sidecar check is lenient (sidecar text seen in any tool output counts as read); the strict
  audit above found 3 lenient reads that were not reads, all `full-knowledge` (`PA` on 1.4.0
  twice, `PC` on 1.3.3 once).
- Three projects, one provider/model, one run per build; inputs and checkpoints are private and
  recountable on the maintainer machine only.
