"""Strict, post-hoc audit of sidecar reads in a paired real-mode comparison (EXP-040 sensitivity).

`run_knowledge_exp.codex_sidecar_read` decides `read` by content: text from every non-empty
sidecar seen in any tool output. That is lenient (EXP-040 threats_to_validity): sidecar text
that reached an output another way counts too. This audit re-reads codex's own rollout logs
and asks, per call, whether a tool call that names a sidecar file actually returned it.

Inputs: the two builds' real-mode reports (per-task rows), each build's checkpoint (one JSON
row per call, warmups and retries included) and `$CODEX_HOME/sessions`. A checkpoint call that
ran a codex session is matched to its rollout by exact token totals (input and cached input)
among rollouts whose `cwd` names the call's arm; the output-token total is checked as well.

Per call:
  available         the runtime's content check found a non-empty sidecar (`read`/`unread`)
  attempted         some tool call names `runtime/{leads,facts,knowledge}.json`
  read              one such call ran (no sandbox launch failure), returned JSON-looking output,
                    and no error names that sidecar file as missing
  first_try_failed  the first sidecar call failed (sandbox launch, missing relative path, ...)
  recovered         first_try_failed, then a later sidecar call read the file

The paired table is recomputed with one extra exclusion for memory/knowledge arms,
`sidecar_not_strictly_read`, when either side's task call ran a codex session without a strict
read. The criterion was defined after EXP-040's results were known: the output is a
sensitivity analysis reported next to the original table, never a replacement for it.

Not assessed: `served` beyond the tool output reaching the session, and `applied` /
`misapplied`, which need a semantic judgement of the answer against the sidecar content; the
experiment workspaces (and so the sidecar files) no longer exist, and no such rule was declared
before the results were seen.

    uv run python tools/maintain/audit_sidecar_reads.py \
        --report-a results-1.3.3.json --checkpoint-a final-133.ckpt \
        --report-b results-1.4.0.json --checkpoint-b final-140.ckpt \
        --output-json sidecar-audit.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.maintain.run_knowledge_exp import (  # noqa: E402
    KNOWLEDGE_ARMS,
    _codex_events,
    _pair_exclusion,
    _summarize_pairs,
    _TOOL_CALL_TYPES,
    _TOOL_OUTPUT_TYPES,
)

SIDECAR_FILE = re.compile(r"runtime[\\/]+(?:leads|facts|knowledge)\.json", re.I)
SIDECAR_NAME = re.compile(r"runtime(?:\\\\|\\|/)+(leads|facts|knowledge)\.json", re.I)
# A sidecar is missing only when the error names that file: a word-level sign such as
# "does not exist" also occurs inside sidecar text that was read (knowledge prose quoting code).
MISSING_FILE = re.compile(
    r"(?:cannot find path|could not find (?:a part of )?(?:the )?(?:path|file)|no such file or directory)"
    r"[^\n]{0,400}?runtime(?:\\\\|\\|/)+(leads|facts|knowledge)\.json",
    re.I,
)
# The command never ran: codex's sandboxed launch failed before any output.
LAUNCH_FAILED = ("script failed", "exec_command failed", "createprocesswithlogonw failed", "createprocessasuserw")
ABSOLUTE_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\)")
ARMS = ("baseline", "memory", "full-knowledge")
STRICT_STATES = ("read", "attempted_not_read", "not_attempted", "no_session", "unmatched")


def _codex_home(value: str | None) -> Path:
    return Path(value or os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def _arm_from_cwd(cwd: str) -> str | None:
    """`.../<project>/<arm>` or `.../<project>/baseline_<n>` -> the arm name."""
    leaf = re.split(r"[\\/]+", cwd.rstrip("\\/"))[-1]
    leaf = re.sub(r"_\d+$", "", leaf)
    return leaf if leaf in ARMS else None


def _run_time(run_id: str) -> datetime:
    return datetime.strptime(run_id, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)


def _parse_time(text: str) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def scan_rollout(lines: list[str]) -> dict:
    """Sidecar attempts, strict reads and final token totals of one codex rollout."""
    calls: dict[str, dict] = {}
    order: list[str] = []
    totals: dict = {}
    for item in _codex_events(lines):
        kind = item.get("type")
        if kind in _TOOL_CALL_TYPES:
            spec = item.get("input") or item.get("arguments") or item.get("action") or ""
            text = spec if isinstance(spec, str) else json.dumps(spec, ensure_ascii=False)
            if SIDECAR_FILE.search(text):
                cid = str(item.get("call_id") or len(order))
                named = {m.lower() for m in SIDECAR_NAME.findall(text)}
                calls[cid] = {"absolute": bool(ABSOLUTE_PATH.search(text)), "named": named, "read": False, "files": set()}
                order.append(cid)
        elif kind in _TOOL_OUTPUT_TYPES:
            cid = str(item.get("call_id") or "")
            if cid in calls:
                out = json.dumps(item.get("output"), ensure_ascii=False)
                low = out.lower()
                if any(sign in low for sign in LAUNCH_FAILED) or "{" not in out:
                    continue
                missing = {m.lower() for m in MISSING_FILE.findall(out)}
                files = calls[cid]["named"] - missing
                calls[cid]["files"] = files
                calls[cid]["read"] = bool(files)
        elif kind == "token_count":
            usage = (item.get("info") or {}).get("total_token_usage") or {}
            if usage:
                totals = usage
    attempts = [calls[cid] for cid in order]
    first_failed = bool(attempts) and not attempts[0]["read"]
    read = any(a["read"] for a in attempts)
    return {
        "attempted": bool(attempts),
        "attempts": len(attempts),
        "read": read,
        "first_try_failed": first_failed,
        "recovered": first_failed and read,
        "recovered_by_absolute_path": first_failed and any(a["read"] and a["absolute"] for a in attempts[1:]),
        "files_read": sorted(set().union(*(a["files"] for a in attempts))) if attempts else [],
        "input_tokens": int(totals.get("input_tokens") or 0),
        "cached_input_tokens": int(totals.get("cached_input_tokens") or 0),
        "output_tokens": int(totals.get("output_tokens") or 0),
    }


def load_rollouts(codex_home: Path, marker: str, since: datetime, until: datetime) -> list[dict]:
    """Rollouts whose cwd contains `marker` and whose arm is known, started in [since, until]."""
    sessions = codex_home / "sessions"
    found: list[dict] = []
    # Codex names its date folders in local time; one day either side covers any offset.
    day = since.date() - timedelta(days=1)
    while day <= until.date() + timedelta(days=1):
        folder = sessions / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
        for path in sorted(folder.glob("*.jsonl")) if folder.is_dir() else []:
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                head = json.loads(lines[0]) if lines else {}
            except (OSError, ValueError):
                continue
            payload = head.get("payload") or {}
            cwd = str(payload.get("cwd") or "")
            started = _parse_time(head.get("timestamp") or payload.get("timestamp") or "")
            arm = _arm_from_cwd(cwd)
            if marker not in cwd or arm is None or started is None or not (since <= started <= until):
                continue
            found.append({"arm": arm, "started": started.isoformat(), **scan_rollout(lines)})
        day += timedelta(days=1)
    return found


def _arm_of_session(session_id: str) -> str | None:
    for arm in sorted(ARMS, key=len, reverse=True):
        if f"_{arm}_" in f"{session_id}_":
            return arm
    return None


def audit_checkpoint(rows: list[dict], rollouts: list[dict]) -> list[dict]:
    """One audit record per checkpoint call, matched to at most one rollout each."""
    index: dict[tuple, list[dict]] = {}
    for item in rollouts:
        index.setdefault((item["arm"], item["input_tokens"], item["cached_input_tokens"]), []).append(item)
    audited: list[dict] = []
    for row in rows:
        arm = _arm_of_session(str(row.get("session_id") or ""))
        record = {
            "run_id": row.get("run_id"),
            "seq": row.get("seq"),
            "arm": arm,
            "role": "warmup" if str(row.get("session_id") or "").endswith("_warm") else "task",
            "attempt": row.get("attempt"),
            "ok": bool(row.get("ok")),
            "reuse_outcome": row.get("reuse_outcome"),
            "sandbox_signal": row.get("sandbox_signal"),
            "lenient": row.get("sidecar_read"),
            "available": row.get("sidecar_read") in ("read", "unread"),
            "input_tokens": int(row.get("input_tokens") or 0),
            "cached_input_tokens": int(row.get("cached_input_tokens") or 0),
            "output_tokens": int(row.get("output_tokens") or 0),
        }
        if row.get("sandbox_signal") is None or not record["input_tokens"]:
            record.update(strict="no_session", attempted=False, read=False)
            audited.append(record)
            continue
        candidates = index.get((arm, record["input_tokens"], record["cached_input_tokens"])) or []
        if not candidates:
            record.update(strict="unmatched", attempted=False, read=False)
            audited.append(record)
            continue
        match = candidates.pop(0)
        record.update(
            attempted=match["attempted"],
            read=match["read"],
            sidecar_attempts=match["attempts"],
            first_try_failed=match["first_try_failed"],
            recovered=match["recovered"],
            recovered_by_absolute_path=match["recovered_by_absolute_path"],
            files_read=match["files_read"],
            output_tokens_match=match["output_tokens"] == record["output_tokens"],
            strict="read" if match["read"] else ("attempted_not_read" if match["attempted"] else "not_attempted"),
        )
        audited.append(record)
    return audited


def _call_table(audited: list[dict]) -> dict:
    knowledge = [r for r in audited if r["arm"] in KNOWLEDGE_ARMS]
    return {
        "calls": len(audited),
        "retries": sum(1 for r in audited if (r.get("attempt") or 0) > 0),
        "sandbox_signal": dict(sorted(Counter(str(r["sandbox_signal"]) for r in audited).items())),
        "lenient": dict(sorted(Counter(str(r["lenient"]) for r in audited).items())),
        "knowledge_arm_calls": len(knowledge),
        "knowledge_strict": dict(sorted(Counter(r["strict"] for r in knowledge).items())),
        "knowledge_first_try_failed": sum(1 for r in knowledge if r.get("first_try_failed")),
        "knowledge_recovered": sum(1 for r in knowledge if r.get("recovered")),
        "knowledge_recovered_by_absolute_path": sum(1 for r in knowledge if r.get("recovered_by_absolute_path")),
        "lenient_read_but_not_strict": sum(1 for r in knowledge if r["lenient"] == "read" and r["strict"] != "read"),
        "output_tokens_mismatch": sum(1 for r in audited if r.get("output_tokens_match") is False),
        "unmatched": sum(1 for r in audited if r["strict"] == "unmatched"),
    }


# A report row whose call never reached a provider (a reuse hit: zero tokens) has no session
# to audit. It matches no checkpoint call by tokens, and must not borrow another run's
# zero-token row either: that row's run_id would point at another project's warmup.
NO_SESSION = {"strict": "no_session", "run_id": None}


def _task_record(row: dict, audited: list[dict], arm: str) -> dict | None:
    """The one audited task call behind a report row (same arm and token totals).

    `NO_SESSION` for a zero-token row; None when no call, or more than one, matches.
    """
    tokens = (int(row.get("input_tokens") or 0), int(row.get("cached_input_tokens") or 0), int(row.get("output_tokens") or 0))
    if not tokens[0]:
        return NO_SESSION
    matches = [
        record for record in audited
        if record["arm"] == arm and record["role"] == "task"
        and (record["input_tokens"], record["cached_input_tokens"], record["output_tokens"]) == tokens
    ]
    return matches[0] if len(matches) == 1 else None


def _run_of(records: list[dict | None]) -> str | None:
    """The single run behind a project's task rows, or None when they disagree or none ran."""
    runs = {r["run_id"] for r in records if r and r.get("run_id")}
    return runs.pop() if len(runs) == 1 else None


