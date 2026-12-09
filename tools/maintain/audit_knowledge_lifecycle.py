#!/usr/bin/env python3
"""Offline Stage 0 audit for sidecar attribution, bad-cache rate, and curator policies (EXP-A4 / EXP-B1).

Read-only analysis over `.workflow/data/` (`facts.jsonl`, `evidence.jsonl`, `tasks.jsonl`,
`usage.jsonl`, and archived `sessions/*/logs/*/call.meta.json`):

  EXP-A4  Sidecar attribution (`served_facts` -> `cited` vs `ignored`, co-occurrence with
          `fail`/`incomplete` verdicts) and `evidence.jsonl` bad-cache candidates where
          `anchors_complete=True` despite failed/incomplete/zero-citation generation.
  EXP-B1  Counterfactual lifecycle replay comparing:
            - `anchor_only`: Exoma 1.3.3 baseline (`weighted` over placeable facts)
            - `time_decay`: Hermes-style age pruning (`stale_days=14`, `archive_days=30`, tracked separately)
            - `outcome_anchor_k{K}`: quarantine after `K` uncited/failed strikes
            - `soft_demotion`: decay relevance on clean uncited serves; quarantine only on verified failure/incomplete strikes
            - `tiered_decay_t*_f*`: Exoma 1.4.0 uncited decay, one arm per (thresholds, factors) table
              of `--decay-grid`; floor on the raw score, then `score *= uncited_decay_factor(streak)`

  The decay selection rule is fixed before any sweep (`select_decay_default`): the arm with the
  highest citation precision among those with `false_eviction_rate_vs_anchor <= 0.05` and a
  precision above `anchor_only`; none qualifies -> ship decay off.

Usage:
  uv run python tools/maintain/audit_knowledge_lifecycle.py --project .
  uv run python tools/maintain/audit_knowledge_lifecycle.py --projects-root <dir> --export out.json
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import glob
import json
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from exoma.core.audit import metrics  # noqa: E402
from exoma.core.evidence import fact_store  # noqa: E402
from tools.maintain import replay_facts as replay  # noqa: E402


def _load_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows: list[dict] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    s = str(value).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _fact_key(fact: dict) -> str:
    if fact.get("key"):
        return str(fact["key"])
    file_norm = replay._norm(fact.get("file"))
    line = fact.get("line")
    claim = str(fact.get("claim") or "")[:120]
    return f"{file_norm}:{line}:{claim}"


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def _normalize_verdict(raw: str | None, *, ok: bool | None = None) -> str:
    v = (raw or "").strip().lower()
    if v in ("pass", "done"):
        return "pass"
    if v in ("fail", "needs fix", "needs_fix"):
        return "fail"
    if v in ("incomplete",):
        return "incomplete"
    if ok is False:
        return "fail"
    return "unknown"


def _index_usage_and_tasks(
    root: Path,
) -> tuple[dict[str, dict], dict[str, list[dict]], dict[str, str]]:
    """Index `usage.jsonl` by prompt_id, `tasks.jsonl` by prompt_id, and session verify verdicts."""
    data_dir = root / ".workflow" / "data"
    usage_by_pid: dict[str, dict] = {}
    session_verdict: dict[str, str] = {}
    for row in _load_jsonl(data_dir / "usage.jsonl"):
        pid = row.get("prompt_id")
        if pid:
            usage_by_pid[str(pid)] = row
        sid = row.get("session_id")
        norm = _normalize_verdict(row.get("verdict"), ok=row.get("ok"))
        if sid and norm != "unknown":
            # Prefer explicit verify failure/incomplete over pass within a session summary.
            prev = session_verdict.get(str(sid))
            if prev is None or norm in ("fail", "incomplete"):
                session_verdict[str(sid)] = norm

    tasks_by_pid: dict[str, list[dict]] = defaultdict(list)
    for row in _load_jsonl(data_dir / "tasks.jsonl"):
        pid = row.get("prompt_id")
        if pid:
            tasks_by_pid[str(pid)].append(row)
        sid = row.get("session_id")
        norm = _normalize_verdict(row.get("verdict"))
        if sid and norm != "unknown" and str(sid) not in session_verdict:
            session_verdict[str(sid)] = norm

    return usage_by_pid, tasks_by_pid, session_verdict


def _call_outcome(
    folder: Path,
    usage_by_pid: dict[str, dict],
    tasks_by_pid: dict[str, list[dict]],
    session_verdict: dict[str, str],
) -> tuple[str, dict | None]:
    prompt_id = folder.name
    session_id = folder.parent.parent.name if folder.parent.name == "logs" else ""
    usage_row = usage_by_pid.get(prompt_id)
    if usage_row is not None:
        v = _normalize_verdict(usage_row.get("verdict"), ok=usage_row.get("ok"))
        if v != "unknown":
            return v, usage_row
    for trow in tasks_by_pid.get(prompt_id, ()):
        v = _normalize_verdict(trow.get("verdict"))
        if v != "unknown":
            return v, usage_row
    if session_id and session_id in session_verdict:
        return session_verdict[session_id], usage_row
    if usage_row is not None and usage_row.get("ok") is False:
        return "fail", usage_row
    return "unknown", usage_row


def _collect_calls(root: Path) -> tuple[list[dict], Counter, list[Path]]:
    """Collect valid archived exploration/reasoning calls in chronological order."""
    usage_by_pid, tasks_by_pid, session_verdict = _index_usage_and_tasks(root)
    skipped: Counter = Counter()
    calls: list[dict] = []
    inputs: list[Path] = []
    data_dir = root / ".workflow" / "data"
    for fname in ("facts.jsonl", "evidence.jsonl", "tasks.jsonl", "usage.jsonl"):
        p = data_dir / fname
        if p.is_file():
            inputs.append(p)

    for folder, meta in replay.archived_calls(root):
        if meta is None:
            skipped["unreadable_meta"] += 1
            continue
        role = meta.get("role")
        if role not in replay.ROLES:
            continue
        try:
            prompt = (folder / "prompt.md").read_text(encoding="utf-8")
            answer = (folder / "output.raw.md").read_text(encoding="utf-8")
        except OSError:
            skipped["missing_prompt_or_output"] += 1
            continue
        task = replay.task_text(prompt)
        if not task or not answer.strip():
            skipped["no_task_or_empty_output"] += 1
            continue
        when = str(meta.get("recorded_at") or "")
        when_dt = _parse_ts(when)
        if not when or when_dt is None:
            skipped["no_or_invalid_recorded_at"] += 1
            continue

        outcome, usage_row = _call_outcome(folder, usage_by_pid, tasks_by_pid, session_verdict)
        cited = replay.citations(answer)
        recorded = meta.get("served_facts")
        calls.append({
            "folder": folder,
            "prompt_id": folder.name,
            "role": role,
            "task": task,
            "when": when,
            "when_dt": when_dt,
            "cited": cited,
            "citation_count": len(cited),
            "outcome": outcome,
            "usage_ok": None if usage_row is None else usage_row.get("ok"),
            "recorded_served": recorded if isinstance(recorded, list) else None,
        })
        inputs.extend([folder / "call.meta.json", folder / "prompt.md", folder / "output.raw.md"])

    calls.sort(key=lambda c: c["when_dt"])
    return calls, skipped, inputs


def _audit_evidence_cache(root: Path, usage_by_pid: dict[str, dict], tasks_by_pid: dict[str, list[dict]]) -> dict:
    """EXP-A4 part 2: identify `evidence.jsonl` entries eligible for reuse despite poor generation."""
    ev_rows = _load_jsonl(root / ".workflow" / "data" / "evidence.jsonl")
    complete_true = 0
    complete_false = 0
    bad_candidates = 0
    bad_reasons: Counter = Counter()

    for row in ev_rows:
        is_complete = bool(row.get("anchors_complete"))
        if is_complete:
            complete_true += 1
        else:
            complete_false += 1
            continue

        art_path = str(row.get("artifact_path") or "")
        prompt_id = Path(art_path).parent.name if art_path else ""
        usage_row = usage_by_pid.get(prompt_id) if prompt_id else None
        verdict = "unknown"
        if usage_row is not None:
            verdict = _normalize_verdict(usage_row.get("verdict"), ok=usage_row.get("ok"))
        if verdict == "unknown" and prompt_id:
            for trow in tasks_by_pid.get(prompt_id, ()):
                verdict = _normalize_verdict(trow.get("verdict"))
                if verdict != "unknown":
                    break

        cited_count = None
        if art_path:
            art = Path(art_path)
            if art.is_file():
                try:
                    cited_count = len(replay.citations(art.read_text(encoding="utf-8")))
                except OSError:
                    cited_count = None

        reasons: list[str] = []
        if usage_row is not None and usage_row.get("ok") is False:
            reasons.append("usage_ok_false")
        if verdict in ("fail", "incomplete"):
            reasons.append(f"verdict_{verdict}")
        if cited_count == 0:
            reasons.append("zero_citations")
        if reasons:
            bad_candidates += 1
            for r in reasons:
                bad_reasons[r] += 1

    return {
        "total_entries": len(ev_rows),
        "anchors_complete_true": complete_true,
        "anchors_complete_false": complete_false,
        "bad_cache_candidates": bad_candidates,
        "bad_cache_rate_among_complete": _rate(bad_candidates, complete_true),
        "bad_reasons": dict(bad_reasons),
    }


def _audit_attribution(calls: list[dict], fail_thresholds: tuple[int, ...]) -> dict:
    """EXP-A4 part 1: recorded `served_facts` citation vs failure co-occurrence."""
    outcome_counts: Counter = Counter(c["outcome"] for c in calls)
    calls_with_recorded = 0
    served_total = 0
    cited_total = 0
    ignored_total = 0
    served_failed_or_incomplete = 0
    uncited_failed_or_incomplete = 0

    fact_uncited: Counter = Counter()
    fact_fail_co: Counter = Counter()
    fact_strike: Counter = Counter()

    for call in calls:
        recorded = call["recorded_served"]
        if recorded is None:
            continue
        calls_with_recorded += 1
        bad_outcome = call["outcome"] in ("fail", "incomplete")
        for fact in recorded:
            if not isinstance(fact, dict):
                continue
            fk = _fact_key(fact)
            served_total += 1
            used = replay.is_cited(fact, call["cited"])
            if used:
                cited_total += 1
            else:
                ignored_total += 1
                fact_uncited[fk] += 1
            if bad_outcome:
                served_failed_or_incomplete += 1
                fact_fail_co[fk] += 1
                if not used:
                    uncited_failed_or_incomplete += 1
            if (not used) or bad_outcome:
                fact_strike[fk] += 1

    threshold_stats = {}
    for k in fail_thresholds:
        threshold_stats[f"k{k}"] = {
            "facts_with_fail_cooccurrence_ge_k": sum(1 for v in fact_fail_co.values() if v >= k),
            "facts_with_uncited_or_fail_ge_k": sum(1 for v in fact_strike.values() if v >= k),
        }

    return {
        "total_calls": len(calls),
        "outcome_counts": dict(outcome_counts),
        "calls_with_recorded_served": calls_with_recorded,
        "recorded_served": served_total,
        "recorded_cited": cited_total,
        "recorded_ignored": ignored_total,
        "recorded_citation_rate": _rate(cited_total, served_total),
        "served_on_failed_or_incomplete": served_failed_or_incomplete,
        "uncited_on_failed_or_incomplete": uncited_failed_or_incomplete,
        "distinct_served_facts": len(set(fact_uncited) | set(fact_fail_co) | set(fact_strike)),
        "threshold_stats": threshold_stats,
    }


def _soft_demoted_weighted(
    project_root: Path,
    task: str,
    role: str,
    facts: list[dict],
    soft_demotes: Counter,
    *,
    decay: float = 0.75,
    drop_after: int = 3,
) -> tuple[list[dict], int]:
    """Rank candidates while soft-demoting uncited facts; drop below floor only after `drop_after` uncited serves."""
    floor = fact_store._policy_float(project_root, "fact_min_relevance", fact_store.MIN_RELEVANCE_SCORE)
    limit = fact_store._policy_limit(project_root, role)
    scored: list[tuple[tuple, dict]] = []
    demoted_below_floor = 0
    for f in facts:
        raw_score, id_hits = fact_store.relevance(task, f.get("claim", ""), f.get("file"))
        if raw_score < floor:
            continue
        demotes = soft_demotes.get(_fact_key(f), 0)
        if demotes <= 0:
            eff_score = raw_score
        elif demotes < drop_after:
            eff_score = max(floor, raw_score / (1.0 + 0.25 * demotes))
        else:
            eff_score = raw_score * (decay ** demotes)
        if eff_score < floor:
            demoted_below_floor += 1
            continue
        rank = (-eff_score, -id_hits, fact_store._newest_first(f.get("captured_at")), f.get("claim", ""))
        scored.append((rank, f))
    scored.sort(key=lambda pair: pair[0])
    return [f for _, f in scored[:limit]], demoted_below_floor


# Exoma 1.4.0 ships thresholds (3, 6, 10) with factors (0.85, 0.7, 0.5) uncalibrated; the grid
# brackets them on both axes. Every table obeys `fact_store._uncited_decay_tiers`' rules.
DEFAULT_DECAY_GRID: tuple[tuple[tuple[int, ...], tuple[float, ...]], ...] = tuple(
    (thresholds, factors)
    for thresholds in ((2, 4, 8), (3, 6, 10), (4, 8, 12), (5, 10, 15))
    for factors in ((0.9, 0.8, 0.6), (0.85, 0.7, 0.5), (0.75, 0.5, 0.25))
)
MAX_FALSE_EVICTION_RATE = 0.05


def _validate_decay_table(thresholds: tuple[int, ...], factors: tuple[float, ...]) -> list[tuple[int, float]]:
    """The tier list for one grid entry, refused when Exoma would read it as its defaults.

    `fact_store._uncited_decay_tiers` silently replaces a malformed table with the defaults, so an
    invalid entry would measure the defaults under another name.
    """
    if not thresholds or len(thresholds) != len(factors):
        raise ValueError(f"decay table needs one factor per threshold: {thresholds} / {factors}")
    tiers: list[tuple[int, float]] = []
    for threshold, factor in zip(thresholds, factors):
        if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold <= 0:
            raise ValueError(f"decay threshold must be a positive integer: {threshold!r}")
        if isinstance(factor, bool) or not isinstance(factor, (int, float)) or not 0 < factor <= 1:
            raise ValueError(f"decay factor must be in (0, 1]: {factor!r}")
        if tiers and threshold <= tiers[-1][0]:
            raise ValueError(f"decay thresholds must ascend strictly: {thresholds}")
        tiers.append((threshold, float(factor)))
    return tiers


def decay_arm_name(thresholds: tuple[int, ...], factors: tuple[float, ...]) -> str:
    return "tiered_decay_t" + "-".join(str(t) for t in thresholds) + "_f" + "-".join(f"{x:g}" for x in factors)


def parse_decay_grid(text: str) -> tuple[tuple[tuple[int, ...], tuple[float, ...]], ...]:
    """`3,6,10:0.85,0.7,0.5;4,8,12:0.9,0.8,0.6` -> validated grid entries."""
    grid = []
    for entry in (part.strip() for part in text.split(";")):
        if not entry:
            continue
        left, _, right = entry.partition(":")
        thresholds = tuple(int(x) for x in left.split(",") if x.strip())
        factors = tuple(float(x) for x in right.split(",") if x.strip())
        _validate_decay_table(thresholds, factors)
        grid.append((thresholds, factors))
    if not grid:
        raise ValueError("empty decay grid")
    return tuple(grid)


def _over_floor(project_root: Path, task: str, facts: list[dict]) -> list[tuple[float, int, dict]]:
    """(raw score, id hits, fact) for every candidate at or above the relevance floor."""
    floor = fact_store._policy_float(project_root, "fact_min_relevance", fact_store.MIN_RELEVANCE_SCORE)
    out = []
    for f in facts:
        raw_score, id_hits = fact_store.relevance(task, f.get("claim", ""), f.get("file"))
        if raw_score >= floor:
            out.append((raw_score, id_hits, f))
    return out


def _tiered_decay_rank(
    over_floor: list[tuple[float, int, dict]],
    limit: int,
    streaks: Counter,
    tiers: list[tuple[int, float]],
) -> list[dict]:
    """`fact_store.load_relevant`'s 1.4.0 ranking: the floor already saw the raw score, decay scales the rank score."""
    scored = []
    for raw_score, id_hits, f in over_floor:
        score = raw_score
        streak = streaks.get(_fact_key(f), 0)
        if streak:
            score *= fact_store.uncited_decay_factor(streak, tiers)
        rank = (-score, -id_hits, fact_store._newest_first(f.get("captured_at")), f.get("claim", ""))
        scored.append((rank, f))
    scored.sort(key=lambda pair: pair[0])
    return [f for _, f in scored[:limit]]


