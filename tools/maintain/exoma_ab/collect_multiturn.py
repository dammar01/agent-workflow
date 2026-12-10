"""EXP-036 collection: per-session and per-turn token load, acceptance, regression, summary.

    python tools/maintain/exoma_ab/collect_multiturn.py [--config FILE] [--force] [--regression]

Per run it reads every main session the driver named (by session id), their Task subagents,
the other transcripts whose cwd is the run tree (the Claude second agent's own sessions), and the
tree's .workflow/data/usage.jsonl. Per user turn it reports the Opus tokens processed in that turn
and the context shown at its end. --regression also runs the scenario's regression suites.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import collect  # noqa: E402
import prepare  # noqa: E402
import run_headless  # noqa: E402
import run_multiturn  # noqa: E402

OUT, MT = run_multiturn.OUT, run_multiturn.MT


def per_turn(path: Path) -> list[dict]:
    """Opus tokens processed in each user turn and the context at its end (main transcript only)."""
    turns: list[dict] = []
    seen: set[str] = set()
    for record in collect.records(path):
        if collect.user_text(record) is not None:
            turns.append({"processed": 0, "calls": 0, "displayed": 0})
            continue
        if record.get("type") != "assistant" or not turns:
            continue
        message = record.get("message") or {}
        usage, mid = message.get("usage"), message.get("id")
        if not usage or not mid:
            continue
        size = collect.ctx(usage)
        if mid in seen:
            continue
        seen.add(mid)
        turns[-1]["processed"] += size
        turns[-1]["calls"] += 1
        turns[-1]["displayed"] = size
    return turns


def session_metrics(path: Path, forbidden: list[str]) -> dict:
    main = collect.transcript_metrics(path, forbidden)
    subs = [collect.transcript_metrics(s, forbidden) for s in sorted((path.parent / path.stem / "subagents").glob("*.jsonl"))]
    return {
        "start": main["start"], "displayed": main["displayed"], "peak": main["peak"],
        "main_processed": main["processed"], "calls": main["calls"], "tool_calls": main["tool_calls"],
        "user_turns": main["user_turns"], "wall_minutes": main["wall_minutes"],
        "subagents": len(subs), "subagent_processed": sum(s["processed"] for s in subs),
        "opus_processed": main["processed"] + sum(s["processed"] for s in subs),
        "opus_cost_usd": round(main["cost_usd"] + sum(s["cost_usd"] for s in subs), 4),
        "unpriced_calls": main["unpriced_calls"] + sum(s["unpriced_calls"] for s in subs),
        "models": sorted(set(main["models"]) | {m for s in subs for m in s["models"]}),
        "contamination": main["contamination"] + [c for s in subs for c in s["contamination"]],
        "turns": per_turn(path),
    }


def regression(tree: str, suites: list[str]) -> dict | None:
    if not suites:
        return None
    command = [sys.executable, "tests/run.py", "--keep-going"] + [x for suite in suites for x in ("--only", suite)]
    try:
        done = subprocess.run(command, cwd=tree, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=3600, env=run_headless.child_env())
    except subprocess.TimeoutExpired:
        return {"ok": False, "tail": "timeout"}
    return {"ok": done.returncode == 0, "tail": ((done.stdout or "") + (done.stderr or ""))[-1500:]}


def collect_run(run_dir: Path, with_regression: bool) -> dict | None:
    manifest = prepare.read_json(run_dir / "run.json")
    if not manifest or manifest.get("state") not in {"done", "error"}:
        return None
    scenario = run_multiturn.scenario_by_id(manifest["scenario"])
    ids = [s["session_id"] for s in manifest["sessions"] if s]
    paths = collect.find_transcripts(manifest["tree"], Path(manifest["config_dir"]))
    forbidden = [manifest.get("exoma_repo") or "", manifest.get("agent_workflow") or ""]
    sessions = []
    for record in manifest["sessions"]:
        if not record:
            continue
        path = next((p for p in paths if p.stem == record["session_id"]), None)
        metrics = session_metrics(path, forbidden) if path else None
        sessions.append({"id": record["id"], "ended_by": record.get("ended_by"),
                         "replies": [t["kind"] for t in record["turns"]],
                         "step_acceptance": [{c["check"]: c["ok"] for c in t.get("acceptance") or []}
                                             for t in record["turns"]],
                         "acceptance": {c["check"]: c["ok"] for c in record.get("acceptance") or []},
                         "user_commit": record.get("user_commit"), "metrics": metrics})
    # A re-run reuses its run's tree path, so an earlier attempt's sessions share the cwd: only
    # transcripts that began after this run was prepared belong to it.
    prepared = collect.parse_ts(manifest.get("prepared_at"))
    others = [collect.transcript_metrics(p, []) for p in paths
              if p.stem not in ids and not started_before(p, prepared)]
    expected = scenario.get("expected_files") or []
    # Everything since the base commit: the user commits between sessions, the agent's own
    # commits, uncommitted edits (tracked files) and new files (untracked, from the driver).
    since_base = subprocess.run(["git", "-C", manifest["tree"], "diff", "--name-only", _root(manifest["tree"])],
                                capture_output=True, text=True).stdout.split()
    files = sorted(set(since_base) | set(manifest.get("files_changed_total") or []))
    files = [f for f in files if not f.startswith(run_headless.IGNORED_PATHS)]
    outside = [f for f in files if expected and not any(f == e or (e.endswith("/") and f.startswith(e)) for e in expected)]
    scope = scope_of(manifest, files)
    measured = [s["metrics"] for s in sessions if s["metrics"]]
    result = {
        "run_id": manifest["run_id"], "scenario": manifest["scenario"], "arm": manifest["arm"], "rep": manifest["rep"],
        "state": manifest["state"], "sessions": sessions,
        "opus_processed": sum(m["opus_processed"] for m in measured),
        "opus_cost_usd": round(sum(m["opus_cost_usd"] for m in measured), 4),
        "second_agent_cost_usd": round(sum(o["cost_usd"] for o in others), 4),
        "total_cost_usd": round(sum(m["opus_cost_usd"] for m in measured) + sum(o["cost_usd"] for o in others), 4),
        "unpriced_calls": sum(m["unpriced_calls"] for m in measured) + sum(o["unpriced_calls"] for o in others),
        "subagent_processed": sum(m["subagent_processed"] for m in measured),
        "user_turns": sum(m["user_turns"] for m in measured),
        "wall_minutes": round(sum(m["wall_minutes"] or 0 for m in measured), 1),
        "last_displayed": measured[-1]["displayed"] if measured else None,
        "main_models": sorted({x for m in measured for x in m["models"]}),
        "second_agent": collect.second_agent(Path(manifest["tree"])),
        "second_agent_transcripts": len(others),
        "second_agent_transcript_processed": sum(o["processed"] for o in others),
        "second_agent_models": sorted({x for o in others for x in o["models"]}),
        "acceptance_final": all(c["ok"] for c in manifest.get("acceptance") or []) if manifest.get("acceptance") else False,
        "acceptance_checks": {c["check"]: c["ok"] for c in manifest.get("acceptance") or []},
        "files_changed": files, "files_outside_expected": outside, **scope,
        "contamination": [c for m in measured for c in m["contamination"]],
        "deviations": manifest.get("deviations") or [],
    }
    if with_regression:
        result["regression"] = regression(manifest["tree"], scenario.get("regression_suites") or [])
    return result


def started_before(path: Path, moment) -> bool:
    """True when the transcript's first timestamped record is earlier than `moment`."""
    if moment is None:
        return False
    for record in collect.records(path):
        stamp = collect.parse_ts(record.get("timestamp")) if record.get("timestamp") else None
        if stamp is not None:
            return stamp < moment
    return False