def _not_strict(record: dict | None) -> str | None:
    """`audit_unmatched` / `not_read` for a call that cannot count as a strict read, else None.

    A call with no codex session (a reuse hit) stays in, as it does in the original table.
    """
    if record is None or record["strict"] == "unmatched":
        return "audit_unmatched"
    if record["strict"] in ("attempted_not_read", "not_attempted"):
        return "not_read"
    return None


def strict_reason(
    arm: str,
    lenient: str | None,
    rec_a: dict | None,
    rec_b: dict | None,
    warm_a: dict | None = None,
    warm_b: dict | None = None,
) -> str | None:
    """The original exclusion, then the strict ones for knowledge arms: the warmup that seeded
    the arm, then the task call itself, must have read its sidecars."""
    if lenient is not None or arm not in KNOWLEDGE_ARMS:
        return lenient
    for warm in (warm_a, warm_b):
        state = _not_strict(warm)
        if state:
            return "audit_unmatched" if state == "audit_unmatched" else "warmup_not_strictly_read"
    for record in (rec_a, rec_b):
        state = _not_strict(record)
        if state:
            return "audit_unmatched" if state == "audit_unmatched" else "sidecar_not_strictly_read"
    return None


def _warmup_record(audited: list[dict], run_id: str | None, arm: str) -> dict | None:
    """The last warmup attempt for `arm` in the run that produced a project's task rows.

    None when that run is unknown (`_run_of` found none or several): the pair then fails
    closed as `audit_unmatched` instead of borrowing a warmup that also lacks a run id.
    """
    if run_id is None:
        return None
    warms =[r for r in audited if r["run_id"] == run_id and r["arm"] == arm and r["role"] == "warmup"]
    return max(warms, key=lambda r: r.get("seq") or 0) if warms else None


