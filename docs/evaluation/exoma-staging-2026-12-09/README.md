# Exoma 05b9d25 staging (v1.4.0 candidate), 2026-12-09

Candidate: `05b9d25e5ff14136b62522b21e8ded15d8cd8904` (Exoma `1.4.0` candidate on `main`, pre-tag).
The manifest (`pyproject.toml`), generated lockfile (`uv.lock`), and project `.venv` installation identify this exact commit. The installed dependency was not patched.

Technical CLI staging passed on Windows with all four bundled providers under `--full`: 41 checks passed, zero failed, and zero skipped.

| Check | Observed result | Boundary |
| --- | --- | --- |
| Exoma `main` & CI | `git ls-remote` reports `main` and `dev` at `05b9d25e5ff14136b62522b21e8ded15d8cd8904`; 52/52 Exoma CI check-runs `completed/success` (26 jobs each in the `dev` and `main` runs, including all `dist` wheel/sdist cells) | Verified via GitHub API on 2026-12-09; tag `v1.4.0` not yet created |
| Lock and installation | `uv lock` and `uv sync --locked`: exit 0, `exoma` `1.3.3 (3f9c73ad)` → `1.4.0 (05b9d25e)` | Full Git SHA pinned in `pyproject.toml` and `uv.lock` |
| Default suites | `uv run --no-sync python tests/run.py --keep-going`: exit 0, 12 suites passed (`harnesses`, `e2e`, `research`, `research-closure`, `fact-replay`, `real-use`, `blind-sample`, `knowledge-exp`, `followup-suite`, `lifecycle-audit`, `stage2-suite`, `v14x-contracts`) | The first run on this pin failed 11/12: `followup-suite` (harness defect below). After the harness fix, `followup-suite` and `harnesses` passed alone, then the full 12/12 run above |
| Research integrity | `uv run --no-sync python tools/maintain/check_research.py --git`: exit 0 (`158` records, `0` warnings); `--drafts`: exit 0 (`158` records, `6` warnings on pre-existing draft `uncommitted` markers) | Tracked research records + local drafts |
| All-provider E2E (`--full --all`) | [all-e2e.json](all-e2e.json): exit 0, 41 checks passed (dependency identity + 10 per provider), 0 failed, 0 skipped | `agy` / `gemini-4-hydrogen-low`, `claude` / `claude-sonnet-5-5`, `codex` / `gpt-6-luna`, `opencode` / `opencode/deepseek-v4.1-flash-free`; 120s setup and 900s delegated timeouts; fresh delegated `explore` and local `sweep` |

Command used for the passing `--full` run (report written outside the tree, then copied here):

```text
uv run python -I tools/e2e/e2e.py --full --all --model opencode=opencode/deepseek-v4.1-flash-free,codex=gpt-6-luna,agy=gemini-4-hydrogen-low,claude=claude-sonnet-5-5 --report-json <scratch>/staging-report.json
```

The public JSON receipt preserves all outcomes and timestamps; the three absolute `<project>/.venv/...` paths are replaced with `<project>` paths, and it contains no raw provider output or inherited environment.

## Harness defect fixed here

`followup-suite`'s Tier-0 `evidence_reuse_t0` probe asked the same task under a different execution context and expected `no_prior`. Exoma 1.4.0 records `task_hash` on evidence rows and names that miss `context_changed` (Exoma `src/exoma/core/evidence/evidence_store.py`, documented in its v1.4.0 release notes). The runtime behavior is intended, so the probe in `tools/maintain/run_followup_suite.py` now expects `context_changed`; Exoma was not changed.

## Exoma-side gates on the same commit

Run in the Exoma checkout at `05b9d25` on the same Windows machine, recorded in Exoma's v1.4.0 release notes rather than here:

- `tests/run.py` full suite, `e2e-smoke` (real Chromium) and quota-free `tools/e2e/e2e.py` (142 passed, 1 opt-in skip) passed.
- `tools/e2e/e2e.py --full` passed 149/149 per provider for the same four provider/model pairs.
- `native_update_gate.py matrix`: all six native Windows strict handoff cells (uv/pipx/pip × Python 3.11/3.13) qualified; `validate` re-checked the receipts in Exoma's git-ignored `.workflow/release-evidence/`.

## Not covered

CLI staging covers delegated `explore` and local `sweep`; it does not establish deployed hooks, the complete live `plan`/`approval`/`execute`/`verify` lifecycle, or scientific validation. The uncited-decay calibration replay named in Exoma's v1.4.0 compatibility notes was not run in this staging; the maintainer deferred it to a manual run before tagging.

## Re-staged on dbc21fc

The uncited-decay calibration ([receipt](../decay-calibration-2026-12-09/README.md)) changed
Exoma's runtime defaults, so the candidate moved to
`dbc21fcc2f3af97898b8d7cbfb85e9bb0da39e7c` (`[5, 10, 15]` / `[0.9, 0.8, 0.6]`; no other
runtime change since `05b9d25`). It was re-staged the same day on Windows:

| Check | Observed result | Boundary |
| --- | --- | --- |
| Exoma `main` & CI | `git ls-remote` reports `main` at `dbc21fcc2f3af97898b8d7cbfb85e9bb0da39e7c`; CI run 48229528088 had 24/26 jobs `completed/success` (every `dist` cell, POSIX permissions, Linux and macOS source suites) when the maintainer cancelled it; the two Windows source suites did not finish | The tagged documentation-only successor reruns all of CI on the same runtime; Exoma's full suite passed locally on Windows on this tree |
| Lock and installation | `uv lock` and `uv sync --locked`: exit 0, `exoma` `1.4.0 (05b9d25e)` → `1.4.0 (dbc21fcc)` | Full Git SHA pinned in `pyproject.toml` and `uv.lock` |
| Default suites | `uv run --no-sync python tests/run.py --keep-going`: exit 0, all twelve suites passed, including `fact-replay`, `lifecycle-audit`, `stage2-suite` and `v14x-contracts` under the new defaults | No harness change was needed |
| Research integrity | `check_research.py --git`: exit 0 (`158` records); `--drafts`: exit 0 | Tracked research records + local drafts |
| All-provider E2E (`--full --all`) | [all-e2e-dbc21fc.json](all-e2e-dbc21fc.json): exit 0, 41 checks passed, 0 failed, 0 skipped | Same four provider/model pairs, timeouts and sanitization as above |