def select_decay_default(policies: dict[str, dict], max_false_eviction: float = MAX_FALSE_EVICTION_RATE) -> dict:
    """Apply the pre-registered rule to aggregated arms: the highest-precision decay arm within the
    eviction bound that beats `anchor_only`, ties to fewer evictions then the milder table; else off."""
    base = policies.get("anchor_only") or {}
    base_precision = base.get("citation_precision")
    candidates = []
    for name, row in policies.items():
        if not name.startswith("tiered_decay_"):
            continue
        precision = row.get("citation_precision")
        eviction = row.get("false_eviction_rate_vs_anchor")
        if precision is None or eviction is None or base_precision is None:
            continue
        if eviction <= max_false_eviction and precision > base_precision:
            candidates.append((-precision, eviction, -row.get("decay_first_threshold", 0), -row.get("decay_first_factor", 0.0), name))
    rule = {
        # max citation_precision with false_eviction_rate_vs_anchor <= bound and precision > anchor_only; else off
        "rule": "max_precision_within_eviction_bound_else_off",
        "max_false_eviction": max_false_eviction,
        "anchor_only_precision": base_precision,
        "qualifying_arms": len(candidates),
    }
    if not candidates:
        return {**rule, "enabled": False, "arm": None}
    best = sorted(candidates)[0][-1]
    row = policies[best]
    return {
        **rule,
        "enabled": True,
        "arm": best,
        "thresholds": row.get("decay_thresholds"),
        "factors": row.get("decay_factors"),
        "citation_precision": row.get("citation_precision"),
        "false_eviction_rate_vs_anchor": row.get("false_eviction_rate_vs_anchor"),
    }