def paired_sensitivity(rep_a: dict, rep_b: dict, aud_a: list[dict], aud_b: list[dict]) -> dict:
    lenient_items: dict[str, list] = {}
    strict_items: dict[str, list] = {}
    excluded: list[dict] = []
    lenient_only: list[dict] = []
    for label in sorted(rep_a["by_project"]):
        det_a, det_b = rep_a["by_project"][label], rep_b["by_project"][label]
        for arm, rows_a in det_a["task_rows"].items():
            rows_b = det_b["task_rows"][arm]
            recs_a = [_task_record(row, aud_a, arm) for row in rows_a]
            recs_b = [_task_record(row, aud_b, arm) for row in rows_b]
            warm_a = warm_b = None
            if arm in KNOWLEDGE_ARMS:
                warm_a = _warmup_record(aud_a, _run_of(recs_a), arm)
                warm_b = _warmup_record(aud_b, _run_of(recs_b), arm)
                for build, warm in (("a", warm_a), ("b", warm_b)):
                    if warm and warm["lenient"] == "read" and warm["strict"] != "read":
                        lenient_only.append({"build": build, "project": label, "arm": arm, "call": "warmup"})
            for row_a, row_b, rec_a, rec_b in zip(rows_a, rows_b, recs_a, recs_b):
                reason = _pair_exclusion(
                    arm, row_a, row_b, (det_a.get("warmup") or {}).get(arm), (det_b.get("warmup") or {}).get(arm)
                )
                lenient_items.setdefault(arm, []).append((row_a, row_b, reason))
                strict = strict_reason(arm, reason, rec_a, rec_b, warm_a, warm_b)
                strict_items.setdefault(arm, []).append((row_a, row_b, strict))
                if strict and strict != reason:
                    excluded.append({"project": label, "arm": arm, "task": row_a.get("index"), "reason": strict})
                for build, rec in (("a", rec_a), ("b", rec_b)):
                    if rec and rec.get("lenient") == "read" and rec["strict"] != "read":
                        lenient_only.append({"build": build, "project": label, "arm": arm, "call": f"task {row_a.get('index')}"})
    keep = ("pairs", "excluded", "valid_pairs", "a_passed", "b_passed", "a_only_passed", "b_only_passed", "sign_test_p")

    def table(items: dict[str, list]) -> dict:
        return {arm: {k: v for k, v in _summarize_pairs(rows).items() if k in keep} for arm, rows in items.items()}

    return {
        "lenient": table(lenient_items),
        "strict": table(strict_items),
        # Pairs the strict criterion adds to the original exclusions, and the calls the lenient
        # check counted as read that strictly were not; both by masked project label.
        "strict_only_exclusions": excluded,
        "lenient_only_reads": lenient_only,
    }


