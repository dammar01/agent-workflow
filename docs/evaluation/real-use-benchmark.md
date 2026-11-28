# Real-use benchmark

What happened to real coding work done with `agent-workflow`: did it reach the main branch,
did it need fixing, and what did it cost the developer and the main agent. It reads the
question Senior SWE-bench asks of agents — senior-level, underspecified work, graded on
whether it is really done — from sessions that already happened, without replaying them.

It is an observation, not a controlled study: one developer, private projects, and no
arm without the workflow. Read it as acceptance and cost in practice, not as proof that the
workflow raises them. Historical baseline (3.6.0 / 3.7.3):
[CASE-012](../research/real-cases/CASE-012-real-use-task-outcomes-on-nine-projects.yaml) (task
outcomes) and [CASE-011](../research/real-cases/CASE-011-real-use-baseline-of-3-7-3.yaml)
(session cost). Updated Exoma cohort (`0.3.0`..`1.2.3`):
[CASE-036](../research/real-cases/CASE-036-real-use-exoma.yaml).

## Exoma cohort (2026-10-28 .. 2026-11-28, CASE-036)

328 Claude Code sessions across 16 private projects (`agent-workflow` and `exoma` excluded)
carrying Exoma bundle banners `0.3.0` through `1.2.3`:

| | |
| --- | --- |
| Sessions | 328 Claude Code sessions, 2026-10-28 .. 2026-11-28 |
| Versions | Exoma `0.3.0` (21), `1.0.0` (123), `1.0.2` (15), `1.1.0` (76), `1.1.2` (20), `1.2.0` (1), `1.2.1` (40), `1.2.3` (32) |
| Projects | 16 private projects (`Project A`–`Project P`, ordered by coding task count) |
| Coding tasks graded | 246 — 145 features, 84 bugs, 9 migrations, 5 refactors, 3 performance |
| Not graded | 82 non-coding sessions — 42 investigation, 31 ops (`/.upgrade`/`/.init`/etc.), 9 review |

### Task outcomes across Exoma versions

Graded with the same `main` first-parent rule (`>=80%` of substantive lines >=8 chars,
`24 h` same-author fix window, `30 d` search window):

| Version | Tasks | Solved | Clean | Fixed 24 h | Partial / not in main / no change | Prompts (med.) | Active min (med.) | Context final (med.) | Token-diff proxy (med.) |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| **All Exoma (`0.3.0`–`1.2.3`)** | **246** | **149 (60.6%)** | **86 (35.0%)** | **63** | **59 / 28 / 10** | **14** | **64.9** | **282k** | **944k** |
| `0.3.0` (Oct 28–31) | 14 | 5 (35.7%) | 4 (28.6%) | 1 | 5 / 3 / 1 | 23 | 67.1 | 274k | 1.25M |
| `1.0.0` (Nov 2–12) | 79 | 58 (73.4%) | 37 (46.8%) | 21 | 16 / 5 / 0 | 14 | 58.9 | 277k | 854k |
| `1.0.2` (Nov 12–13) | 13 | 12 (92.3%) | 7 (53.8%) | 5 | 1 / 0 / 0 | 13 | 80.2 | 303k | 610k |
| `1.1.0` (Nov 12–19) | 66 | 53 (80.3%) | 23 (34.8%) | 30 | 9 / 2 / 2 | 17 | 72.2 | 317k | 994k |
| `1.1.2` (Nov 19–20) | 14 | 12 (85.7%) | 8 (57.1%) | 4 | 2 / 0 / 0 | 15.5 | 70.8 | 312k | 1.30M |
| `1.2.1` (Nov 23–25) | 35 | 6 (17.1%) | 4 (11.4%) | 2 | 20 / 8 / 1 | 12 | 62.5 | 262k | 1.03M |
| `1.2.3` (Nov 25–28) | 25 | 3 (12.0%) | 3 (12.0%) | 0 | 6 / 10 / 6 | 14 | 64.9 | 262k | 944k |

