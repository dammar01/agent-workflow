"""EXP-035 driver: run each scheduled run as one headless Claude Code turn.

    python tools/maintain/exoma_ab/run_headless.py [--only RUN_ID ...] [--limit N] [--exoma PATH] [--dry-run]

For every run in ~/exoma-ab/schedule.json (or --only) that has not finished, it prepares the
tree (prepare.py), then sends the task prompt once, on stdin:

    claude -p --model <model_flag> --effort <effort> --permission-mode <mode>
           --permission-prompts none --output-format json --session-id <uuid>
           --settings <run-settings.json> [--safe-mode]          (cwd = the run tree)

The native arm adds --safe-mode; the Exoma arms load the installed ~/.claude. Both arms get the
same settings file, which only switches off the third-party plugins. Variables a parent Claude
Code session sets (CLAUDECODE, CLAUDE_CODE_SAFE_MODE, ...) are removed from the child's
environment so that the parent's own mode never leaks into a run. A finished run is never
re-run: delete its run dir to redo it.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare  # noqa: E402

OUT, TASKS = prepare.OUT, prepare.TASKS
KEEP_ENV = {"CLAUDE_CODE_GIT_BASH_PATH"}
IGNORED_PATHS = (".workflow/", "graphify-out/")


def child_env() -> dict:
    env = {k: v for k, v in os.environ.items()
           if not ((k.startswith("CLAUDE_CODE_") and k not in KEEP_ENV)
                   or k in {"CLAUDECODE", "CLAUDE_PID", "CLAUDE_CONFIG_DIR"})}
    env["PYTHONUTF8"] = "1"
    return env


def settings_file() -> Path:
    path = OUT / "run-settings.json"
    prepare.write_json(path, {"enabledPlugins": {name: False for name in TASKS["disabled_plugins"]}})
    return path


def argv(manifest: dict, session_id: str) -> list[str]:
    exe = shutil.which("claude")
    if not exe:
        raise SystemExit("claude is not on PATH")
    args = [exe, "-p", "--model", TASKS["model_flag"], "--effort", TASKS["effort"],
            "--permission-mode", TASKS["permission_mode"], "--permission-prompts", "none",
            "--output-format", "json", "--session-id", session_id, "--settings", str(settings_file())]
    if manifest.get("safe_mode"):
        args.append("--safe-mode")
    return args


def parse_output(stdout: str) -> tuple[dict | None, dict | None]:
    """(result event, init event) from `--output-format json`: a list of events, or one result object."""
    try:
        parsed = json.loads(stdout)
    except ValueError:
        return None, None
    events = parsed if isinstance(parsed, list) else [parsed]
    events = [e for e in events if isinstance(e, dict)]
    result = next((e for e in reversed(events) if e.get("type") == "result"), None)
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), None)
    return result, init


def worktree_changes(tree: str) -> list[str]:
    lines = subprocess.run(["git", "-C", tree, "status", "--porcelain", "--untracked-files=all"],
                           capture_output=True, text=True).stdout.splitlines()
    paths = [line[3:].strip().strip('"') for line in lines if len(line) > 3]
    return sorted(p for p in paths if not p.startswith(IGNORED_PATHS))


def run_one(run_id: str, exoma: str | None, dry_run: bool) -> str:
    run_dir = OUT / "runs" / run_id
    manifest = prepare.read_json(run_dir / "run.json")
    if manifest and (manifest.get("headless") or {}).get("state") in {"done", "failed", "timeout"}:
        return "skipped"
    if dry_run:
        print(f"  would run {run_id}")
        return "dry-run"
    if manifest is None:
        manifest = prepare.prepare_run(run_id, exoma)
    task = prepare.task_by_id(manifest["task"])
    session_id = str(uuid.uuid4())
    command = argv(manifest, session_id)
    before = worktree_changes(manifest["tree"])
    headless = {"state": "running", "session_id": session_id, "argv": command[1:], "started_at": prepare.now(),
                "files_before": before}
    manifest["headless"] = headless
    prepare.write_json(run_dir / "run.json", manifest)
    started = time.monotonic()
    timeout = TASKS["run_timeout_minutes"] * 60
    try:
        done = subprocess.run(command, input=task["prompt"], cwd=manifest["tree"], env=child_env(),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        stdout, stderr, code, state = done.stdout, done.stderr, done.returncode, None
    except subprocess.TimeoutExpired as expired:
        stdout = expired.stdout.decode("utf-8", "replace") if isinstance(expired.stdout, bytes) else (expired.stdout or "")
        stderr = expired.stderr.decode("utf-8", "replace") if isinstance(expired.stderr, bytes) else (expired.stderr or "")
        code, state = None, "timeout"
    (run_dir / "claude-output.json").write_text(stdout, encoding="utf-8")
    (run_dir / "claude-stderr.txt").write_text(stderr, encoding="utf-8")
    result, init = parse_output(stdout)
    if state is None:
        state = "done" if code == 0 and isinstance(result, dict) and not result.get("is_error") else "failed"
    after = worktree_changes(manifest["tree"])
    headless.update({
        "state": state, "exit_code": code, "ended_at": prepare.now(),
        "seconds": round(time.monotonic() - started, 1),
        "result_subtype": (result or {}).get("subtype"), "is_error": (result or {}).get("is_error"),
        "num_turns": (result or {}).get("num_turns"), "reported_cost_usd": (result or {}).get("total_cost_usd"),
        "files_touched": sorted(set(after) - set(before)),
        # What the session actually loaded: the evidence that the arm's configuration held.
        "init": None if init is None else {
            "model": init.get("model"), "permission_mode": init.get("permissionMode"),
            "plugins": [p.get("source") or p.get("name") for p in init.get("plugins") or []],
            "skills": len(init.get("skills") or []),
            "exoma_commands": sorted(c for c in init.get("slash_commands") or [] if c.startswith(".")),
        },
    })
    manifest["headless"] = headless
    prepare.write_json(run_dir / "run.json", manifest)
    return state


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", nargs="+", default=None, help="run these run ids only")
    parser.add_argument("--limit", type=int, default=None, help="stop after this many runs")
    parser.add_argument("--exoma", default=None, help="local Exoma clone (default: EXOMA_REPO)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.only:
        order = args.only
        for run_id in order:
            prepare.parse_run_id(run_id)
    else:
        schedule = prepare.read_json(OUT / "schedule.json")
        if not schedule:
            raise SystemExit("no schedule: run `prepare.py schedule` first")
        order = schedule["order"]
    ran = 0
    for run_id in order:
        if args.limit is not None and ran >= args.limit:
            break
        print(f"[{prepare.now()}] {run_id} ...", flush=True)
        state = run_one(run_id, args.exoma, args.dry_run)
        print(f"[{prepare.now()}] {run_id}: {state}", flush=True)
        if state not in {"skipped", "dry-run"}:
            ran += 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