def _simulate_policies(
    root: Path,
    calls: list[dict],
    facts: list[dict],
    *,
    stale_days: int,
    archive_days: int,
    fail_thresholds: tuple[int, ...],
    decay_grid: tuple[tuple[tuple[int, ...], tuple[float, ...]], ...] = DEFAULT_DECAY_GRID,
) -> dict:
    """EXP-B1: counterfactual lifecycle replay (`anchor_only`, `time_decay`, `outcome_anchor_k*`, `soft_demotion`, `tiered_decay_*`)."""
    decay_arms = {decay_arm_name(t, f): (t, f, _validate_decay_table(t, f)) for t, f in decay_grid}
    policy_names = (
        ["anchor_only", "time_decay"]
        + [f"outcome_anchor_k{k}" for k in fail_thresholds]
        + ["soft_demotion"]
        + list(decay_arms)
    )
    metrics_by_policy: dict[str, dict] = {
        name: {
            "calls": 0,
            "candidates_total": 0,
            "served": 0,
            "cited": 0,
            "uncited_distractors": 0,
            "false_evictions": 0,
            "stale_skipped": 0,
            "archived_skipped": 0,
            "stale_or_archived_skipped": 0,
            "quarantined_skipped": 0,
            "soft_demoted_below_floor": 0,
            "served_set_changed_vs_anchor": 0,
            "served_order_changed_vs_anchor": 0,
            "over_limit_calls": 0,
            "cited_rank_sum": 0,
        }
        for name in policy_names
    }
    # In-memory uncited streaks per decay arm, following `fact_store.record_citations`: a served
    # fact resets on citation and grows otherwise, only on calls that did not fail. The archive has
    # no reuse flag, so reuse hits are not told apart (they rarely archive an answer).
    decay_streaks: dict[str, Counter] = {name: Counter() for name in decay_arms}

    last_used_by_fact: dict[str, datetime] = {}
    for f in facts:
        ts = _parse_ts(f.get("captured_at"))
        if ts is not None:
            last_used_by_fact[_fact_key(f)] = ts

    strikes_by_k: dict[int, Counter] = {k: Counter() for k in fail_thresholds}
    soft_demotes: Counter = Counter()
    soft_fail_strikes: Counter = Counter()
    soft_hard_k = min(fail_thresholds) if fail_thresholds else 2
    stale_delta = timedelta(days=stale_days)
    archive_delta = timedelta(days=archive_days)

    for call in calls:
        when = call["when"]
        when_dt = call["when_dt"]
        before = [f for f in facts if str(f.get("captured_at") or "") < when]
        if not before:
            for name in policy_names:
                metrics_by_policy[name]["calls"] += 1
            continue

        baseline_served = replay.weighted(root, call["task"], call["role"], before)
        baseline_cited_keys = {
            _fact_key(f) for f in baseline_served if replay.is_cited(f, call["cited"])
        }

        # 1. anchor_only
        m_base = metrics_by_policy["anchor_only"]
        m_base["calls"] += 1
        m_base["candidates_total"] += len(before)
        m_base["served"] += len(baseline_served)
        m_base["cited"] += len(baseline_cited_keys)
        m_base["uncited_distractors"] += len(baseline_served) - len(baseline_cited_keys)

        # 2. time_decay (Hermes-style stale/archive by inactivity window; tracked separately)
        active_time: list[dict] = []
        skipped_stale = 0
        skipped_archived = 0
        for f in before:
            fk = _fact_key(f)
            ref_dt = last_used_by_fact.get(fk) or _parse_ts(f.get("captured_at")) or when_dt
            age = when_dt - ref_dt
            if age >= archive_delta:
                skipped_archived += 1
            elif age >= stale_delta:
                skipped_stale += 1
            else:
                active_time.append(f)
        served_time = replay.weighted(root, call["task"], call["role"], active_time)
        served_time_keys = {_fact_key(f) for f in served_time}
        cited_time = sum(1 for f in served_time if replay.is_cited(f, call["cited"]))
        m_time = metrics_by_policy["time_decay"]
        m_time["calls"] += 1
        m_time["candidates_total"] += len(active_time)
        m_time["served"] += len(served_time)
        m_time["cited"] += cited_time
        m_time["uncited_distractors"] += len(served_time) - cited_time
        m_time["stale_skipped"] += skipped_stale
        m_time["archived_skipped"] += skipped_archived
        m_time["stale_or_archived_skipped"] += skipped_stale + skipped_archived
        m_time["false_evictions"] += len(baseline_cited_keys - served_time_keys)

        # Update last_used_by_fact from actual citation in the archived output
        for f in before:
            if replay.is_cited(f, call["cited"]):
                last_used_by_fact[_fact_key(f)] = when_dt

        # 3. outcome_anchor_k{K}
        bad_outcome = call["outcome"] in ("fail", "incomplete")
        for k in fail_thresholds:
            pname = f"outcome_anchor_k{k}"
            strikes = strikes_by_k[k]
            active_out: list[dict] = []
            quarantined = 0
            for f in before:
                if strikes[_fact_key(f)] >= k:
                    quarantined += 1
                else:
                    active_out.append(f)
            served_out = replay.weighted(root, call["task"], call["role"], active_out)
            served_out_keys = {_fact_key(f) for f in served_out}
            cited_out = 0
            for f in served_out:
                fk = _fact_key(f)
                used = replay.is_cited(f, call["cited"])
                if used and not bad_outcome:
                    cited_out += 1
                    strikes[fk] = 0
                else:
                    if used:
                        cited_out += 1
                    strikes[fk] += 1
            m_out = metrics_by_policy[pname]
            m_out["calls"] += 1
            m_out["candidates_total"] += len(active_out)
            m_out["served"] += len(served_out)
            m_out["cited"] += cited_out
            m_out["uncited_distractors"] += len(served_out) - cited_out
            m_out["quarantined_skipped"] += quarantined
            m_out["false_evictions"] += len(baseline_cited_keys - served_out_keys)

        # 4. soft_demotion (clean/incomplete uncited lowers priority; hard quarantine only on explicit fail)
        fail_outcome = call["outcome"] == "fail"
        active_soft: list[dict] = []
        soft_quarantined = 0
        for f in before:
            if soft_fail_strikes[_fact_key(f)] >= soft_hard_k:
                soft_quarantined += 1
            else:
                active_soft.append(f)
        served_soft, demoted_dropped = _soft_demoted_weighted(
            root,
            call["task"],
            call["role"],
            active_soft,
            soft_demotes,
        )
        served_soft_keys = {_fact_key(f) for f in served_soft}
        cited_soft = 0
        for f in served_soft:
            fk = _fact_key(f)
            used = replay.is_cited(f, call["cited"])
            if used and not fail_outcome:
                cited_soft += 1
                soft_demotes[fk] = 0
                soft_fail_strikes[fk] = 0
            elif not fail_outcome:
                soft_demotes[fk] += 1
            else:
                if used:
                    cited_soft += 1
                soft_fail_strikes[fk] += 1
        m_soft = metrics_by_policy["soft_demotion"]
        m_soft["calls"] += 1
        m_soft["candidates_total"] += len(active_soft)
        m_soft["served"] += len(served_soft)
        m_soft["cited"] += cited_soft
        m_soft["uncited_distractors"] += len(served_soft) - cited_soft
        m_soft["quarantined_skipped"] += soft_quarantined
        m_soft["soft_demoted_below_floor"] += demoted_dropped
        m_soft["false_evictions"] += len(baseline_cited_keys - served_soft_keys)

        # 5. tiered_decay_* (Exoma 1.4.0 uncited decay, one arm per grid table)
        over_floor = _over_floor(root, call["task"], before)
        limit = fact_store._policy_limit(root, call["role"])
        over_limit = len(over_floor) > limit
        baseline_keys = [_fact_key(f) for f in baseline_served]
        counts_streak = call.get("usage_ok") is not False
        for name, (thresholds, factors, tiers) in decay_arms.items():
            streaks = decay_streaks[name]
            served_dec = _tiered_decay_rank(over_floor, limit, streaks, tiers)
            served_dec_keys = [_fact_key(f) for f in served_dec]
            cited_dec = 0
            rank_sum = 0
            for position, f in enumerate(served_dec, start=1):
                fk = _fact_key(f)
                used = replay.is_cited(f, call["cited"])
                if used:
                    cited_dec += 1
                    rank_sum += position
                if counts_streak:
                    streaks[fk] = 0 if used else streaks[fk] + 1
            m_dec = metrics_by_policy[name]
            m_dec["calls"] += 1
            m_dec["candidates_total"] += len(over_floor)
            m_dec["served"] += len(served_dec)
            m_dec["cited"] += cited_dec
            m_dec["cited_rank_sum"] += rank_sum
            m_dec["uncited_distractors"] += len(served_dec) - cited_dec
            m_dec["false_evictions"] += len(baseline_cited_keys - set(served_dec_keys))
            # the set is what the model sees; the order also feeds the evidence-reuse fingerprint
            m_dec["served_set_changed_vs_anchor"] += int(set(served_dec_keys) != set(baseline_keys))
            m_dec["served_order_changed_vs_anchor"] += int(served_dec_keys != baseline_keys)
            m_dec["over_limit_calls"] += int(over_limit)
        m_base["over_limit_calls"] += int(over_limit)
        m_base["cited_rank_sum"] += sum(
            position for position, f in enumerate(baseline_served, start=1) if replay.is_cited(f, call["cited"])
        )

    base_distractors = metrics_by_policy["anchor_only"]["uncited_distractors"]
    summary: dict[str, dict] = {}
    for name, row in metrics_by_policy.items():
        reduction = (
            round((base_distractors - row["uncited_distractors"]) / base_distractors, 4)
            if base_distractors
            else None
        )
        summary[name] = {
            **row,
            **_decay_fields(name, decay_arms),
            "mean_cited_rank": _rate(row["cited_rank_sum"], row["cited"]),
            "citation_precision": _rate(row["cited"], row["served"]),
            "false_eviction_rate_vs_anchor": _rate(row["false_evictions"], metrics_by_policy["anchor_only"]["cited"]),
            "distractor_reduction_vs_anchor": reduction,
        }
    return summary