`1.2.0` had 1 non-coding session and 0 coding tasks. `1.2.1` and `1.2.3` are right-censored
at the 2026-11-28 snapshot (0–5 days old, while the grading search window is 30 days and
recent feature branches remained unmerged to `main`). All 246 tasks carried provider token
counts (`context_saved_partly_estimated_tasks: 0`); total token-difference proxy across the
246 tasks was **453.1M** (median **3.2x** final context; `badge_saved` 966k median / 463.5M
total; `digest_saved` 9.4k median / 2.82M total).

### By category and delegated calls (`0.3.0`–`1.2.3`)

| Group | Tasks | Solved | Clean | Fixed 24 h | Prompts (med.) | Active min (med.) | Final context | Token-diff proxy (med.) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Feature | 145 | 96 (66.2%) | 53 (36.6%) | 43 | 17 | 79.0 | 335k | 1.27M |
| Bug | 84 | 49 (58.3%) | 30 (35.7%) | 19 | 13 | 49.9 | 248k | 666k |
| Performance / migration / refactor | 17 | 4 (23.5%) | 3 (17.6%) | 1 | 15–21 | 57.6–87.7 | 188k–311k | 285k–1.63M |
| 0 delegated calls | 14 | 6 (42.9%) | 6 (42.9%) | 0 | 3.5 | 5.3 | 93k | 0 |
| 1–2 delegated calls | 20 | 8 (40.0%) | 7 (35.0%) | 1 | 6 | 20.9 | 138k | 132k |
| 3–5 delegated calls | 96 | 57 (59.4%) | 37 (38.5%) | 20 | 12 | 50.0 | 229k | 598k |
| 6+ delegated calls | 116 | 78 (67.2%) | 36 (31.0%) | 42 | 22 | 101.5 | 386k | 2.31M |

### Code-change size weighting and size tiers (`0.3.0`–`1.2.3`)

Weighting `outcome.solved@1` by each task's non-`.workflow/` Edit/Write/MultiEdit diff size
(`added`, `removed`, `changed = added + removed`, `files`, and retained `>=8`-char
`substantive` lines) shows that landed tasks were substantially larger than partial or
unlanded ones (overall unweighted `solved` **60.6%** vs **78.0%** by added lines, **76.4%**
by changed lines, **76.7%** by substantive lines, and **76.2%** by files; `solved_clean`
**35.0%** unweighted vs **33.5%** changed-weighted). Across all 246 tasks (`3,273` files,
`+196,013 / -22,327` lines, `134,896` substantive), `solved` tasks accounted for `2,495`
files and `+152,853 / -13,874` lines (median `15` files / `830` changed vs `11` / `489.5`
overall), with `solved_fixed` tasks (`63`, median `20` files / `1,051` changed) roughly
double the diff size of `solved_clean` (`86`, median `10` files / `555` changed).

By ex-post diff tier (`S`: `<=4` files and `<=150` changed lines; `L`: `>=15` files or
`>=800` changed lines; `M`: otherwise):

| Tier | Tasks | Solved | Unweighted solved | Weighted solved (changed) | Clean (unweighted / weighted) | Diff totals (files / +added -removed / changed) | Median diff all (files / changed) | Median diff solved (files / changed) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- | --- |
| **S** | 44 | 9 | 20.5% | 16.1% | 20.5% / 16.1% | `81` / `+1,349 -348` / `1,697` | `1.5` / `27.5` | `1` / `14` |
| **M** | 91 | 47 | 51.6% | 64.6% | 40.7% / 48.9% | `738` / `+23,691 -5,265` / `28,956` | `8` / `268` | `8` / `370` |
| **L** | 111 | 93 | 83.8% | 78.7% | 36.0% / 31.3% | `2,454` / `+170,973 -16,714` / `187,687` | `20` / `1,238` | `21` / `1,181` |

