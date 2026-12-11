# Exoma 2ec2b48 staging (v1.4.1), 2026-12-11

Runtime: `2ec2b48e70efe17915dfa6fae45b39388b0d0648`, Exoma `1.4.1`, tag `v1.4.1`.

**This is post-release verification.** Exoma tagged and published `v1.4.1` on 2026-12-10, before
this downstream staging ran. `RELEASE.md` orders staging before the tag. This receipt therefore
records that the released commit passes here; it does not claim that the release gate was met in
order.

The manifest (`pyproject.toml`), the generated lockfile (`uv.lock`) and the project `.venv`
installation all name this exact commit. The installed dependency was not patched.

| Check | Observed result | Boundary |
| --- | --- | --- |
| Exoma CI | `gh run view`: `ci` run 48485610993 `completed/success`, 26/26 jobs; `publish` run 48492044444 `completed/success`, 27/27 jobs; both on `2ec2b48`, 2026-12-10 06:13 and 07:00 UTC | Verified through the GitHub API on 2026-12-11 |
| Lock and installation | `uv lock`: `exoma v1.4.0 (dbc21fcc) -> v1.4.1 (2ec2b48e)`; `uv sync --locked`: exit 0. `importlib.metadata`: version `1.4.1`; `direct_url.json` `commit_id` and `requested_revision` `2ec2b48e…`; package loaded from `<project>/.venv` | Full SHA in `pyproject.toml` and both `uv.lock` entries; `uv run -I` keeps a global Exoma out |
| Default suites | `uv run python tests/run.py --keep-going`: exit 0, 12/12 suites passed (`harnesses`, `e2e`, `research`, `research-closure`, `fact-replay`, `real-use`, `blind-sample`, `knowledge-exp`, `followup-suite`, `lifecycle-audit`, `stage2-suite`, `v14x-contracts`) | No suite failed, skipped or was left out |
| Research integrity | `check_research.py --git`: exit 0, `180` records, `0` warnings. `--drafts`: exit 0, `180` records, `6` warnings, all `uncommitted` commit markers on local draft DECs (DEC-063, DEC-072 to DEC-076) | Tracked records plus local drafts |
| Quota-free E2E | [e2e-quota-free.json](e2e-quota-free.json): `tools/e2e/e2e.py` without `--full` reports `not_run` (1 informational skip) | Without `--full` this script only checks that it can run; the quota-free staging regressions are the `e2e` default suite above |
| All-provider E2E (`--full --all`) | [all-e2e-2ec2b48.json](all-e2e-2ec2b48.json): exit 0, verdict `pass`, 41/41 checks (dependency identity plus 10 per provider), 0 failed, 0 skipped; expected, locked and installed pin all `2ec2b48…`; 2026-12-11 03:18–03:20 UTC | `agy` / `gemini-4-hydrogen-low`, `claude` / `claude-sonnet-5-5`, `codex` / `gpt-6-luna`, `opencode` / `opencode/deepseek-v4.1-flash-free`, the same matrix as the 2026-12-09 staging; delegated `explore` and local `sweep` only |
| Host acceptance | See below: command-only install, approval recording, verify-browser replay, Claude usage fixture | Hook scripts run directly with synthetic input in an isolated home; Claude Code itself did not load them |

All four providers were run because v1.4.1 changed the Claude adapter. `RELEASE.md` requires
one provider and recommends all four.

```text
uv run python -I tools/e2e/e2e.py --full --all --model opencode=opencode/deepseek-v4.1-flash-free,codex=gpt-6-luna,agy=gemini-4-hydrogen-low,claude=claude-sonnet-5-5 --report-json <scratch>/all-e2e-2ec2b48.json
```

The JSON receipts keep every outcome and timestamp. Absolute project paths are replaced with
`<project>`. They hold no raw provider output and no inherited environment. The E2E report does
not export per-provider token usage, so none is recorded here.

## Host acceptance of the v1.4.1 changes

