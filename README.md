<div align="center">

# agent-workflow

**Research and staging for [Exoma](https://github.com/dammar01/Exoma).**

Hypotheses, experiments, decision records, and the measurement harnesses that study when
delegating work from a primary coding agent to a secondary one is worth its cost.

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)

**[Use Exoma](https://github.com/dammar01/Exoma/tree/main/docs)** · [Read the evidence](docs/evaluation/README.md) · [Stage a runtime revision](RELEASE.md) · [Research records](docs/research/README.md)

Public results and their limits: [evaluation](docs/evaluation/README.md).

</div>

---

## What this repository is

The runtime, CLI, installer, bundled skills and hooks live in
[Exoma](https://github.com/dammar01/Exoma), published to PyPI as `exoma`. Every runtime
change lands there. This repository holds what studies it:

| Here | What it is |
| --- | --- |
| [docs/research/](docs/research/README.md) | Charter, contract, schema, and the tracked records: decisions (`DEC`), hypotheses (`H`), experiments (`EXP`), real cases (`CASE`), research questions (`RQ`) |
| [docs/evaluation/](docs/evaluation/README.md) | The controlled benchmark and observed real use, kept apart |
| [tools/maintain/](tools/maintain/) | The research tooling: record checker, real-use and task-outcome measurement, fact replay (EXP-013), blind-sample export, graph-hook timing |
| [tools/sim/](tools/sim/) | Whole-pipeline flow simulation with a faked provider, no quota |
| [tools/e2e/](tools/e2e/) | The staging run: real delegated calls against the pinned Exoma |
| [tests/](tests/) | Default record and active-harness checks against the pin |

Exoma began as a fork of agent-workflow 3.9.0. Runtime source ownership flows one way: this
repository depends on Exoma ([pyproject.toml](pyproject.toml) pins one commit) and carries no
copy of the runtime. A runtime failure found here is fixed in Exoma; a defect in a research
or staging harness is fixed here.

## Development and research relationship

Exoma evolves from practical needs, engineering discoveries and opportunities for
improvement. A relevant, technically feasible idea may be explored, prototyped or
implemented directly, with effectiveness and limitations evaluated afterward. When the
concept, applicability, expected benefit or risk is unclear, it may first be investigated
through `agent-workflow`.

These routes are equally valid, iterative and may overlap. Implementation generates
research questions, and research informs implementation. **The purpose of agent-workflow
is to help understand, evaluate and learn from what Exoma implements. Its research agenda
does not determine what Exoma is allowed to implement or require formal research validation
before development.** The full policy is in [the charter](docs/research/CHARTER.md#development-and-research-relationship).
Engineering rationale, technical acceptance and honest evidence remain necessary for the
claims made at each stage.

---

## What the research measures

Agent delegation is studied as resource allocation: when one more delegated execution is
still worth its tokens, latency, human intervention, and coordination. The boundary is in
[docs/research/CHARTER.md](docs/research/CHARTER.md).

Measured on the maintainer's real use across two observational cohorts:

- **Exoma `0.3.0`–`1.2.3` (2026-10-28 .. 2026-11-28, [CASE-036](docs/research/real-cases/CASE-036-real-use-exoma.yaml)):**
  246 coding tasks from 328 Claude Code sessions on 16 private projects (`149` / `60.6%`
  entered `main`, `86` / `35.0%` clean within 24 h; `1.0.0`–`1.1.2` ranged from `73.4%` to
  `92.3%` solved while `1.2.1`–`1.2.3` reflect 0–5 day unmerged branches at `17.1%` and
  `12.0%`). Weighting by non-`.workflow/` Edit/Write/MultiEdit diff size shows landed work
  was larger (`76.4%` solved by changed lines, `78.0%` by added lines; `S` `20.5%`, `M`
  `51.6%`, `L` `83.8%` unweighted — settled `1.0.0`–`1.1.2` `33.3%` / `75.0%` / `93.2%`).
  Across all 246 tasks: `4,331` human turns (median `14`), `31,480` deduplicated assistant
  API replies (median `110`), `71.0 s` median / `468.9 s` p90 active turn wait (`72.8 s` /
  `499.0 s` raw wait; `35.8 min` median active wait per task), `64.9 min` session activity,
  `5` delegated calls, `282k` final context, and `944k` token-difference proxy (`453.1M`
  total). On `1.2.3` specifically (32 sessions), `prompts_to_first_edit` was median `1`,
  `ok_rate` `0.993`, `verify_tests` reuse share `73.0%` (`84/115`), and active turn wait
  median `62.3 s` (`441.9 s` p90).

Exoma `0.3.0`–`1.2.3` breakdown by ex-post diff size tier (`S`: `<=4` files and `<=150` changed
lines; `L`: `>=15` files or `>=800` changed lines; `M`: otherwise; non-`.workflow/`
Edit/Write/MultiEdit diffs across `246` coding tasks):

| Size tier | Tasks | Solved (unweighted / changed-weighted) | Clean | File-edits total (solved) | Line changes `+added / -removed` (`changed`) | Median diff (files / changed) | Human turns / active wait (med.) |
| --- | ---: | ---: | ---: | --- | --- | --- | --- |
| **S** | 44 | 9 (`20.5%` / `16.1%`) | 9 (`20.5%`) | `81` (`12`) | `+1,349 / -348` (`1,697`) | `1.5` / `27.5` | `7` / `33.8 s` |
| **M** | 91 | 47 (`51.6%` / `64.6%`) | 37 (`40.7%`) | `738` (`383`) | `+23,691 / -5,265` (`28,956`) | `8` / `268` | `14` / `63.7 s` |
| **L** | 111 | 93 (`83.8%` / `78.7%`) | 40 (`36.0%`) | `2,454` (`2,100`) | `+170,973 / -16,714` (`187,687`) | `20` / `1,238` | `19` / `83.8 s` |
| **All** | **246** | **149 (`60.6%` / `76.4%`)** | **86 (`35.0%`)** | **`3,273` (`2,495`)** | **`+196,013 / -22,327` (`218,340`)** | **`11` / `489.5`** | **`14` / `71.0 s`** |

- **Controlled Exoma `1.3.0` & continuity evaluations ([evaluation](docs/evaluation/README.md)):**
  - [EXP-022](docs/research/experiments/EXP-022-first-failure-at-verification-boundaries.yaml) / [H-027](docs/research/hypotheses/H-027-first-failure-survives-verification-boundaries.yaml) ([verify-continuity](docs/evaluation/verify-continuity-2026-11-26/README.md)) and [EXP-025](docs/research/experiments/EXP-025-extended-verification-boundary-continuity.yaml): isolated deterministic continuity probes (`4/4` on `1.3.0`) after baseline `1.2.3` gaps (`0/2`).
  - [EXP-023](docs/research/experiments/EXP-023-fact-evidence-knowledge-task-outcomes.yaml) / [EXP-024](docs/research/experiments/EXP-024-isolated-knowledge-provenance-and-reuse.yaml) / [H-004](docs/research/hypotheses/H-004-stored-knowledge-reduces-reexploration.yaml) ([EXP-023](docs/evaluation/exp023-knowledge-2026-11-30/README.md), [follow-up suite](docs/evaluation/followup-2026-12-01/README.md)): isolated per-task sessions lowered latency/tokens while `facts-only` regressed micro-corpus pass rate (`4/6` to `1/6`).
  - [EXP-026](docs/research/experiments/EXP-026-experience-transfer-pre-statem-baseline.yaml) / [H-028](docs/research/hypotheses/H-028-experience-transfer-via-facts-and-knowledge.yaml) & [EXP-027](docs/research/experiments/EXP-027-decomposition-scaling-and-fanout-cost.yaml) / [H-029](docs/research/hypotheses/H-029-decomposition-scaling-curve-and-fanout.yaml) ([follow-up suite](docs/evaluation/followup-2026-12-01/README.md)): pre-StateM experience transfer (`adaptation`/`correction` `3/3`, decoy `rejection` `1/3`) and fixed-task scaling peaking at `N=2` serial (`2/3`) vs `N=1` (`0/3`) and `N=2+K=3` (`1/3`, `2.41x` input tokens).
  - [CASE-035](docs/research/real-cases/CASE-035-ticket-publication-and-held-out-replay-results.yaml) ([headless ticket replays](docs/evaluation/headless-ticket-replays-2026-11-26/README.md)): two held-out ticket replay outcomes and write-control probes.

- **Historical `agent-workflow` 3.6.0 / 3.7.3 (2026-09-15 .. 2026-10-03, [CASE-011](docs/research/real-cases/CASE-011-real-use-baseline-of-3-7-3.yaml) / [CASE-012](docs/research/real-cases/CASE-012-real-use-task-outcomes-on-nine-projects.yaml)):**
  97 coding tasks from 167 Claude Code sessions on nine private projects (Laravel, Next.js
  and Python codebases). A task is solved when the code its session left behind entered
  `main`, and clean when the developer did not change that code again within 24 hours. Below is
  that historical `3.6.0 / 3.7.3` delegation breakdown (`Exoma 0.3.0`–`1.2.3` tables by
  version, tier, and turn/wait live in [real-use benchmark](docs/evaluation/real-use-benchmark.md)):

| Delegated calls per task | Tasks | Solved | Clean | Prompts (median) | Session activity (median) | Main-agent final context | Token-difference proxy (median) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 15 | 8 (53%) | 8 | 5 | 19 min | 108k | 0 |
| 1–2 | 20 | 14 (70%) | 12 | 6 | 33 min | 152k | 170k |
| 3–5 | 28 | 23 (82%) | 15 | 9 | 53 min | 201k | 671k |
| 6+ | 34 | 23 (68%) | 12 | 16.5 | 101 min | 354k | 1.4M |
| **All** | **97** | **68 (70%)** | **47 (48%)** | **9** | **53 min** | **210k** | **574k** |

Session activity sums transcript timestamp gaps under the 15-min inactivity cutoff; per-turn
active wait excludes gaps `>15` min between each human prompt and the last non-sidechain
assistant reply before the next human prompt. The token-difference proxy is delegate fresh
input minus returned answers. These figures do not measure active human work time, time
saved, or counterfactual main-agent context avoided. Method and registry:
[metrics](docs/evaluation/metrics.md).

Features were solved in 46 of 68 tasks and bugs in 19 of 26. Larger tasks drew more calls,
so the table shows where delegation was used, not what it caused; it is one developer, with
no run without the workflow to compare against, and acceptance on `main` is not a correctness
check. Per release, per project, prompt kinds and method:
[real-use benchmark](docs/evaluation/real-use-benchmark.md).

Records carry explicit provenance: a related paper is not presented as the origin of an
implementation unless that is known, and an implementation working in one project is not
presented as a general result. The project does not assume that more orchestration makes a
coding agent better.

---

## Working here

```bash
uv sync                                        # the pinned Exoma plus PyYAML
uv run python tests/run.py                     # record, harness and offline staging regressions
uv run python tools/maintain/check_research.py --git
uv run python -I tools/e2e/e2e.py --full --provider codex --model <id> --report-json staging-report.json
```

Replace `<id>` with a model supported by the selected provider. Staging a candidate Exoma
commit, including other providers, step by step: [RELEASE.md](RELEASE.md).
[ci.yml](.github/workflows/ci.yml) runs the record check and the suites on Linux and Windows
against the pinned commit, spending no provider quota;
[e2e-full.yml](.github/workflows/e2e-full.yml) is manual because it calls a real secondary
agent. Full staging requires matching manifest/lock/installed Git metadata and completed
required stages; skips, timeouts and failed processes cannot establish acceptance. Reports
cover delegated exploration and local sweep, with [host approval](RELEASE.md#separate-host-acceptance) and deployment explicitly
separate. This repository currently pins Exoma `1.4.1` (`2ec2b48`, tag `v1.4.1`) ([pyproject.toml](pyproject.toml)):
the 12 default suites ([tests/run.py](tests/run.py), plus 1 opt-in suite), `180` tracked research records,
and `41/41` live all-provider E2E checks (`agy`, `claude`, `codex`, `opencode`;
[2026-12-11 staging receipt](docs/evaluation/exoma-staging-2026-12-11/README.md))
passed on Windows (`2026-12-11`). That staging ran after Exoma had released `1.4.1`, so it is
post-release verification; live hook loading in a host session and deployment remain separate
([RELEASE.md](RELEASE.md#what-pins-the-runtime)).

Previous staging pins: `dbc21fc` (Exoma `1.4.0` candidate with the calibrated uncited-decay defaults: 12 default suites, `158` records, and `41/41` all-provider E2E in the [2026-12-09 staging receipt](docs/evaluation/exoma-staging-2026-12-09/README.md#re-staged-on-dbc21fc)), `05b9d25` (Exoma `1.4.0` before the decay calibration: the same checks in the [2026-12-09 staging receipt](docs/evaluation/exoma-staging-2026-12-09/README.md)), `3f9c73a` (Exoma `1.3.3`: 9 default suites, `157` records, and `11/11` Codex `gpt-6-luna` E2E in [2026-12-05 staging receipt](docs/evaluation/exoma-staging-2026-12-05/README.md)), `9cb641a` (Exoma `1.3.1`: 9 default suites, `156` records, and `11/11` Codex `gpt-6-luna` E2E in [2026-12-02 staging receipt](docs/evaluation/exoma-staging-2026-12-02/README.md)), `57933e9` (Exoma `1.3.0`: 9 default suites and `EXP-023`–`EXP-027`
without live `e2e.py --full`), `1c9d086` (Exoma `1.2.3`, historical 2026-11-25 staging snapshot, bundle removed from working tree and preserved in git history):
all 26 Exoma CI jobs, 7 downstream suites at that snapshot, 137 research records, 11/11 Codex `gpt-6.1-sol`
E2E checks, 6 Windows updater handoffs, and Chromium smoke passed on 2026-11-25, while
interactive host approval and deployment remained outside CLI E2E coverage.

Earlier pins: `b39cc7a` (`1.0.2`, Windows Codex CLI retry passed 11/11 checks after an
initial sandbox timeout; [13 November staging receipt](docs/evaluation/exoma-staging-2026-11-13/README.md))
and `38fb1df` (installed-host READY checks, observed Codex preflight hook and delegated
documentation review; [12 November staging receipt](docs/evaluation/exoma-staging-2026-11-12/README.md)).
The complete formal approval and execution lifecycle remains unverified.

The earlier
[engineering checkpoint](docs/evaluation/README.md#engineering-readiness-checkpoint-2026-11-11)
records the harness implementation boundary.

Using the runtime in a project (install, commands, configuration, security per provider):
[Exoma's documentation](https://github.com/dammar01/Exoma/tree/main/docs).

## License

Apache License 2.0 — see [LICENSE](LICENSE) for the authoritative text.

Use, modification, and distribution are permitted, including commercially, provided the
copyright notice and licence are retained and modified files are marked as changed. The
licence includes an express patent grant that terminates for any party initiating patent
litigation over the work. The software is provided without warranty of any kind. This
summary is not legal advice.

```text
Copyright 2026 dammar01
```