def _decay_fields(name: str, decay_arms: dict) -> dict:
    if name not in decay_arms:
        return {}
    thresholds, factors, _ = decay_arms[name]
    return {
        "decay_thresholds": list(thresholds),
        "decay_factors": list(factors),
        "decay_first_threshold": thresholds[0],
        "decay_first_factor": factors[0],
    }


def audit_project(
    project_root: Path,
    *,
    stale_days: int = 14,
    archive_days: int = 30,
    fail_thresholds: tuple[int, ...] = (2, 3),
    decay_grid: tuple[tuple[tuple[int, ...], tuple[float, ...]], ...] = DEFAULT_DECAY_GRID,
) -> tuple[dict | None, Counter, list[Path]]:
    """Run EXP-A4 and EXP-B1 read-only over one `.workflow/` project."""
    store = fact_store._facts_path(project_root)
    ev_path = project_root / ".workflow" / "data" / "evidence.jsonl"
    if not store.is_file() and not ev_path.is_file():
        return None, Counter({"no_store": 1}), []

    usage_by_pid, tasks_by_pid, _ = _index_usage_and_tasks(project_root)
    calls, skipped, inputs = _collect_calls(project_root)
    facts = replay.placeable_facts(project_root) if store.is_file() else []
    exp_a4_attr = _audit_attribution(calls, fail_thresholds)
    exp_a4_cache = _audit_evidence_cache(project_root, usage_by_pid, tasks_by_pid)
    exp_b1 = _simulate_policies(
        project_root,
        calls,
        facts,
        stale_days=stale_days,
        archive_days=archive_days,
        fail_thresholds=fail_thresholds,
        decay_grid=decay_grid,
    )
    return {
        "placeable_facts": len(facts),
        "calls_replayed": len(calls),
        "exp_a4_attribution": exp_a4_attr,
        "exp_a4_evidence_cache": exp_a4_cache,
        "exp_b1_curator_replay": exp_b1,
    }, skipped, inputs


