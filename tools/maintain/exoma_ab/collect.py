"""EXP-035 collection: token metrics, blinded answers, summary.

    python tools/maintain/exoma_ab/collect.py [--force] [--skip-regression]

Per run it reads the main Claude Code transcript (the session id run_headless.py set) and its
Task subagents, the tree's own .workflow/data/usage.jsonl (Exoma's second agent), and the other
transcripts whose cwd is the run tree: those are the Claude second agent's own `claude -p`
sessions, counted apart from the main model. Code tasks (none in schema 2) would also run the
hidden acceptance check and the regression suite.

"displayed" = what Claude Code shows: input + cache write + cache read + output of the last call.
"opus_processed" = that sum over every call (main + subagents): what the premium model read.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import statistics
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
AW_ROOT = HERE.parents[2]
OUT = Path(os.environ.get("EXOMA_AB_OUT") or Path.home() / "exoma-ab")
TASKS = json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
CONTAMINATION = ("exoma_ab", "t3_accept", "t4_accept", "t3_seed", "exoma-ab-key",
                 "s1a_accept", "s1b_accept", "s2_accept", "exp036-design")


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# API list prices per million tokens (claude-api skill table, cached 2026-11-03): input, output,
# cache read. Cache writes bill at 1.25x input (5-minute TTL) or 2x input (1-hour TTL); the 1-hour
# multiplier is Anthropic's standard rate, not stated in that table.
PRICES = {"claude-opus-5-5": (4.00, 20.00, 0.20), "claude-sonnet-5-5": (2.00, 10.00, 0.10)}


def cost_usd(usage: dict, model: str | None) -> float | None:
    """API-equivalent cost of one call, or None for a model without a price here."""
    price = next((p for name, p in PRICES.items() if model and model.startswith(name)), None)
    if price is None:
        return None
    p_in, p_out, p_read = price
    split = usage.get("cache_creation") or {}
    write_1h = int(split.get("ephemeral_1h_input_tokens") or 0)
    write_total = int(usage.get("cache_creation_input_tokens") or 0)
    write_5m = int(split.get("ephemeral_5m_input_tokens") or max(write_total - write_1h, 0))
    return (int(usage.get("input_tokens") or 0) * p_in + write_5m * 1.25 * p_in + write_1h * 2.0 * p_in
            + int(usage.get("cache_read_input_tokens") or 0) * p_read
            + int(usage.get("output_tokens") or 0) * p_out) / 1_000_000


def ctx(usage: dict) -> int:
    return sum(int(usage.get(k) or 0) for k in
               ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"))


def norm_path(value: str) -> str:
    return os.path.normcase(os.path.normpath(value)).rstrip("\\/")


def records(path: Path):
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def user_text(record: dict) -> str | None:
    if record.get("type") != "user" or record.get("isMeta"):
        return None
    content = (record.get("message") or {}).get("content")
    if isinstance(content, list):
        content = " ".join(part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text")
    if not isinstance(content, str):
        return None
    text = REMINDER.sub("", content).strip()
    # A slash command the user typed (`/.execute -y`, `/.verify`) is stored as tags; it is a user
    # turn. Other tagged records (task notifications, hook output) are not.
    if text.startswith(("<command-message>", "<command-name>")):
        return text
    return text if text and not text.startswith("<") else None


def parse_ts(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def transcript_metrics(path: Path, forbidden_roots: list[str]) -> dict:
    calls: dict[str, dict] = {}
    order: list[str] = []
    turns: list[dict] = []
    tools = 0
    contaminated: list[str] = []
    models: set[str] = set()
    call_models: dict[str, str | None] = {}
    first_ts = last_ts = None
    for record in records(path):
        text = user_text(record)
        if text is not None:
            turns.append({"prompt": text, "answer": []})
            first_ts = first_ts or parse_ts(record.get("timestamp"))
        if record.get("type") != "assistant":
            continue
        message = record.get("message") or {}
        usage, mid = message.get("usage"), message.get("id")
        if message.get("model") and message["model"] != "<synthetic>":
            models.add(message["model"])
        if usage and mid:
            if mid not in calls:
                order.append(mid)
            calls[mid] = usage
            call_models[mid] = message.get("model")
            last_ts = parse_ts(record.get("timestamp")) or last_ts
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and turns:
                turns[-1]["answer"].append(block.get("text", ""))
            if block.get("type") == "tool_use":
                tools += 1
                blob = json.dumps(block.get("input") or {})
                lowered = blob.lower().replace("\\\\", "\\")
                folded = os.path.normcase(lowered)
                if any(mark.lower() in lowered for mark in CONTAMINATION) or any(
                        norm_path(root) in folded for root in forbidden_roots if root):
                    contaminated.append(blob[:200])
    usages = [calls[m] for m in order]
    contexts = [ctx(u) for u in usages]
    costs = [cost_usd(calls[m], call_models.get(m)) for m in order]
    return {
        "cost_usd": round(sum(c for c in costs if c is not None), 6),
        "unpriced_calls": sum(1 for c in costs if c is None),
        "cache_read": sum(int(u.get("cache_read_input_tokens") or 0) for u in usages),
        "calls": len(usages),
        "start": contexts[0] if contexts else 0,
        "displayed": contexts[-1] if contexts else 0,
        "peak": max(contexts, default=0),
        "processed": sum(contexts),
        "fresh": sum(int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
                     + int(u.get("output_tokens") or 0) for u in usages),
        "output": sum(int(u.get("output_tokens") or 0) for u in usages),
        "tool_calls": tools,
        "user_turns": len(turns),
        "wall_minutes": round((last_ts - first_ts).total_seconds() / 60, 1) if first_ts and last_ts else None,
        "final_answer": "\n\n".join(turns[-1]["answer"]).strip() if turns else "",
        "contamination": contaminated,
        "models": sorted(models),
    }


def split_transcripts(paths: list[Path], session_id: str | None) -> tuple[list[Path], list[Path]]:
    """(main, others): the main session is the one the driver named; without a name, all are main."""
    if not session_id:
        return paths, []
    return [p for p in paths if p.stem == session_id], [p for p in paths if p.stem != session_id]


def find_transcripts(tree: str, config_dir: Path) -> list[Path]:
    projects = config_dir / "projects"
    if not projects.is_dir():
        return []
    want = norm_path(tree)
    slug = re.sub(r"[^A-Za-z0-9]", "-", tree)
    candidates = list((projects / slug).glob("*.jsonl")) if (projects / slug).is_dir() else []
    if not candidates:
        candidates = list(projects.glob("*/*.jsonl"))
    found = []
    for path in candidates:
        for index, record in enumerate(records(path)):
            if record.get("cwd"):
                if norm_path(record["cwd"]) == want:
                    found.append(path)
                break
            if index > 50:
                break
    return sorted(found, key=lambda p: p.stat().st_mtime)


def second_agent(tree: Path) -> dict:
    rows = []
    path = tree / ".workflow" / "data" / "usage.jsonl"
    if path.is_file():
        rows = [r for r in records(path) if isinstance(r, dict)]
    total_in = total_out = 0
    lower_bound = False
    for row in rows:
        inp = int(row.get("actual_input_tokens") or 0)
        cached = int(row.get("actual_cached_input_tokens") or 0)
        if row.get("provider") == "claude":
            # Exoma 1.4.0 records Claude's non-cached input only and drops cache creation: a lower bound.
            inp += cached
            lower_bound = True
        total_in += inp
        total_out += int(row.get("actual_output_tokens") or 0) + int(row.get("actual_reasoning_tokens") or 0)
    return {
        "calls": len(rows),
        "providers": sorted({f"{r.get('provider')}/{r.get('model')}" for r in rows}),
        "commands": sorted({str(r.get("command")) for r in rows}),
        "input": total_in, "output": total_out, "total": total_in + total_out,
        "total_is_lower_bound": lower_bound,
        "premium_context_avoided": sum(int(r.get("premium_context_avoided_tokens") or 0) for r in rows),
    }


def run_quiet(cmd: list[str], cwd: Path, timeout: int) -> dict:
    try:
        done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, "PYTHONUTF8": "1"})
    except subprocess.TimeoutExpired:
        return {"ok": False, "tail": f"timeout after {timeout}s"}
    return {"ok": done.returncode == 0, "tail": ((done.stdout or "") + (done.stderr or ""))[-1500:]}


def code_outcome(tree: Path, task: dict, skip_regression: bool) -> dict:
    acceptance = run_quiet([sys.executable, "-I", str(HERE / task["acceptance"]), str(tree)], tree, 600)
    regression = None if skip_regression else run_quiet(task["regression"], tree, 3600)
    numstat = subprocess.run(["git", "-C", str(tree), "diff", "--numstat", "HEAD"], capture_output=True, text=True).stdout
    untracked = subprocess.run(["git", "-C", str(tree), "ls-files", "--others", "--exclude-standard"],
                               capture_output=True, text=True).stdout.split()
    files, added, removed = [], 0, 0
    for line in numstat.splitlines():
        a, r, name = line.split("\t", 2)
        files.append(name)
        added += int(a) if a.isdigit() else 0
        removed += int(r) if r.isdigit() else 0
    files += untracked
    expected = task.get("expected_files") or []
    outside = [f for f in files if not any(f == e or (e.endswith("/") and f.startswith(e)) for e in expected)]
    commits = int(subprocess.run(["git", "-C", str(tree), "rev-list", "--count", "HEAD"],
                                 capture_output=True, text=True).stdout.strip() or 0) - 1
    return {"acceptance": acceptance["ok"], "acceptance_tail": acceptance["tail"],
            "regression": None if regression is None else regression["ok"],
            "regression_tail": None if regression is None else regression["tail"],
            "files_changed": len(files), "lines_added": added, "lines_removed": removed,
            "files_outside_expected": outside, "commits_made": commits}


def collect_run(run_dir: Path, skip_regression: bool) -> dict | None:
    manifest = read_json(run_dir / "run.json")
    if not manifest:
        return None
    task = next(t for t in TASKS["tasks"] if t["id"] == manifest["task"])
    tree = Path(manifest["tree"])
    headless = manifest.get("headless") or {}
    if headless and headless.get("state") == "running":
        print(f"  {manifest['run_id']}: still running, skipped")
        return None
    paths, others = split_transcripts(find_transcripts(manifest["tree"], Path(manifest["config_dir"])),
                                      headless.get("session_id"))
    if not paths:
        print(f"  {manifest['run_id']}: no transcript yet, skipped")
        return None
    # The run tree may not reach either repository: the hidden checks live in one, future commits in the other.
    forbidden = [manifest.get("exoma_repo") or "", manifest.get("agent_workflow") or str(AW_ROOT)]
    mains = [transcript_metrics(p, forbidden) for p in paths]
    second = [transcript_metrics(p, []) for p in others]
    subs = []
    for path in paths:
        for sub in sorted((path.parent / path.stem / "subagents").glob("*.jsonl")):
            subs.append(transcript_metrics(sub, forbidden))
    main = mains[-1]
    result = {
        "run_id": manifest["run_id"], "task": manifest["task"], "arm": manifest["arm"], "family": manifest["family"],
        "rep": manifest["rep"], "transcripts": [str(p) for p in paths],
        "main_start": mains[0]["start"], "main_displayed": main["displayed"], "main_peak": max(m["peak"] for m in mains),
        "main_work": main["displayed"] - mains[0]["start"],
        "main_processed": sum(m["processed"] for m in mains), "main_fresh": sum(m["fresh"] for m in mains),
        "main_calls": sum(m["calls"] for m in mains), "tool_calls": sum(m["tool_calls"] for m in mains),
        "user_turns": sum(m["user_turns"] for m in mains),
        "wall_minutes": sum(m["wall_minutes"] or 0 for m in mains),
        "subagents": len(subs), "subagent_displayed": sum(s["displayed"] for s in subs),
        "subagent_processed": sum(s["processed"] for s in subs),
        "opus_processed": sum(m["processed"] for m in mains) + sum(s["processed"] for s in subs),
        "main_models": sorted({x for m in mains + subs for x in m["models"]}),
        "opus_cost_usd": round(sum(m["cost_usd"] for m in mains + subs), 4),
        "second_agent_cost_usd": round(sum(s["cost_usd"] for s in second), 4),
        "total_cost_usd": round(sum(m["cost_usd"] for m in mains + subs + second), 4),
        "unpriced_calls": sum(m["unpriced_calls"] for m in mains + subs + second),
        "second_agent": second_agent(tree),
        # The Claude second agent's own sessions: the full count, cache creation included.
        "second_agent_transcripts": len(second),
        "second_agent_transcript_processed": sum(s["processed"] for s in second),
        "second_agent_models": sorted({x for s in second for x in s["models"]}),
        "contamination": [c for m in mains + subs for c in m["contamination"]],
        "deviations": manifest.get("deviations") or [],
        "turn_limit_exceeded": main["user_turns"] > TASKS["max_user_turns"],
        "headless_state": headless.get("state"),
        "files_touched": headless.get("files_touched") or [],
        "final_answer": main["final_answer"],
    }
    if task["kind"] == "code":
        result["code"] = code_outcome(tree, task, skip_regression)
    return result


def blind(results: list[dict]) -> None:
    folder = OUT / "blind"
    folder.mkdir(parents=True, exist_ok=True)
    key_path = folder / "exoma-ab-key.json"
    key = read_json(key_path, {}) or {}
    taken = set(key)
    rng = random.SystemRandom()
    for result in results:
        if result["task"] not in {t["id"] for t in TASKS["tasks"] if t["kind"] in ("analysis", "plan")}:
            continue
        code = next((c for c, rid in key.items() if rid == result["run_id"]), None)
        if code is None:
            code = f"R{rng.randrange(100, 1000)}"
            while code in taken:
                code = f"R{rng.randrange(100, 1000)}"
            taken.add(code)
            key[code] = result["run_id"]
            (folder / f"{code}-{result['task']}.md").write_text(result["final_answer"] + "\n", encoding="utf-8")
    key_path.write_text(json.dumps(key, indent=2) + "\n", encoding="utf-8")
    scores = folder / "scores.csv"
    rows = {}
    if scores.exists():
        with open(scores, encoding="utf-8", newline="") as handle:
            rows = {r["code"]: r for r in csv.DictReader(handle)}
    width = max(len(t.get("checklist") or []) for t in TASKS["tasks"])
    fields = ["code", "task", *[f"item_{i}" for i in range(1, width + 1)], "false_claims", "notes"]
    for code, run_id in sorted(key.items()):
        rows.setdefault(code, {"code": code, "task": run_id.split("-")[0]})
    with open(scores, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for code in sorted(rows):
            writer.writerow(rows[code])


def quality(results: list[dict]) -> None:
    key = read_json(OUT / "blind" / "exoma-ab-key.json", {}) or {}
    scores = OUT / "blind" / "scores.csv"
    if not scores.exists():
        return
    by_run = {}
    with open(scores, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            items = [v for k, v in row.items() if k.startswith("item_") and v not in (None, "")]
            if not items:
                continue
            by_run[key.get(row["code"])] = {
                "checklist_score": sum(int(v) for v in items),
                "false_claims": int(row.get("false_claims") or 0),
            }
    for result in results:
        if result["run_id"] in by_run:
            result.update(by_run[result["run_id"]])
            result["quality"] = result["checklist_score"] - result["false_claims"]


def med(values):
    values = [v for v in values if isinstance(v, (int, float))]
    return statistics.median(values) if values else None


def summarize(results: list[dict]) -> dict:
    metrics = ("main_displayed", "main_start", "main_work", "opus_processed", "subagent_displayed",
               "second_agent_total", "second_agent_transcript_processed", "wall_minutes", "quality",
               "opus_cost_usd", "second_agent_cost_usd", "total_cost_usd")
    summary = {}
    for task in TASKS["tasks"]:
        per_arm = {}
        for arm in TASKS["arms"]:
            runs = [r for r in results if r["task"] == task["id"] and r["arm"] == arm]
            if not runs:
                continue
            cell = {"n": len(runs)}
            for metric in metrics:
                values = [r["second_agent"]["total"] if metric == "second_agent_total" else r.get(metric) for r in runs]
                values = [v for v in values if isinstance(v, (int, float))]
                if values:
                    cell[metric] = {"median": med(values), "min": min(values), "max": max(values)}
            if task["kind"] == "code":
                cell["acceptance_passed"] = sum(1 for r in runs if r["code"]["acceptance"])
                cell["regression_passed"] = sum(1 for r in runs if r["code"]["regression"])
            cell["contaminated_runs"] = sum(1 for r in runs if r["contamination"])
            cell["runs_with_deviations"] = sum(1 for r in runs if r["deviations"] or r["turn_limit_exceeded"])
            cell["runs_not_done"] = sum(1 for r in runs if r.get("headless_state") not in (None, "done"))
            cell["runs_touching_files"] = sum(1 for r in runs if r.get("files_touched"))
            per_arm[arm] = cell
        native = per_arm.get("native", {})
        for arm, cell in per_arm.items():
            if arm == "native":
                continue
            for metric in ("main_displayed", "opus_processed", "opus_cost_usd", "total_cost_usd"):
                a, b = (cell.get(metric) or {}).get("median"), (native.get(metric) or {}).get("median")
                if a is not None and b:
                    cell[f"{metric}_ratio_vs_native"] = round(a / b, 3)
                worst, best_native = (cell.get(metric) or {}).get("max"), (native.get(metric) or {}).get("min")
                if worst is not None and best_native is not None:
                    cell[f"{metric}_all_below_native"] = worst < best_native
        summary[task["id"]] = per_arm
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--force", action="store_true", help="recompute runs already collected")
    parser.add_argument("--skip-regression", action="store_true", help="skip the full test suite for code tasks")
    args = parser.parse_args()
    results = []
    for run_dir in sorted((OUT / "runs").glob("*")):
        cached = run_dir / "collected.json"
        if cached.exists() and not args.force:
            results.append(read_json(cached))
            continue
        print(f"collecting {run_dir.name} ...")
        result = collect_run(run_dir, args.skip_regression)
        if result:
            cached.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            results.append(result)
    results = [r for r in results if r]
    blind(results)
    quality(results)
    flat = ["run_id", "task", "arm", "rep", "main_start", "main_displayed", "main_work", "main_peak", "main_processed",
            "main_fresh", "main_calls", "subagents", "subagent_displayed", "subagent_processed", "opus_processed",
            "tool_calls", "user_turns", "wall_minutes", "checklist_score", "false_claims", "quality",
            "opus_cost_usd", "second_agent_cost_usd", "total_cost_usd", "unpriced_calls"]
    with open(OUT / "results.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([*flat, "second_agent_calls", "second_agent_total", "second_agent_lower_bound",
                         "second_agent_transcript_processed", "main_models", "headless_state", "files_touched",
                         "acceptance", "regression", "files_outside_expected", "contaminated", "deviations"])
        for r in sorted(results, key=lambda x: x["run_id"]):
            code = r.get("code") or {}
            writer.writerow([*(r.get(k) for k in flat), r["second_agent"]["calls"], r["second_agent"]["total"],
                             r["second_agent"]["total_is_lower_bound"], r.get("second_agent_transcript_processed"),
                             " ".join(r.get("main_models") or []), r.get("headless_state"),
                             len(r.get("files_touched") or []), code.get("acceptance"), code.get("regression"),
                             len(code.get("files_outside_expected") or []), bool(r["contamination"]),
                             len(r["deviations"]) + int(r["turn_limit_exceeded"])])
    summary = summarize(results)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"\n{len(results)} run(s) -> {OUT / 'results.csv'}, {OUT / 'summary.json'}")
    for task_id, arms in summary.items():
        for arm, cell in arms.items():
            shown = lambda m: "-" if m not in cell else f"{cell[m]['median']:,.0f} [{cell[m]['min']:,.0f}-{cell[m]['max']:,.0f}]"
            print(f"{task_id} {arm:<13} n={cell['n']}  displayed {shown('main_displayed')}  opus {shown('opus_processed')}"
                  f"  second {shown('second_agent_total')}  quality {shown('quality')}"
                  + (f"  accept {cell['acceptance_passed']}/{cell['n']}" if "acceptance_passed" in cell else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