def scope_of(manifest: dict, files: list[str]) -> dict:
    """Exploratory (EXP-039): how much the run changed, and the commits the agent made itself.

    Lines come from `git diff --numstat <base>` (committed and uncommitted tracked changes) plus the
    line count of new untracked files; .workflow/ and graphify-out/ are left out. Commits are those
    after the base that the driver did not make between sessions."""
    tree = manifest["tree"]
    numstat = subprocess.run(["git", "-C", tree, "diff", "--numstat", _root(tree)],
                             capture_output=True, text=True).stdout.splitlines()
    added = removed = 0
    tracked = set()
    for line in numstat:
        parts = line.split("\t", 2)
        if len(parts) == 3 and not parts[2].startswith(run_headless.IGNORED_PATHS):
            tracked.add(parts[2])
            added += int(parts[0]) if parts[0].isdigit() else 0
            removed += int(parts[1]) if parts[1].isdigit() else 0
    for name in files:
        if name not in tracked:
            try:
                added += sum(1 for _ in open(Path(tree, name), encoding="utf-8", errors="replace"))
            except OSError:
                pass
    commits = int(subprocess.run(["git", "-C", tree, "rev-list", "--count", "HEAD"],
                                 capture_output=True, text=True).stdout.strip() or 1) - 1
    user_commits = sum(1 for s in manifest.get("sessions") or [] if s and s.get("user_commit"))
    return {"lines_added": added, "lines_removed": removed, "agent_commits": max(commits - user_commits, 0)}


def _root(tree: str) -> str:
    """The base commit of the run tree (its first commit)."""
    return subprocess.run(["git", "-C", tree, "rev-list", "--max-parents=0", "HEAD"],
                          capture_output=True, text=True).stdout.split()[0]


