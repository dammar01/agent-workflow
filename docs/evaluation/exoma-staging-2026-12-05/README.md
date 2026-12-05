# Exoma 3f9c73ad staging (v1.3.3 candidate), 2026-12-05

Candidate: `3f9c73ad306e1c5c954c4a2540b98a0237b2360b` (Exoma `1.3.3` candidate on `main`, pre-tag).
The manifest (`pyproject.toml`), generated lockfile (`uv.lock`), and project `.venv` installation identify this exact commit. The installed dependency was not patched.

Technical CLI staging passed on Windows with Codex `gpt-6-luna`: 11 checks passed, zero failed, and zero skipped.

| Check | Observed result | Boundary |
| --- | --- | --- |
| Exoma `main` & CI | `git ls-remote` reports `main` at `3f9c73ad306e1c5c954c4a2540b98a0237b2360b`; 26/26 Exoma CI check-runs (`completed/success`, including all `dist` wheel/sdist cells) | Verified via GitHub API on 2026-12-05; tag `v1.3.3` not yet created |
| Lock and installation | `uv lock` and `uv sync --locked` (outside sandbox for GitHub fetch): exit 0, `exoma==1.3.3` | Full Git SHA pinned in `pyproject.toml` and `uv.lock` |
| Default suites (unsandboxed) | `uv run --no-sync python tests/run.py --keep-going`: exit 0, 9 suites passed (`harnesses`, `e2e`, `research`, `research-closure`, `fact-replay`, `real-use`, `blind-sample`, `knowledge-exp`, `followup-suite`) | Prior sandboxed run failed 3/9 (`e2e`, `research-closure` process-tree cleanup, `knowledge-exp` msys2 `0xC0000022`); unsandboxed passed 9/9 |
| Research integrity | `uv run --no-sync python tools/maintain/check_research.py --git`: exit 0 (`157` records, `0` warnings); `--drafts`: exit 0 (`157` records, `6` warnings on pre-existing draft `uncommitted` markers) | Tracked research records + local drafts |
| Codex E2E (`--full`) | [codex-e2e.json](codex-e2e.json): exit 0, 11 checks passed, 0 failed, 0 skipped | Outside sandbox; `codex` / `gpt-6-luna`, 300s delegated timeout; fresh delegated `explore` and local `sweep` |

Command used for the passing `--full` run:

```text
uv run --no-sync python -I tools/e2e/e2e.py --full --provider codex --model gpt-6-luna --delegated-timeout 300 --report-json docs/evaluation/exoma-staging-2026-12-05/codex-e2e.json
```

The public JSON receipt preserves all outcomes and timestamps; the three absolute `<project>/.venv/...` paths are replaced with `<project>` paths, and it contains no raw provider output or inherited environment.

Other bundled providers (`opencode`, `agy`, `claude`) were not run live under `--full` here. CLI staging covers delegated `explore` and local `sweep`; it does not establish deployed hooks, the complete live `plan`/`approval`/`execute`/`verify` lifecycle, Exoma's six-cell native update matrix, or scientific validation.
