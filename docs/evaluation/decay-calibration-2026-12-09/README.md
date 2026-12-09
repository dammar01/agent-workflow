# Uncited-decay calibration for Exoma 1.4.0, 2026-12-09

Exoma 1.4.0 scales a fact's rank score by its uncited streak: consecutive serves without a
citation fall into tiers, and each tier multiplies the score by a factor. The floor still sees
the raw score, so decay only reorders and never drops a fact. The candidate shipped the tiers
uncalibrated (`[3, 6, 10]` / `[0.85, 0.7, 0.5]`); this replay chose the defaults.

Runtime under study: Exoma `05b9d25e5ff14136b62522b21e8ded15d8cd8904` (the pin in
`pyproject.toml`). Results: [results.json](results.json), written by `metrics.write_export`
with the projects masked as `PA`–`PV`.

## Method

`tools/maintain/audit_knowledge_lifecycle.py` replays archived exploration and reasoning calls
in `recorded_at` order against the facts captured before each call (EXP-B1). This run added one
`tiered_decay` arm per table of a 4×3 grid:

- thresholds `[2,4,8]`, `[3,6,10]`, `[4,8,12]`, `[5,10,15]`
- factors `[0.9,0.8,0.6]`, `[0.85,0.7,0.5]`, `[0.75,0.5,0.25]`

Each arm ranks as `fact_store.load_relevant` does: `relevance` against the floor on the raw
score, then `score *= uncited_decay_factor(streak, tiers)`, the same rank tuple and the
per-role limit. Streaks live in memory per arm: a served fact resets on a citation of its
anchor in the archived answer and grows otherwise, on calls whose usage row is not `ok: false`.
The archive has no reuse flag, so reuse hits are not told apart. Nothing in a project is written.

`anchor_only` is undecayed ranking. A false eviction is a fact `anchor_only` served and the
answer cited that the arm did not serve.

The selection rule was fixed in code (`select_decay_default`) before the sweep ran: the highest
citation precision among arms whose false-eviction rate against `anchor_only` is at most 5% and
whose precision beats `anchor_only`; ties go to fewer evictions, then the milder table; no arm
qualifying means decay ships off.

Command (both project roots in one run, so the rule sees one aggregate):

```text
uv run --no-sync python tools/maintain/audit_knowledge_lifecycle.py --projects-root <personal-root> --project <each project under the second root> --output-json <scratch>/decay-raw.json --export <scratch>/decay-export.json
```

## Results

22 projects, 2871 calls replayed (94 skipped for an empty task or answer, 1 for a missing
prompt or output, 1 project without a store). 2175 calls had more over-floor candidates than
the role limit, so decay could change what was served.

| Arm | Served | Cited | Precision | False evictions | Rate vs `anchor_only` | Set changed (calls) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `anchor_only` | 8534 | 990 | 0.1160 | 0 | 0.0000 | 0 |
| `t2-4-8 f0.75-0.5-0.25` | 8534 | 1164 | 0.1364 | 211 | 0.2131 | 1785 |
| `t2-4-8 f0.85-0.7-0.5` | 8534 | 1139 | 0.1335 | 134 | 0.1354 | 1594 |
| `t2-4-8 f0.9-0.8-0.6` | 8534 | 1113 | 0.1304 | 96 | 0.0970 | 1436 |
| `t3-6-10 f0.75-0.5-0.25` | 8534 | 1137 | 0.1332 | 166 | 0.1677 | 1693 |
| `t3-6-10 f0.85-0.7-0.5` (former default) | 8534 | 1122 | 0.1315 | 99 | 0.1000 | 1475 |
| `t3-6-10 f0.9-0.8-0.6` | 8534 | 1106 | 0.1296 | 63 | 0.0636 | 1316 |
| `t4-8-12 f0.75-0.5-0.25` | 8534 | 1128 | 0.1322 | 124 | 0.1253 | 1577 |
| `t4-8-12 f0.85-0.7-0.5` | 8534 | 1105 | 0.1295 | 84 | 0.0848 | 1355 |
| `t4-8-12 f0.9-0.8-0.6` | 8534 | 1091 | 0.1278 | 51 | 0.0515 | 1222 |
| `t5-10-15 f0.75-0.5-0.25` | 8534 | 1107 | 0.1297 | 105 | 0.1061 | 1481 |
| `t5-10-15 f0.85-0.7-0.5` | 8534 | 1088 | 0.1275 | 63 | 0.0636 | 1248 |
| **`t5-10-15 f0.9-0.8-0.6`** | 8534 | 1071 | 0.1255 | 34 | 0.0343 | 1088 |

Every arm serves the same number of facts and raises precision by serving cited facts in place
of uncited ones; stronger decay gains more and evicts more. One arm qualifies under the rule:
`[5, 10, 15]` / `[0.9, 0.8, 0.6]`, precision `0.1255` (+8.2% relative to `0.1160`) with a
false-eviction rate of `3.43%`. Exoma sets it as the 1.4.0 default.

Per project, the chosen arm cites more in 11 projects, fewer in 4 and the same in 7; two
projects carry 52 of the 81 net citations gained. Decay also reorders the served list in 1311
calls, which changes the evidence-reuse fingerprint for those tasks.

## Limits

- A replay scores answers written under the ranking that was live at the time. A fact the
  live ranking never served can count as cited only when its anchor was cited anyway, so the
  figures estimate rather than measure the effect of serving a different set.
- One developer's projects, one machine, mostly Exoma 1.3.x-era archives.
- The harness reimplements Exoma's rank loop; a later change to `load_relevant` needs the
  arm updated before a recalibration.
- `tool_commit` is null in the export: Exoma's `metrics.tool_commit()` resolves the installed
  Exoma package rather than this repository, so it cannot name the harness revision (an
  uncommitted tree would show `+dirty`, not null). The harness ran from an uncommitted working
  tree on top of `35f660d` and is committed together with this receipt.