Setup: `exoma install claude --only-command --no-input --provider claude --model claude-sonnet-5-5`
was run with `HOME`, `USERPROFILE` and `CLAUDE_CONFIG_DIR` pointed at a scratch home. Then
`exoma init` and the installed hook scripts ran in a scratch git project, with `LOCALAPPDATA` and
`APPDATA` also pointed at scratch. Hook input was synthetic JSON in Claude Code's hook shape.

**Command-only approval.**

- The install recorded `only_command: true`.
- Its `CLAUDE.md` block states that natural language is not mapped to a command.
- `settings.json` still registers `intent-gate-set` on `UserPromptSubmit`, `intent-gate-check` and
  `execution-gate` on `PreToolUse`, and `session-bind` on `SessionStart`.
- An NL prompt that matches the analyze map ("analisis kenapa login lambat") produced no intent
  hint and no marker.
- `/.execute -y` wrote `execute.token` in 26 of 27 hook runs (the miss is described below).
- A plain "kerjakan sekarang" wrote no token.
- `/.commit …` wrote `commit.marker`.
- An explicit `/.analyze …` armed `delegated.marker`.

**Verify-browser replay.**

- After a `/.verify-browser …` prompt, `delegate-select` and dispatch with `--request` ran twice in
  the same turn.
- Both runs ended `[VERIFICATION] verdict: INCOMPLETE` with `e2e preflight: request_missing`.
- Neither run wrote `verify-turn.json`, and the second dispatch was accepted.
- With `verify-turn.json` present (written by hand, as an actual browser verdict would write it;
  Exoma `cli.py` writes it only when `_browser_run_reached`), `intent-gate-check` refused a third
  dispatch: exit 2, `Verification already ran in this turn`.
- The next user prompt removed the flag.

**Claude usage accounting.**

- `ClaudeAdapter.extract_usage` on a result event with `input_tokens` 38, `cache_read_input_tokens`
  944,000, `cache_creation_input_tokens` 1,200 and `output_tokens` 500 returned `input_tokens`
  945,238 and `cached_input_tokens` 944,000. That is fresh input plus cache read plus cache write,
  with cached input as the cache read alone, as the v1.4.1 release notes define it.
- An event without cache fields kept `cached_input_tokens` `None`.
- Claude totals recorded under v1.4.1 are therefore not comparable with earlier Claude totals.
  This is a change of definition, not of usage.

**One unexplained miss.** In the first prompt sequence after `session-bind`, `/.execute -y` left
no `execute.token` and the following `/.analyze …` left no `delegated.marker`; `commit.marker` in
the same sequence was written. No `hook_error` was recorded in `gate-skips.jsonl`. Calling
`record_approvals` directly then wrote the token, and 26 further hook runs did too: 3 on their
own, 3 after an NL prompt and 20 after a `/.analyze` prompt. Both missing files are written through a temporary file and
`os.replace`, the written one is not; a transient rename failure on Windows would fit but is not
shown. Reported for Exoma to look at; not reproduced.

## Notes on this run

The scratch install was started from this repository's root with `LOCALAPPDATA` not yet
redirected, so it also:

- replaced the per-user `second_agent.seed.claude.json` (now `provider=claude`,
  `claude-sonnet-5-5`);
- upgraded this repository's git-ignored `.workflow` from tool `1.4.0` to `1.4.1`, matching
  the package the pin now installs.

The later scratch steps redirected both.

Environment: Windows 11 (10.0.26300), Python 3.13.11, uv 0.11.8, Claude Code 2.1.345,
codex-cli 0.173.0, opencode 1.19.6, agy 1.5.28. Suites and research checks ran 2026-12-11
03:16–03:18 UTC; E2E 03:18–03:20 UTC; host checks 03:22–03:27 UTC.

## Not covered

- Claude Code loading the installed hooks in a live session. The checks above run the hook
  scripts directly, because a scratch config home has no signed-in account.
- An actual Playwright browser verdict consuming the verification turn. The flag was written by
  hand to test the refusal and the clearing.
- Hosts other than Claude Code for command-only mode.
- The complete live `plan` / `approval` / `execute` / `verify` lifecycle with a provider.
- Scientific validation of any research record. Staging is not a research gate (`RELEASE.md`).