On the settled `1.0.0`–`1.1.2` subset (`172` tasks), `main` landing reached `33.3%`
(`22.9%` changed-weighted) in `S`, `75.0%` (`82.3%` weighted) in `M`, and `93.2%`
(`92.9%` weighted) in `L`. Per-version changed-line weighted `solved` rates: `0.3.0`
`91.9%`, `1.0.0` `93.7%`, `1.0.2` `98.3%`, `1.1.0` `87.0%`, `1.1.2` `84.3%`, `1.2.1`
`20.1%`, and `1.2.3` `26.7%` (`27.8%` by added lines; 3 solved tasks: `34` files,
`+2,806 / -216` lines, median `12` files / `1,036` changed).

### Turns and per-turn wait time (`0.3.0`–`1.2.3`)

Across the 246 coding tasks, total human turns (`prompts`) were **4,331** (median **14**, p90 **31**,
mean **17.6** per task) and deduplicated assistant API replies (unique `message.id`) were
**31,480** across 70,388 streamed assistant records (median **110**, p90 **230**, mean **128.0**
per task). Measuring each completed turn from the human prompt timestamp to the last
non-sidechain assistant timestamp before the next qualifying human prompt yields **4,217** timed
turns (`72` with an internal gap `>15` min excluded from active wait): **71.0 s** median /
**468.9 s** p90 active wait per turn (`18.4 s` p25, `216.5 s` p75, `177.1 s` mean; raw wait
**72.8 s** median / **499.0 s** p90 / **230.8 s** mean), and **35.8 min** median total active
turn wait per task (**112.0 min** p90).

| Slice | Tasks | Human turns (total / med) | Assistant replies (total / med) | Wait/turn active (med / p90 / mean) | Wait/turn raw (med / p90) | Wait/task active (med / p90) |
| --- | ---: | --- | --- | --- | --- | --- |
| **All (`0.3.0`–`1.2.3`)** | 246 | 4,331 / 14 | 31,480 / 110 | `71.0` / `468.9` / `177.1 s` | `72.8` / `499.0 s` | `35.8` / `112.0 min` |
| Solved (all) | 149 | 2,817 / 16 | 20,173 / 123 | `77.4` / `468.0` / `177.6 s` | `78.3` / `481.6 s` | `41.9` / `118.2 min` |
| Solved, clean | 86 | 1,423 / 14 | 9,635 / 98 | `76.5` / `423.7` / `165.3 s` | `77.9` / `461.0 s` | `33.5` / `78.7 min` |
| Solved, fixed 24 h | 63 | 1,394 / 18 | 10,538 / 144 | `77.8` / `482.7` / `190.1 s` | `78.5` / `499.0 s` | `52.7` / `128.1 min` |
| Tier `S` | 44 | 418 / 7 | 2,377 / 39 | `33.8` / `253.2` / `112.0 s` | `33.5` / `253.8 s` | `10.6` / `34.9 min` |
| Tier `M` | 91 | 1,381 / 14 | 9,234 / 85 | `63.7` / `339.6` / `145.2 s` | `65.9` / `365.6 s` | `30.4` / `63.6 min` |
| Tier `L` | 111 | 2,532 / 19 | 19,869 / 154 | `83.8` / `541.9` / `205.3 s` | `85.3` / `583.8 s` | `65.2` / `128.1 min` |
| Exoma `1.2.3` | 25 | 361 / 14 | 3,181 / 116 | `62.3` / `441.9` / `174.4 s` | `62.3` / `464.7 s` | `33.7` / `83.3 min` |

On settled `1.0.0`–`1.1.2` versions (`172` tasks), active turn wait medians stayed between
`65.2 s` (`1.1.0`) and `90.1 s` (`1.0.2`), compared with `31.9 s` on `0.3.0`, `135.9 s` on `1.2.1`,
and `62.3 s` on `1.2.3`.

### Exoma `1.2.3` session cost baseline (2026-11-25 .. 2026-11-28)

Per session across all 32 sessions carrying the `1.2.3` banner (`measure_real_use.py --version 1.2.3`):