def summarize(results: list[dict]) -> dict:
    summary = {}
    for scenario in MT["scenarios"]:
        per_arm = {}
        for arm in MT["arms"]:
            runs = [r for r in results if r["scenario"] == scenario["id"] and r["arm"] == arm]
            if not runs:
                continue
            cell = {"n": len(runs)}
            for metric in ("opus_processed", "second_agent_transcript_processed", "wall_minutes", "user_turns",
                           "last_displayed", "opus_cost_usd", "second_agent_cost_usd", "total_cost_usd",
                           "lines_added", "lines_removed", "agent_commits"):
                values = [r[metric] for r in runs if isinstance(r.get(metric), (int, float))]
                if values:
                    cell[metric] = {"median": statistics.median(values), "min": min(values), "max": max(values)}
            for index, session in enumerate(scenario["sessions"]):
                values = [r["sessions"][index]["metrics"]["opus_processed"] for r in runs
                          if len(r["sessions"]) > index and r["sessions"][index]["metrics"]]
                if values:
                    cell[f"{session['id']}_opus"] = {"median": statistics.median(values), "min": min(values), "max": max(values)}
                    cell[f"{session['id']}_acceptance"] = sum(
                        1 for r in runs if len(r["sessions"]) > index and r["sessions"][index]["acceptance"]
                        and all(r["sessions"][index]["acceptance"].values()))
            cell["acceptance_final"] = sum(1 for r in runs if r["acceptance_final"])
            if any("regression" in r for r in runs):
                cell["regression_passed"] = sum(1 for r in runs if (r.get("regression") or {}).get("ok"))
            cell["runs_not_done"] = sum(1 for r in runs if r["state"] != "done")
            cell["contaminated_runs"] = sum(1 for r in runs if r["contamination"])
            per_arm[arm] = cell
        native = per_arm.get("native", {})
        for arm, cell in per_arm.items():
            if arm == "native":
                continue
            for metric in ("opus_processed", "opus_cost_usd", "total_cost_usd"):
                a, b = (cell.get(metric) or {}).get("median"), (native.get(metric) or {}).get("median")
                if a is not None and b:
                    cell[f"{metric}_ratio_vs_native"] = round(a / b, 3)
        summary[scenario["id"]] = per_arm
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="tasks_multiturn.json")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--regression", action="store_true")
    args = parser.parse_args()
    global OUT, MT
    run_multiturn.load_config(args.config)
    OUT, MT = run_multiturn.OUT, run_multiturn.MT
    results = []
    for run_dir in sorted((OUT / "runs").glob("*")):
        cached = run_dir / "collected.json"
        if cached.exists() and not args.force:
            results.append(prepare.read_json(cached))
            continue
        result = collect_run(run_dir, args.regression)
        previous = prepare.read_json(cached) if cached.exists() else None
        if result and not args.regression and previous and "regression" in previous:
            result["regression"] = previous["regression"]  # a recount keeps the suites it did not re-run
        if result:
            print(f"collected {run_dir.name}")
            prepare.write_json(cached, result)
            results.append(result)
    results = [r for r in results if r]
    with open(OUT / "results.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["run_id", "scenario", "arm", "rep", "state", "opus_processed", "per_session_opus",
                         "turn_kinds", "per_turn_opus", "per_turn_displayed", "last_displayed", "user_turns", "wall_minutes",
                         "second_agent_transcript_processed", "second_agent_usage_total",
                         "opus_cost_usd", "second_agent_cost_usd", "total_cost_usd", "acceptance_final",
                         "per_session_acceptance", "regression", "files_changed", "files_outside_expected",
                         "lines_added", "lines_removed", "agent_commits", "contaminated"])
        for r in sorted(results, key=lambda x: x["run_id"]):
            metrics = [s["metrics"] for s in r["sessions"]]
            writer.writerow([
                r["run_id"], r["scenario"], r["arm"], r["rep"], r["state"], r["opus_processed"],
                " ".join(str(m["opus_processed"]) if m else "-" for m in metrics),
                " | ".join(" ".join(s["replies"]) for s in r["sessions"]),
                " | ".join(" ".join(str(t["processed"]) for t in m["turns"]) if m else "-" for m in metrics),
                " | ".join(" ".join(str(t["displayed"]) for t in m["turns"]) if m else "-" for m in metrics),
                r["last_displayed"], r["user_turns"], r["wall_minutes"], r["second_agent_transcript_processed"],
                r["second_agent"]["total"], r.get("opus_cost_usd"), r.get("second_agent_cost_usd"),
                r.get("total_cost_usd"), r["acceptance_final"],
                " ".join("+".join("1" if ok else "0" for ok in s["acceptance"].values()) or "-" for s in r["sessions"]),
                (r.get("regression") or {}).get("ok"), len(r["files_changed"]), len(r["files_outside_expected"]),
                r.get("lines_added"), r.get("lines_removed"), r.get("agent_commits"), bool(r["contamination"])])
    summary = summarize(results)
    prepare.write_json(OUT / "summary.json", summary)
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