def _resolve_projects(
    projects: list[Path],
    projects_root: Path | None,
    excludes: list[str],
) -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()
    candidates: list[Path] = []
    if projects_root is not None:
        for p in sorted(glob.glob(os.path.join(str(projects_root), "*"))):
            if os.path.isdir(os.path.join(p, ".workflow")):
                candidates.append(Path(p))
    if projects:
        candidates.extend(projects)
    if not candidates:
        candidates.append(REPO_ROOT)

    for p in candidates:
        resolved = p.resolve()
        if resolved.name in excludes or not (resolved / ".workflow").is_dir():
            continue
        key = str(resolved).lower()
        if key not in seen:
            seen.add(key)
            found.append(resolved)
    return found


def run_audit(
    *,
    projects: list[Path] | None = None,
    projects_root: Path | None = None,
    excludes: list[str] | None = None,
    stale_days: int = 14,
    archive_days: int = 30,
    fail_thresholds: tuple[int, ...] = (2, 3),
    decay_grid: tuple[tuple[tuple[int, ...], tuple[float, ...]], ...] = DEFAULT_DECAY_GRID,
) -> tuple[dict, list[str]]:
    targets = _resolve_projects(projects or [], projects_root, excludes or [])
    skipped_total: Counter = Counter()
    inputs: list[Path] = []
    per_project: dict[str, dict] = {}
    project_names: list[str] = []

    agg_attr = Counter()
    agg_cache = Counter()
    agg_cache_reasons: Counter = Counter()
    agg_policies: dict[str, Counter] = defaultdict(Counter)

    for path in targets:
        res, skipped, proj_inputs = audit_project(
            path,
            stale_days=stale_days,
            archive_days=archive_days,
            fail_thresholds=fail_thresholds,
            decay_grid=decay_grid,
        )
        skipped_total.update(skipped)
        inputs.extend(proj_inputs)
        if res is None:
            continue
        label = f"P{metrics.project_letters(len(per_project))}"
        per_project[label] = res
        project_names.append(path.name)

        attr = res["exp_a4_attribution"]
        for k in (
            "total_calls",
            "calls_with_recorded_served",
            "recorded_served",
            "recorded_cited",
            "recorded_ignored",
            "served_on_failed_or_incomplete",
            "uncited_on_failed_or_incomplete",
            "distinct_served_facts",
        ):
            agg_attr[k] += int(attr.get(k) or 0)

        cache = res["exp_a4_evidence_cache"]
        for k in ("total_entries", "anchors_complete_true", "anchors_complete_false", "bad_cache_candidates"):
            agg_cache[k] += int(cache.get(k) or 0)
        agg_cache_reasons.update(cache.get("bad_reasons") or {})

        for pname, prow in res["exp_b1_curator_replay"].items():
            for mk, mv in prow.items():
                if isinstance(mv, int):
                    agg_policies[pname][mk] += mv

    agg_b1: dict[str, dict] = {}
    base_dist = agg_policies["anchor_only"]["uncited_distractors"] if "anchor_only" in agg_policies else 0
    base_cited = agg_policies["anchor_only"]["cited"] if "anchor_only" in agg_policies else 0
    decay_arms = {decay_arm_name(t, f): (t, f, None) for t, f in decay_grid}
    for pname, counts in agg_policies.items():
        d = dict(counts)
        for key in ("decay_first_threshold",):
            d.pop(key, None)
        d.update(_decay_fields(pname, decay_arms))
        d["mean_cited_rank"] = _rate(d.get("cited_rank_sum", 0), d.get("cited", 0))
        d["citation_precision"] = _rate(d.get("cited", 0), d.get("served", 0))
        d["false_eviction_rate_vs_anchor"] = _rate(d.get("false_evictions", 0), base_cited)
        d["distractor_reduction_vs_anchor"] = (
            round((base_dist - d.get("uncited_distractors", 0)) / base_dist, 4) if base_dist else None
        )
        agg_b1[pname] = d

    report = {
        "provenance": metrics.provenance(
            "tools.maintain.audit_knowledge_lifecycle",
            {
                "stale_days": stale_days,
                "archive_days": archive_days,
                "fail_thresholds": list(fail_thresholds),
                "decay_grid": [[list(t), list(f)] for t, f in decay_grid],
                "max_false_eviction": MAX_FALSE_EVICTION_RATE,
                "excluded": len(excludes or []),
            },
            inputs,
            metric_ids=[],
        ),
        "stage": "stage0-offline-audit",
        "projects": len(per_project),
        "skipped": dict(skipped_total),
        "aggregate": {
            "exp_a4_attribution": {
                **dict(agg_attr),
                "recorded_citation_rate": _rate(agg_attr["recorded_cited"], agg_attr["recorded_served"]),
            },
            "exp_a4_evidence_cache": {
                **dict(agg_cache),
                "bad_cache_rate_among_complete": _rate(
                    agg_cache["bad_cache_candidates"], agg_cache["anchors_complete_true"]
                ),
                "bad_reasons": dict(agg_cache_reasons),
            },
            "exp_b1_curator_replay": agg_b1,
            "decay_selection": select_decay_default(agg_b1),
        },
        "per_project": per_project,
    }
    return report, project_names


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", action="append", default=[], type=Path, help="project root containing .workflow/")
    ap.add_argument("--projects-root", type=Path, default=None, help="directory holding projects with .workflow/")
    ap.add_argument("--exclude", action="append", default=[], help="project directory name to skip")
    ap.add_argument("--stale-days", type=int, default=14, help="Hermes-style stale inactivity window in days")
    ap.add_argument("--archive-days", type=int, default=30, help="Hermes-style archive inactivity window in days")
    ap.add_argument("--fail-thresholds", default="2,3", help="comma-separated K values for outcome_anchor")
    ap.add_argument(
        "--decay-grid",
        default=None,
        help="uncited-decay tables `t1,t2,t3:f1,f2,f3;...` (default: the 4x3 grid around Exoma 1.4.0's defaults)",
    )
    ap.add_argument("--export", type=Path, default=None, help="write sanitized report via metrics.write_export")
    ap.add_argument("--output-json", type=Path, default=None, help="write raw JSON report locally")
    args = ap.parse_args(argv)

    thresholds = tuple(int(x.strip()) for x in args.fail_thresholds.split(",") if x.strip())
    report, project_names = run_audit(
        projects=args.project,
        projects_root=args.projects_root,
        excludes=args.exclude,
        stale_days=args.stale_days,
        archive_days=args.archive_days,
        fail_thresholds=thresholds or (2, 3),
        decay_grid=parse_decay_grid(args.decay_grid) if args.decay_grid else DEFAULT_DECAY_GRID,
    )
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.export:
        args.export.parent.mkdir(parents=True, exist_ok=True)
        metrics.write_export(report, args.export, forbidden=project_names)
    print(json.dumps(report, indent=2))
    return 0 if report["projects"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