| Metric (per session unless stated) | `1.2.3` (32 sessions) | `1.2.1` (40) | `1.1.0` (76) | `1.0.0` (123) |
| --- | --- | --- | --- | --- |
| Prompts per session (median / p90) | 9 / 24 | 11 / 21 | 15 / 34 | 9 / 28 |
| Prompts before first edit (changing sessions, median / p90) | 1 / 3 | 2 / 5 | 2 / 7 | 2 / 5 |
| Session activity, 15-min cutoff (median / p90) | 50.6 / 133.3 min | 53.3 / 143.1 min | 64.1 / 184.6 min | 38.1 / 134.5 min |
| Files changed (changing sessions, median / p90) | 15 / 25 | 13 / 30 | 16 / 38 | 12 / 33 |
| Delegated calls per session (median / p90) | 4 / 12 | 5 / 11 | 6 / 13 | 4 / 10 |
| Delegated call duration (median / p90) | 108.2 / 235.3 s | 86.2 / 240.4 s | 86.1 / 201.3 s | 70.4 / 142.3 s |
| Delegated `ok_rate` | 0.993 (1 `rate_limited`) | 1.000 | 1.000 | 0.998 (1 `unknown`) |
| `verify_tests` reuse share (`reused / (executed + reused)`) | 73.0% (84/115) | 50.4% (135/268) | 59.3% (348/587) | 71.2% (370/520) |

On `1.2.3`, 25 of 32 sessions changed 358 files (+17,421 / -1,932 lines; 14 ran `git commit`),
rebuttal-pattern follow-ups were 14 of 350 (4.0%, lower-bound heuristic), and `verify` /
`verify-browser` verdicts were 3 `pass`, 5 `fail`, 42 `incomplete`, and 21 `null` with 0
failed runtime test commands.

### Benchmark method and supplementary metrics

Both cohorts follow the calculation contract in [metrics.md](metrics.md) and stamp inputs
plus rule parameters into `--export` provenance (`outcome.solved@1` remains unchanged):

- **Transcript selection and ownership:** `read_transcript` matches raw UTF-8 workflow
  banners (`Workflow Main Agent — v<x.y.z>`) and keeps sessions with at least one qualifying
  human prompt (`prompt_text`). Each `.workflow/data/usage.jsonl` row belongs once to the
  earliest-starting transcript that binds its `MAIN_SESSION_ID`.
- **Outcome grading (`outcome.solved@1`, `outcome.solved_fixed@1`):** Extracts non-empty
  `>=8`-char lines added and not removed again by successful Edit/Write/MultiEdit calls, then
  checks the first `main` first-parent commit window up to `session_end + 30d` (`>=80%` solved,
  `30–80%` partial, `<30%` not in `main`) and a `24 h` same-author post-landing edit check.
- **Code-change size weighting and `S`/`M`/`L` tiers:** `code_diff_stats` sums successful
  non-`.workflow/` Edit/Write/MultiEdit `files`, `added`, `removed`, and `changed = added + removed`.
  Size-weighted solved/clean rates divide landed diff totals by all tasks' diff totals; ex-post
  tiers classify `S` (`files <= 4` and `changed <= 150`), `L` (`files >= 15` or `changed >= 800`),
  and `M` otherwise. Note that component medians are non-additive (`median(added) + median(removed) != median(changed)` —
  for example on `1.2.3` solved tasks, separate medians are `+980` added and `-70` removed while
  the median of per-task `changed` is `1,036`).
- **Turn counts and per-turn wait times:** `human_turns_total` matches qualifying `prompt_text`
  human prompts; `assistant_messages_total` deduplicates unique non-sidechain assistant
  `message.id` values (streaming writes multiple JSONL lines per API response). `turn_wait_stats`
  measures each completed turn from the human prompt timestamp to the last non-sidechain
  assistant timestamp before the next qualifying human prompt: `wait_per_turn_active_sec` sums
  adjacent gaps `<=900 s` (`--idle-minutes 15`) while `wait_per_turn_raw_sec` preserves total
  elapsed seconds (`long_pause_turns` counts turns containing a `>900 s` gap). Incomplete
  prompts lacking a following assistant timestamp stay in `human_turns_total` and are excluded
  from timed `measured_turns` statistics (`p25`, `median`, `p75`, `p90`, `mean` via
  nearest-rank index).

