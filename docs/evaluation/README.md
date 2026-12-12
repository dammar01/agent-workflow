# Evaluation

Evidence about Exoma and its historical `agent-workflow` releases, with the scope and
limitations needed to interpret it. Start with the real-use report and its metric definitions;
use the research inventory for record status. Controlled plans and observations have
separate boundaries:

| Document | Kind | What it can support |
| --- | --- | --- |
| [benchmark.md](benchmark.md) | Controlled repository-level benchmark plans (`H` + `EXP`); the earlier `bench/` harness was removed in agent-workflow 3.7.3 without results | No controlled repository-level benchmark result yet; bounded launcher/retrieval results are indexed in the research records |
| [real-use-benchmark.md](real-use-benchmark.md) | Real coding tasks from one developer's Claude Code sessions: Exoma `0.3.0`–`1.2.3` (328 sessions, 246 tasks on 16 projects; CASE-036) and historical `agent-workflow` 3.6.0/3.7.3 (167 sessions, 97 tasks on 9 projects; CASE-011/012) | Acceptance (unweighted and diff-size-weighted across `S`/`M`/`L` tiers), later edits, human turns and deduplicated assistant API replies, per-turn prompt-to-reply wait times (active and raw), timestamp-derived session activity, final context, test reuse, and a token-difference proxy; no causal effect or measured human-time saving |
| [Headless ticket replays](headless-ticket-replays-2026-11-26/README.md) | Two published candidates evaluated with held-out tests | One candidate failed a valid comparison. One reference control skipped five tests, leaving the candidate unscored. |
| [observed-usage.md](observed-usage.md) | Uncontrolled telemetry from one machine | Recorded delegate and digest payload sizes; historical and current badge formulas are distinguished |
| [EXP-023 paired knowledge evaluation](exp023-knowledge-2026-11-30/README.md) ([results](exp023-knowledge-2026-11-30/results.json)) | Paired 3-arm synthetic and masked 3-project (`PA`, `PB`, `PC`) runs on Exoma 1.3.0 ([EXP-023](../research/experiments/EXP-023-fact-evidence-knowledge-task-outcomes.yaml), [H-004](../research/hypotheses/H-004-stored-knowledge-reduces-reexploration.yaml)) | Under per-task session isolation (`provider_resumed = 0` in `memory`/`full-knowledge`), duration fell 12.6%–22.5% and input tokens fell 15.1%–42.1%, synthetic pass rate rose 2/4 to 4/4 (`memory`) and 3/4 (`full-knowledge`), while real pass rate moved 0/9 to 1/9 with a citation-shortcut trade-off in `PC`; private real inputs remain recountable on maintainer machine only |
| [EXP-023 supplemental 7-project evaluation](exp023-7proj-2026-12-06/README.md) ([results](exp023-7proj-2026-12-06/results.json)) | Merged 7 single-project masked real-mode runs (`PA`–`PG`, `n = 21` tasks/arm, `77` total calls) on Exoma 1.3.3 (`codex` / `gpt-6-luna`, `effort: medium`) | Eval input tokens fell 28.8% (`memory`, `3.77M`) and 29.7% (`full-knowledge`, `3.72M`) vs `baseline` (`5.30M`), mean signal rose `0.556` → `0.603` / `0.635`, and `full-knowledge` led pass rate (`10/21`, CI95 `[0.283, 0.676]`) and certified citations (`677` vs `591`) despite `9/77` technical call failures (`4/21` in `full-knowledge`; their checkpoint is not kept, so this count cannot be recounted); CIs overlap and [RQ-06](../research/questions/RQ-06-persistent-knowledge-reduces-reexploration.yaml) remains open |
| [Follow-up suite: isolation, continuity, transfer, and decomposition scaling](followup-2026-12-01/README.md) ([results](followup-2026-12-01/results.json)) | Deterministic Tier-0 probes (`verification_continuity_t0` / `EXP-022b` tracked as [EXP-025](../research/experiments/EXP-025-extended-verification-boundary-continuity.yaml), reuse/provenance/drift matrices) plus 3-repeat live micro-corpus suite (`codex` / `gpt-6-luna`, `effort: medium`, `--max-workers 1`) on Exoma 1.3.0 ([EXP-024](../research/experiments/EXP-024-isolated-knowledge-provenance-and-reuse.yaml)..[EXP-027](../research/experiments/EXP-027-decomposition-scaling-and-fanout-cost.yaml), [H-004](../research/hypotheses/H-004-stored-knowledge-reduces-reexploration.yaml), [H-027](../research/hypotheses/H-027-first-failure-survives-verification-boundaries.yaml)..[H-029](../research/hypotheses/H-029-decomposition-scaling-curve-and-fanout.yaml)) | Tier-0 passed 4/4 suites (`evidence_reuse_t0`, `evidence_provenance_t0`, `knowledge_applicability_t0`, `EXP-022b` / `EXP-025` continuity 4/4); `EXP-024` isolated 6/6 `evidence_store` reuse hits (0 tokens, 2.79s) and 3/3 drift/poison refutations alongside `facts-only` regression (`4/6` to `1/6`); `EXP-026` pre-StateM baseline scored `adaptation` 3/3, `correction` 3/3, `reuse` 2/3, decoy `rejection` 1/3; `EXP-027` fixed-task scaling measured an inverted-U curve peaking at `N=2` serial (`2/3`, signal `0.9167`) vs `N=1` direct (`0/3`, signal `0.7500`) and `N=2+K=3` fan-out (`1/3`, 2.41x input tokens, `3/3` parallel) |
| [Verification boundary continuity](verify-continuity-2026-11-26/README.md) ([results](verify-continuity-2026-11-26/results.json)) | Deterministic Windows replay on Exoma `1.2.3` (`1c9d086`), post-`1.2.3` follow-up (`6bd48a3`), and candidate patches ([EXP-022](../research/experiments/EXP-022-first-failure-at-verification-boundaries.yaml), [H-027](../research/hypotheses/H-027-first-failure-survives-verification-boundaries.yaml)) | Baseline lost failed diagnostic / reuse boundary (`0/2`: interrupted retry launched `0` times as reused pass; handoff `0/2` exact matches); candidate wheels met `2/2` conditions (`1` retry launch with `reused=false`, `2/2` exact matches); extended later onto `1.3.0` in [EXP-025](../research/experiments/EXP-025-extended-verification-boundary-continuity.yaml) |
| [metrics.md](metrics.md) | The calculation contract: every figure's ID, version, method, denominator and missing-data rule | How a figure on the other pages was computed, and whether two figures measure the same thing |
| [Uncited-decay calibration](decay-calibration-2026-12-09/README.md) ([results](decay-calibration-2026-12-09/results.json)) | Counterfactual lifecycle replay of 2871 archived calls from 22 masked projects on Exoma `05b9d25`: 12 `tiered_decay` tables against undecayed `anchor_only`, rule fixed before the sweep | Every table raised citation precision (`0.116` → `0.1255`–`0.1364`); only `[5,10,15]` / `[0.9,0.8,0.6]` kept false evictions within 5% (`3.43%`, precision `0.1255`) and became the 1.4.0 default; gain uneven across projects and estimated from answers written under the live ranking ([EXP-031](../research/experiments/EXP-031-uncited-decay-calibration-replay.yaml), [H-030](../research/hypotheses/H-030-tiered-uncited-decay-raises-citation-precision.yaml)) |
| [Six-arm knowledge re-run on 1.4.0](followup-1.4.0-rerun/README.md) ([results](followup-1.4.0-rerun/exp023b.json)) | `exp023b_independent`, 6 arms x 6 evaluations, `codex` / `gpt-6-luna`, `effort: medium`, on Exoma 1.4.0 candidate `dbc21fcc` ([EXP-032](../research/experiments/EXP-032-knowledge-arm-rerun-on-exoma-1-4-0.yaml)) | `baseline` 4/6, every other arm 6/6 (`facts-only` included); evidence arms reused at 0 tokens except one `stale` re-delegation; intervals overlap, so no arm is shown to raise pass rate |
| [Weak cached warmup probe on 1.4.0](stage2-1.4.0-rerun/README.md) ([results](stage2-1.4.0-rerun/a2b.json)) | `exp_a2b_distractor_cache`, 3 arms x 3 repeats on Exoma 1.4.0 candidate `dbc21fcc`, compared with the 1.3.3 run in `stage2-probes/results.json` ([H-031](../research/hypotheses/H-031-quality-gated-reuse-refuses-weak-cached-answers.yaml), [EXP-033](../research/experiments/EXP-033-anchor-only-reuse-serves-weak-cache-on-exoma-1-3-3.yaml), [EXP-034](../research/experiments/EXP-034-quality-gated-reuse-refuses-weak-cache-on-exoma-1-4-0.yaml)) | A stub cached answer was served 3/3 at 0 tokens on 1.3.3 (0/3 passed) and refused as `low_quality` 3/3 on 1.4.0 (fresh delegation, 3/3 passed); one hand-written stub only |
| [Native Claude Code vs Exoma 1.4.0](research-closure-2026-12-11/README.md#1-native-claude-code-vs-exoma-140-exp-035-to-exp-039) ([recount](research-closure-2026-12-11/recount-exp035-039.json)) | Paired native Claude Code vs Claude Code with Exoma 1.4.0 (`dbc21fcc`, Sonnet second agent), Opus 5.5 main model, n = 3 per cell, on Exoma's own repository: one-turn analysis and plan tasks ([EXP-035](../research/experiments/EXP-035-paired-native-claude-code-vs-exoma-on-repository-tasks.yaml)), multi-turn and cross-session implementation ([EXP-036](../research/experiments/EXP-036-multi-turn-and-cross-session-native-vs-exoma-implementation.yaml)), a staged user-led session with questions unanswered ([EXP-037](../research/experiments/EXP-037-staged-user-led-session-native-vs-exoma.yaml)) and answered by a model ([EXP-038](../research/experiments/EXP-038-exoma-staged-session-with-clarifications-answered.yaml)), short human-style requests ([EXP-039](../research/experiments/EXP-039-short-human-style-requests-native-vs-exoma.yaml)) | Opus tokens Exoma ÷ native: 0.65–0.90 on analysis, 2.41–2.62 on plan tasks, 1.64–1.68 on implementation, 0.84 with questions unanswered (acceptance 1/3 vs 3/3), 1.37 with them answered, 0.75–2.15 on short requests; total API-equivalent cost higher in every comparison but one (0.93x); Exoma faster in wall time in multi-turn runs and narrower in scope on short requests (exploratory, added mid-experiment). H-032–H-035 rejected, H-036 inconclusive; recounted offline 2026-12-11 with every value unchanged ([RQ-01](../research/questions/RQ-01-net-value-of-external-exploration.yaml) unanswered) |
| [Research closure audit](research-closure-2026-12-11/README.md) | Re-reads the stored data behind EXP-023/024/026, EXP-028–EXP-040 and CASE-037 against each record, 2026-12-11; no new experiment | Recorded figures match their data files; non-reproducible items named (EXP-029's failed-call count, EXP-040's sidecar contents); what is shown technically, what is only observed, what stays open, and which claims the results do not support |
| [Realignment audit of EXP-024 to EXP-027](realignment-audit-2026-12-12/README.md) | Re-reads EXP-024 to EXP-027 against their records with the twelve audit items of the 2026-12-12 realignment (DEC-088, DEC-089); no new experiment, no recount beyond the closure audit | What each experiment actually tests (EXP-025 is verification continuity, not strategy recovery), its baseline, configuration, raw-data availability and variable isolation; no experiment yet separates knowledge retention, retrieval and application, and none tests adaptive recovery |
| [Paired real-project comparison 1.3.3 vs 1.4.0](paired-1.3.3-vs-1.4.0/README.md) ([compare](paired-1.3.3-vs-1.4.0/compare.json)) | Masked 3-project (`PA`–`PC`) task-by-task pairing of Exoma 1.3.3 (`3f9c73ad`) and 1.4.0 (`dbc21fcc`), 6 frozen tasks x 3 arms, frozen sources, `codex` / `gpt-6-luna`, `effort: medium` ([EXP-040](../research/experiments/EXP-040-paired-real-project-exoma-1-3-3-vs-1-4-0.yaml), [H-037](../research/hypotheses/H-037-exoma-1-4-0-matches-1-3-3-on-real-projects.yaml), [CASE-037](../research/real-cases/CASE-037-codex-windows-sandbox-confounds-real-project-runs.yaml)) | No arm separates the builds: `baseline` 7 vs 7, `memory` 11 vs 9, `full-knowledge` 6 vs 8 passes on 18, 16 and 12 compared pairs (sign p 1.0, 0.5, 0.625), within the run-to-run noise `baseline` shows; 1.4.0 recorded `context_changed` on 2 `full-knowledge` tasks (1.3.3 reused on one of them); codex sandbox disruption affected most calls on both builds. A post-hoc strict sidecar audit ([sidecar-audit.json](paired-1.3.3-vs-1.4.0/sidecar-audit.json)) found 3 lenient reads that were not reads and leaves `full-knowledge` with 5 compared pairs (2 vs 3); outcome unchanged |
| [Exoma 2ec2b48 staging](exoma-staging-2026-12-11/README.md) | Current pin `2ec2b48`, Exoma `1.4.1` (tag `v1.4.1`). Windows all-provider staging on 2026-12-11, after the release | Exoma CI 26/26 and publish 27/27 on the commit, 12/12 default suites, 180 research records, 41/41 all-provider E2E (`--full --all`); command-only approval recording and verify-browser replay checked by running the installed hooks in a scratch home; Claude usage fixture matches the v1.4.1 definition. Post-release verification, not an in-order release gate; live hook loading and a real browser verdict remain separate. |
| [Exoma 05b9d25 / dbc21fc staging](exoma-staging-2026-12-09/README.md) | Previous pin `dbc21fc`, Exoma `1.4.0` candidate (`main`) with the calibrated decay defaults, re-staged after `05b9d25`. Windows all-provider CLI staging on 2026-12-09 | 52/52 Exoma CI check-runs (`dev` and `main`), 12/12 default suites (`tests/run.py`) after the `followup-suite` harness fix for `context_changed`, 158 research records, and 41/41 all-provider E2E (`--full --all`: `agy`, `claude`, `codex`, `opencode`) passed. Deployed hooks and live host approval/execution remain separate; the uncited-decay calibration replay was not part of this staging and is recorded on its own (EXP-031). |
| [Exoma 3f9c73ad staging](exoma-staging-2026-12-05/README.md) | Previous pin, Exoma `1.3.3` candidate (`main`). Windows Codex CLI staging on 2026-12-05 | 26/26 Exoma CI jobs, 9/9 unsandboxed default suites (`tests/run.py`), 157 research records, and 11/11 Codex `gpt-6-luna` E2E (`--full`) passed. Other providers (`opencode`, `agy`, `claude`), deployed hooks, and live host approval/execution remain separate. |
| [Exoma 9cb641a staging](exoma-staging-2026-12-02/README.md) | Previous pin, Exoma `1.3.1` candidate (`main`). Windows Codex CLI staging on 2026-12-02 | 26/26 Exoma CI jobs, 9/9 unsandboxed default suites (`tests/run.py`), 156 research records, and 11/11 Codex `gpt-6-luna` E2E (`--full`) passed after syncing `e2e_delegated.py` to read `result.json`. Other providers (`opencode`, `agy`, `claude`), deployed hooks, and live host approval/execution remain separate. |
| Exoma `1c9d086` staging | Historical staging snapshot, Exoma 1.2.3 (prior to 1.3.0 pin in `pyproject.toml`). Windows downstream staging on 2026-11-25 (zip archive removed; preserved in git history) | All 26 Exoma CI jobs, 7 downstream suites, 137 research records, 11/11 Codex E2E (`gpt-6.1-sol`), 6 Windows updater handoffs, and Chromium smoke passed. Interactive host approval and deployment remained outside CLI E2E coverage. |
| [Exoma b39cc7a staging](exoma-staging-2026-11-13/README.md) | Previous pin, Exoma 1.0.2. Windows Codex CLI staging on 2026-11-13 | Initial attempt timed out. Retry passed 11/11 checks including delegated explore and local sweep. CI passed on `dev`. Presence on `main` remained unverified in this receipt. |
| [Exoma 38fb1df staging](exoma-staging-2026-11-12/README.md) | Exact-pin technical staging on 2026-11-12 with a sanitized Codex receipt, installed-host recheck and live-session observations | Seven default suites, research checks, candidate bundle integrity, green Exoma CI and real-provider explore/sweep; installed Exoma 1.0.2 reports READY; active Codex preflight hook and successful delegated documentation review/check observed; complete formal approval/execution lifecycle remains unverified |
| [Exoma regression handoff](exoma-handoff-2026-11-10/README.md) | Historical installed-source probes, portable fixtures and a sanitized source receipt (DEC-086) | Reported P01-P12/G01-G04 16/16 and named native suite outcomes on `a965cf20`; no provider E2E, deployed-hook verification or real-task effectiveness established by that historical receipt |
| [Research inventory](../research/README.md#record-inventory) and [questions](../research/questions.md) | Public record dispositions, accepted bounded results and unanswered questions | Experiment outcome, implementation validation and RQ answers remain separate |

## Current evidence boundary

The public reports describe one maintainer's historical use and several bounded fixture,
launcher and retrieval studies. They do not establish causal workflow effectiveness,
an optimal delegation count or current deployment behavior. Accepted bounded results
retain the sample, rubric and platform limits recorded in the research inventory.

Detailed campaign reviews, calibration preparation and administrative completion reports
are local research drafts. Private transcripts, source captures and per-event material
are required to reproduce some recounts; the public checkout contains their sanitized
findings and method descriptions, not those inputs. Moving supporting material to local
drafts does not change a record's outcome or scientific validation.

## Engineering readiness checkpoint (2026-11-11)

[DEC-087](../research/decisions/DEC-087-engineering-readiness-keeps-technical-staging-separate-from-research-validation.yaml)
records the local staging and documentation changes against Exoma
`a965cf20bce03015cdf0f56952eb6c45e30cbfa4`. This checkpoint separates implementation,
technical evidence and research conclusions:

This table records the initial implementation checkpoint. Subsequent verification
results are tracked separately by the runtime; the table does not assert a current verdict.

| Surface | Known / implemented | Evidence and remaining boundary | Actionable follow-up |
| --- | --- | --- | --- |
| Staging acceptance | Required stages, all-model preflight, process/payload checks, pin identity and configurable deadlines | Quota-free fixtures cover refusals and successful orchestration; metadata is not byte-level source proof | Re-run default suites when harness or pin changes |
| Local regression | Seven default suites, including isolated `e2e` tests | `uv run python tests/run.py --keep-going` returned exit 0 locally on Windows, 2026-11-11; no remote CI conclusion inferred | Run the same checks on supported CI platforms |
| Runtime verification | Separate from this initial implementation checkpoint | Local test evidence does not replace runtime review and its verdict | Consult the latest runtime verification result |
| Real-provider acceptance | Harness available; current-pin provider receipt not established | Offline fake dispatch does not exercise a real provider | Use an explicit available provider/model and retain its JSON receipt; see [staging](../../RELEASE.md) |
| Deployed host | Hook loading/trust and real approval lifecycle not verified here | Provider CLI and policy fixtures are different evidence layers | Observe a genuine scratch-host session using [separate host acceptance](../../RELEASE.md#separate-host-acceptance) |
| Research | Historical accepted closures and open questions retained | No new causal workflow benefit, generalisation or validation disposition established | Choose targeted evaluation when a feature's benefit or risk needs it |

During local testing the calling runtime's `PYTHONPATH` exposed its global Exoma package
despite the project interpreter. The exact-pin guard rejected that identity. The test
entry point and isolated regression child now use the project's interpreter installation;
canonical provider commands also use `-I`. This does not waive wrong-pin refusal.

Follow-up verification identified that parent isolation alone did not isolate CLI
children. Each child CLI now also uses `-I`. A real local-init regression with a synthetic
shadow Exoma on inherited `PYTHONPATH` checks child isolation and the generated runner's
package/interpreter binding without calling a provider. Stdout JSON and stderr diagnostics
are kept separate so benign warnings do not invalidate init/provider payloads.

Practical improvements may proceed directly, or research may precede implementation when
uncertainty warrants it. The research backlog is not automatically a product-development
backlog. See [the development relationship](../research/CHARTER.md#development-and-research-relationship).
Outcomes above do not raise any historical RQ/DEC status.

## Net value

The evaluation question is not "does the workflow work?" but **"under what conditions does
it provide net value?"** Conceptually:

```text
net value = engineering benefit
          − latency cost
          − compute cost
          − human attention cost
          − complexity cost
          − failure risk
```

The target is therefore neither minimum latency nor maximum autonomy, but **the minimum total
human cost for an acceptable engineering outcome**. More autonomy (explore, plan, verify
before returning) lengthens the wait; more procedural use shortens each wait but raises the
number of human interactions.

This is a framing, not a measured formula: several of its terms (human attention in
particular) have no instrumentation yet. Today `exoma --command report` gives aggregate
durations, reuse, and acceptance. How often a human prompted and corrected, and whether the
work reached `main`, is counted after the fact from transcripts and Git
([real-use-benchmark.md](real-use-benchmark.md)); what the agents read and how often
exploration repeated is not observed per task.

Model benchmarks alone cannot evaluate a system like this: outcomes depend on the
interaction of human behavior, agent behavior, harness behavior, and the repository. See
RQ-02 and RQ-03 in [research/questions.md](../research/questions.md).

## Open questions

Open questions the evaluation is meant to answer (the full list with status is in
[research/questions.md](../research/questions.md)):

- Which task types benefit from external exploration?
- When does orchestration overhead outweigh its benefit?
- Does externalization reduce the primary agent's context burden?
- Does it improve repository-level correctness?
- What additional latency or compute does it introduce?
- Which failures are caused by the agent, and which by the harness?

New experiments are drafted locally as `EXP-XXX` and tracked in
[docs/research/experiments/](../research/experiments/) once they have run and have a result
([CONTRACT.md](../research/CONTRACT.md) §15).