def run(args: argparse.Namespace) -> dict:
    rep_a = json.loads(Path(args.report_a).read_text(encoding="utf-8"))
    rep_b = json.loads(Path(args.report_b).read_text(encoding="utf-8"))
    rows_a = [json.loads(line) for line in Path(args.checkpoint_a).read_text(encoding="utf-8").splitlines() if line.strip()]
    rows_b = [json.loads(line) for line in Path(args.checkpoint_b).read_text(encoding="utf-8").splitlines() if line.strip()]
    run_ids = [r["run_id"] for r in rows_a + rows_b if r.get("run_id")]
    since = min(_run_time(r) for r in run_ids) - timedelta(minutes=5)
    until = max(_run_time(r) for r in run_ids) + timedelta(hours=args.window_hours)
    rollouts = load_rollouts(_codex_home(args.codex_home), args.workspace_marker, since, until)
    aud_a, aud_b = audit_checkpoint(rows_a, rollouts), audit_checkpoint(rows_b, rollouts)
    return {
        "kind": "sidecar_read_audit",
        "analysis": "post-hoc sensitivity; the original lenient table stays primary",
        "a": rep_a.get("exoma"),
        "b": rep_b.get("exoma"),
        "rollouts_scanned": len(rollouts),
        "calls": {"a": _call_table(aud_a), "b": _call_table(aud_b)},
        "paired": paired_sensitivity(rep_a, rep_b, aud_a, aud_b),
        "not_assessed": ["served beyond tool output", "applied", "misapplied"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report-a", required=True)
    parser.add_argument("--checkpoint-a", required=True)
    parser.add_argument("--report-b", required=True)
    parser.add_argument("--checkpoint-b", required=True)
    parser.add_argument("--codex-home", default=None, help="default: $CODEX_HOME or ~/.codex")
    parser.add_argument("--workspace-marker", default="aw-kexp-real-", help="substring of the experiment workspace paths")
    parser.add_argument("--window-hours", type=float, default=12.0, help="rollouts started up to this long after the last run")
    parser.add_argument("--output-json", default=None)
    args = parser.parse_args(argv)
    result = run(args)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output_json:
        Path(args.output_json).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