## Historical baseline (2026-09-15 .. 2026-10-03, agent-workflow 3.6.0 / 3.7.3)

## Scope

| | |
| --- | --- |
| Sessions | 167 Claude Code sessions, 2026-09-15 .. 2026-10-03 |
| Releases | 3.6.0 (98 sessions) and 3.7.3 (69), the two most used stable releases |
| Projects | 9 private projects (below); agent-workflow itself excluded |
| Coding tasks graded | 97 — 68 features, 26 bugs, 1 performance, 1 migration, 1 refactor |
| Not graded | 70 sessions of investigation (24), working-tree review (13), operations (33) |

## How a task is graded

A task is one session whose purpose was a code change. The lines its successful edits left
behind (8+ characters; lines it removed again itself do not count) are looked up on the
main branch:

| Grade | Rule |
| --- | --- |
| **Solved, clean** | 80% or more of the lines entered `main`, and the same author did not change them within 24 hours |
| **Solved, fixed within 24 h** | Entered `main`, then changed within 24 hours by an author of the commits that brought them in |
| Partial | 30–80% of the lines entered `main` |
| Not in main | Less than 30% |
| No change | The session left no code change |

Entering `main` means the developer accepted the work. It does not mean the work is correct;
the completed [EXP-008](../research/experiments/EXP-008-quality-review-of-accepted-real-tasks.yaml)
reviews a sample under a bounded rubric. Its partial validation retains reviewer-independence
and sampling limitations; it does not turn this observational cohort into independently
verified correctness or a causal workflow benchmark.

## Results

| Metric | All | 3.6.0 | 3.7.3 |
| --- | --- | --- | --- |
| Coding tasks | 97 | 61 | 36 |
| **Solved (entered main)** | **68 (70%)** | 39 (64%) | 29 (81%) |
| **Solved, clean** | **47 (48%)** | 20 (33%) | 27 (75%) |
| Solved, fixed within 24 h | 21 | 19 | 2 |
| Partial / not in main / no change | 13 / 9 / 7 | 11 / 5 / 6 | 2 / 4 / 1 |
| Prompts per task (median) | 9 | 11 | 8 |
| Timestamp-derived session activity per task (median) | 53 min | 61 min | 41 min |
| Delegated calls per task (median) | 4 | 5 | 3 |
| Main-agent final context (median) | 210k | 246k | 170k |
| Token-difference proxy (historically "context saved"), median | 574k | 636k | 531k |

The 3.6.0 period was dominated by large features built over many consecutive sessions, so
the difference between the two columns is not attributed to the release.

### By category

| Category | Tasks | Solved | Clean | Fixed 24 h | Prompts | Session activity |
| --- | --- | --- | --- | --- | --- | --- |
| Feature | 68 | 46 (68%) | 31 (46%) | 15 | 10 | 64 min |
| Bug | 26 | 19 (73%) | 14 (54%) | 5 | 9 | 37 min |
| Performance, migration, refactor | 3 | 3 | 2 | 1 | 8–13 | 43–95 min |

### By delegated calls

82 of 97 tasks delegated to the second agent. A call is one prompt a provider answered;
verify-browser's spec and review stages each count as one.

| Calls | Tasks | Solved | Clean | Fixed 24 h | Prompts | Session activity | Final context | Token-difference proxy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 15 | 8 (53%) | 8 | 0 | 5 | 19 min | 108k | 0 |
| 1–2 | 20 | 14 (70%) | 12 | 2 | 6 | 33 min | 152k | 170k |
| 3–5 | 28 | 23 (82%) | 15 | 8 | 9 | 53 min | 201k | 671k |
| 6+ | 34 | 23 (68%) | 12 | 11 | 16.5 | 101 min | 354k | 1.4M |

