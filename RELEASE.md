# Staging procedure

This repository releases nothing. The runtime is released from
[Exoma](https://github.com/dammar01/Exoma) (its `RELEASE.md`); before an Exoma version is
tagged, its candidate commit is staged here (Exoma `RELEASE.md` step 6b). Every step below
is a command that already exists in the repo — this file only fixes their order and makes
skipping one visible.

## What pins the runtime

`pyproject.toml` names one Exoma commit as a git dependency, and `uv.lock` records what it
resolved to. That pin is the only place the runtime under study is chosen: the suites, the
harnesses and the staging run all import or invoke that Exoma, never a copy in this tree.

Current pin: `2ec2b48e70efe17915dfa6fae45b39388b0d0648` (Exoma `1.4.1`, tag `v1.4.1`). Exoma tagged and published it on 2026-12-10, before this staging ran, so the staging is post-release verification rather than the gate step 5 describes.
All twelve default suites (`tests/run.py --keep-going` on Windows), research checks (`180` records), and live full E2E staging for all four providers (`--full --all`: `agy`, `claude`, `codex`, `opencode`, `41/41` checks; [2026-12-11 staging receipt](docs/evaluation/exoma-staging-2026-12-11/README.md)) passed on `2ec2b48`; command-only approval recording and verify-browser replay were checked by running the installed hooks in a scratch home, while live hook loading and deployment remain separate.

Previous candidates: `dbc21fcc2f3af97898b8d7cbfb85e9bb0da39e7c` (Exoma `1.4.0` candidate with the calibrated uncited-decay defaults, pre-tag; 12 default suites, `158` records, and `41/41` all-provider E2E in [2026-12-09 staging receipt](docs/evaluation/exoma-staging-2026-12-09/README.md#re-staged-on-dbc21fc)), `05b9d25e5ff14136b62522b21e8ded15d8cd8904` (Exoma `1.4.0` candidate before the decay calibration; 12 default suites after the `followup-suite` harness fix, `158` records, and `41/41` all-provider E2E in [2026-12-09 staging receipt](docs/evaluation/exoma-staging-2026-12-09/README.md)), `3f9c73ad306e1c5c954c4a2540b98a0237b2360b` (Exoma `1.3.3` candidate `main`, pre-tag; 9 default suites, `157` records, and `11/11` Codex `gpt-6-luna` E2E in [2026-12-05 staging receipt](docs/evaluation/exoma-staging-2026-12-05/README.md)), `9cb641a6bf10bc8668af60bbddfcdb335e6dc8c6` (Exoma `1.3.1` candidate `main`, pre-tag; 9 default suites, `156` records, and `11/11` Codex `gpt-6-luna` E2E in [2026-12-02 staging receipt](docs/evaluation/exoma-staging-2026-12-02/README.md)), `57933e9af3ad6d8d6d71f8b27aefcf23b177bfb3` (Exoma `1.3.0` `main`; local default suites and `EXP-023`–`EXP-027` ran on this pin without live `e2e.py --full`), `1c9d08609fc474dc1ee41f915f2d58a8057cfc90` (Exoma `1.2.3`;
its 2026-11-25 staging snapshot — archive removed from working tree and preserved in git history — recorded all 26
Exoma CI jobs, seven downstream suites, 137 research records, 11/11 live Codex E2E
(`gpt-6.1-sol`), six Windows updater handoffs, and Chromium smoke passing, while
interactive host approval and deployment remained outside CLI E2E coverage),
`b39cc7acbaaefc206b997d12aaab061def49ba3a` (Exoma `1.0.2`,
[2026-11-13 staging receipt](docs/evaluation/exoma-staging-2026-11-13/README.md)) and
`38fb1df4f7d053d7cad1abe1a38e0f0cb9707b41` (Exoma `1.0.2`).
The [2026-11-12 staging receipt](docs/evaluation/exoma-staging-2026-11-12/README.md)
records seven passing default suites, research checks, candidate bundle integrity,
successful Exoma CI and a real Codex E2E run. The pin and receipt were committed in
`066dbfdeefdcab3303f904e183275c7f21f6dc7b`. A subsequent
[installed-host recheck](docs/evaluation/exoma-staging-2026-11-12/README.md#installed-host-recheck-2026-11-12)
reports Exoma `1.0.2`, doctor READY and installation READY, including the installed
Codex auto-review context. The later
[live-session observations](docs/evaluation/exoma-staging-2026-11-12/README.md#live-session-observations-2026-11-12)
confirm an active Codex preflight hook, a successful delegated documentation
review and a runtime-run research check. The complete formal
plan/approval/execute/verify lifecycle remains unverified.
[DEC-086](docs/research/decisions/DEC-086-exoma-a965cf20-has-identity-specific-staging-evidence.yaml)
preserves source results for `a965cf20`; DEC-084 concerns the historical `1071c2f` pin.

## Staging a candidate

1. **Candidate is green in Exoma.** The commit is on Exoma `main` and its CI (including the
   wheel install in the `dist` job) passed.

2. **Move the pin.** Edit the commit in the `exoma @ git+https://...@<commit>` line of
   `pyproject.toml`, then:

   ```
   uv lock
   uv sync --locked
   ```

3. **Run the suites.** The harness check comes first by design: the measurement tools reach
   into Exoma internals, and an import that broke names the harness instead of failing
   halfway through a measurement.

   ```
   uv run python tests/run.py --keep-going
   uv run python tools/maintain/check_research.py --git
   ```

   When `docs/research-drafts/` exists locally, also run `check_research.py --drafts`: CI has
   no drafts to check.

4. **Delegated end-to-end run.** Real provider, real quota:

   ```
   uv run python -I tools/e2e/e2e.py --full --provider <opencode|codex|agy|claude> --model <id> --report-json staging-report.json
   ```

   One provider is the gate; running every provider the pin ships is recommended, since a
   pin can change each adapter. The model is per provider, so that run takes pairs, and a
   provider left without one fails before any call:

   ```
   uv run python -I tools/e2e/e2e.py --full --all --model opencode=<id>,codex=<id>,agy=<id>,claude=<id> --report-json staging-report.json
   ```

   The model is required: the seed Exoma ships leaves it unset, and the run refuses before
   any call rather than failing at the provider.

   Skipping it means the candidate never ran a real delegated call here — say so in the
   report back to Exoma rather than leaving it implied.

   `-I` avoids inheriting a caller's `PYTHONPATH` or user-site package. The harness still
   requires the manifest, lock and loaded installation metadata to name the same Git pin
   before dispatch. This is source-identity metadata, not a byte-level package audit.
   Every requested provider/model is checked before any dispatch.

   Full success requires git setup, init, provider selection, delegated `explore` and
   local `sweep` for each requested provider. A skipped/missing required stage, malformed
   payload, nonzero process or timeout fails the run. Cached evidence does not satisfy
   the delegated check. Without `--full` the output is informational `not_run` and spends
   no quota; it is not provider acceptance.

   `--setup-timeout` defaults to 120 seconds per setup process and
   `--delegated-timeout` to 900 seconds per runner process. These configurable engineering
   limits are not measured latency claims. A timeout bounds the owned process tree;
   cleanup of detached runtime jobs is not independently established.

   The optional JSON receipt names expected/observed pin, interpreter/package location,
   requested stages, attempted outcomes, exit codes, timeout categories and coverage
   limits. It does not export inherited environment or raw provider output.

5. **Report back.** A failure is fixed in Exoma and the candidate is re-staged from step 1.
   Runtime defects are fixed in Exoma; harness defects are fixed here and the checks
   rerun. The installed dependency is never patched to make a candidate pass. When everything
   passes, commit the moved pin; Exoma then tags.

## Experiments and the pin

An experiment records the Exoma version it ran against in its own `version_under_test`
(`docs/research/schema.yaml`), not this repository's pin at the time it is read. Records
that ran before the move to Exoma name an agent-workflow version (3.9.0 and earlier) and
stay as they are. Research validation is not a staging gate: a candidate may be staged with
records `observed` or `not_validated`, provided their disposition says so honestly
(`docs/research/CONTRACT.md` §14).

## What CI already covers

`.github/workflows/ci.yml` runs step 3 on every push and pull request, on Linux and Windows,
against the commit `uv.lock` records. The delegated run (`.github/workflows/e2e-full.yml`) is
manual: it exists to spend quota deliberately, not on a schedule.

The twelve default suites (see `tests/run.py`, plus the opt-in `research-closure-measure` suite) include quota-free `e2e` staging regressions, `knowledge-exp`, `followup-suite`, `lifecycle-audit`, `stage2-suite`, `v14x-contracts`, and the `harnesses` import gate covering `tools/maintain/`, `tools/e2e/`, `tools/sim/install_matrix.py`, and `tools/sim/sim_flows.py`. The test entry point
restarts in isolated Python mode so a calling Exoma runtime's `PYTHONPATH` cannot substitute
its global package for the project's installed dependency. Local passes do not establish
remote CI outcomes or a real provider run.

## Separate host acceptance

CLI staging covers delegated exploration and local sweep. It does not deliver host events
or verify the complete plan/approval/execute/verify lifecycle. For the actual host to be
used, record a separate disposable-project session:

1. Identify the package and installed hook, and observe that the host loaded/trusted it.
2. Record a plan and observe rejection of execution without approval.
3. Obtain a genuine user approval event, then observe scoped execution.
4. Record execute-end and verification outcomes with sanitized evidence references.

A checklist, fixture-written token or portable policy test is not proof of live user
approval. Runtime/host defects go to Exoma. Host identity and loading not observed remain
`not_verified`. The [engineering checkpoint](docs/evaluation/README.md#engineering-readiness-checkpoint-2026-11-11)
keeps these results separate from local regression and scientific evidence.