Larger tasks drew more calls, so this table describes where delegation was used, not what
it caused.

### What the developer's prompts were

Follow-up prompts per task (mean; the first prompt is the request itself):

| Kind | All | 3.6.0 | 3.7.3 |
| --- | --- | --- | --- |
| Plan | 0.8 | 1.0 | 0.6 |
| Execute / approve | 1.6 | 1.7 | 1.5 |
| **Fix / correction** | **1.5** | 1.8 | 1.0 |
| Question | 2.1 | 2.2 | 1.9 |
| Verify | 1.7 | 1.9 | 1.4 |
| Further exploration | 0.3 | 0.3 | 0.3 |
| New change request | 0.5 | 0.5 | 0.6 |
| Other (reports, summaries, information) | 2.4 | 2.9 | 1.8 |

Prompts are classified from the slash command or the shipped intent map; 85% agreed with a
hand label on 80 samples. Misses were mostly problem reports without a keyword, so the fix
count is a lower bound.

### Main-agent context

| | All | 3.6.0 | 3.7.3 |
| --- | --- | --- | --- |
| Final context, median / p90 | 210k / 491k | 246k / 519k | 170k / 339k |
| Largest context in any task | 694k | 660k | 694k |
| Sessions compacted | 3 | 2 | 1 |
| **Token-difference proxy**, median / p90 | **574k** / 1.8M | 636k / 1.8M | 531k / 1.6M |
| Token-difference proxy, total | 78.7M | 52.4M | 26.3M |
| Token-difference proxy ÷ final context (median) | 2.4× | 2.1× | 2.8× |
| Read fresh by the second agent / returned to the main agent (median) | 583k / 9k | 652k / 13k | 539k / 8k |
| Status line `Saved` (adds reasoning), median / total | 609k / 81.3M | 661k / 54.2M | 547k / 27.2M |
| Digest payload reduction (recorded lower bound), median / total | 8.0k / 929k | 8.5k / 643k | 6.7k / 285k |

**Context saved** is the historical label for a token-difference proxy, not measured
primary-agent context avoided:
what the second agent read fresh (input minus cache read), less the answers that came back
to the main agent. Per task it was a median 2.4 times the main agent's whole final window,
by category 638k for features and 291k for bugs, and 1.4M for tasks with 6 or more calls.
It assumes the main agent would have read what the second agent read, and it includes the
second agent's own fixed overhead per call (its system prompt and instructions, which the
runtime does not separate), so it cannot be treated as a measured context reduction. The status line's
`Saved` badge differs in two ways: it adds the second agent's reasoning, which is output
rather than tokens entering the main agent, and it does not subtract the answers that came
back. Together they make the badge about 3% higher.

The **digest payload reduction** is the recorded lower bound on the answer/digest size
difference: the part of the second agent's answer the digest
stood in for (`premium_context_avoided_tokens`, answer minus digest). The runtime
under-records it — since 2026-09-15 verify-browser's spec and review stages skip the digest
step of the main delegated path, so about 14% is missing from the local streams. The figures
above recover those rows from the archived replies (as recorded: 6.7k median, 779k total).
The badge is unaffected, because those rows carry provider token counts. The same review
rows are logged with command `verify`, so verify counts and verdicts include verify-browser
reviews.

## Projects

| Project | Kind | Stack | Size (source / test files) | Tasks | Solved | Clean | Token-difference proxy (median) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | Frontend of a multi-tenant work-management SaaS | Next.js 16, React 19 | ~570 / 29 | 29 | 19 (66%) | 14 | 763k |
| B | API backend of the same SaaS | Laravel 12 | ~920 / 138 | 23 | 20 (87%) | 14 | 855k |
| C | Finance and operations back-office, in use since 2022 | Laravel 13 | ~3,100 / ~360 | 13 | 8 (62%) | 8 | 213k |
| D | Code-audit automation service run from CI | Python | ~75 / 19 | 10 | 10 (100%) | 4 | 352k |
| E | Internal analytics dashboard with a scheduled ETL job | Next.js 16, Bun | ~100 / 9 | 10 | 5 (50%) | 2 | 395k |
| F | Company operations app (scheduling, permissions), since 2020 | Laravel 13, Vue 2 | ~460 / 16 | 4 | 2 | 1 | 137k |
| G | A second working copy of C, for branch reviews and CI | Laravel 13 | as C | 4 | 3 | 3 | 0 |
| H | HR performance-review frontend | Next.js 16 | ~1,260 / 156 | 3 | 0 | 0 | 984k |
| I | HR attendance app, since 2020 | Laravel 13, Vue 2 | ~520 / 45 | 1 | 1 | 1 | 540k |

H works on a `production` branch, so the main-only rule counts its tasks as not in main. 35
of the 68 solved tasks touched a test file — 20 of them in B, none in A.

## Session cost: the 3.7.3 baseline

Per session rather than per task, all 69 sessions of 3.7.3 (coding and not), from
`tools/maintain/measure_real_use.py`:

| Metric (per session unless stated) | Median | p90 |
| --- | --- | --- |
| Prompts the developer sent | 7 | 17 |
| Prompts before the first edit, sessions that changed code | 4 | 7 |
| Session activity (timestamp gaps over 15 min dropped) | 32.6 min | 98.5 min |
| Files changed, sessions that changed code (49 of 69) | 5 | 19 |
| Lines added / removed, same sessions | 215 / 25 | 1,275 / 170 |
| Delegated calls | 2 | 8 |
| Delegated call duration | 110 s | 499 s |

Corrections: 15% of follow-ups in a hand-labelled sample of 80 (95% interval 8.8–24%).
Delegated ok rate 1.000 over 309 usage rows (222 answered delegated calls); no verify verdict was `pass` (as in CASE-009).

## What these figures support

They support: in daily use on these projects, 70% of coding work reached `main` and 48%
without a fix within a day, at a median of 9 prompts and 53 minutes of timestamp-derived
session activity per task. The historical fresh-input-minus-returned-output proxy has a
median of 574k tokens per task; this does not measure counterfactual context occupancy.

Measurement clarification (2026-11-11): the recorded activity sums adjacent transcript
timestamp gaps with the stated inactivity cutoff. It is neither measured active human
work time nor a measure of time saved. Token differences include delegate overhead and
assume a counterfactual main-agent reading pattern that was not observed. Original figures,
cohorts and formulas are retained.

They do not support: that the workflow raises any of these rates (there is no run without
it), that delegation improves outcomes (delegated tasks are larger), a comparison with
Senior SWE-bench scores (the developer was in the loop and accepted the work), or a
generalisation beyond one developer.

## Recounting

Both tools are read-only and print JSON; project names become letters unless
`--show-names`.

```text
python tools/maintain/measure_task_outcomes.py --projects-root <projects> \
    --labels <labels.json> --version 3.6.0 --version 3.7.3
python tools/maintain/measure_real_use.py --projects-root <projects> --version 3.7.3

# Exoma cohort (CASE-036)
python tools/maintain/measure_task_outcomes.py --projects-root <projects> \
    --labels <labels.json> --version 0.3.0 --version 1.0.0 --version 1.0.2 \
    --version 1.1.0 --version 1.1.2 --version 1.2.0 --version 1.2.1 --version 1.2.3
python tools/maintain/measure_real_use.py --projects-root <projects> --version 1.2.3
```

The task labels (one category per session transcript) were assigned by the main agent and
have not been reviewed by the maintainer yet. They live in the maintainer's git-ignored
drafts area, beside the transcripts and usage streams they describe, so none of these
figures can be recounted from a clone of this repository — only on the machine that holds
the sessions.
