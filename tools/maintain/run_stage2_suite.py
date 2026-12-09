#!/usr/bin/env python3
"""Stage 2 non-blocking evaluation suite on the pinned Exoma (Tier-0 offline + Tier-1 probes).

Reuses isolated workspace & grading helpers from `tools.maintain.run_followup_suite` and
`tools.maintain.run_knowledge_exp` without modifying the Stage 1 re-baseline harness:

  Tier-0 (0 LLM tokens):
    - `stale_archive_separation`: verifies Stage 0/2 `time_decay` separates stale (14..29d)
      from archive (>=30d) and exercises `soft_demotion` vs hard strike quarantine.
    - `evidence_incomplete_anchor_gate`: verifies `evidence_store.find_fresh_with_reason`
      accepts complete fresh artifacts and rejects incomplete or line-shifted anchors.
    - `telemetry_partial_stream`: verifies `task_telemetry.load_events` reports `partial` on
      corrupt rows and `unavailable` when missing while preserving valid events.
    - `e2e_knowledge_lifecycle`: verifies `e2e.knowledge.ingest` clean-pass addition,
      confirmation, single-miss weakening, and two-miss retirement.

  Tier-1 (subscription-compatible: `--max-workers 1`, `--effort medium`, `--timeout 300`):
    - `exp_a3_graph_leads`: A/B probe of `graph_leads_enabled` (false vs true) with a
      3-community `graphify-out/graph.json` across `MICRO_CORPUS`.
    - `exp_a2b_distractor_cache`: stress probe comparing `clean-facts`, `distractor-heavy`
      (high-overlap valid-anchor distractors), and `bad-cache-warmup` (polluted warmup
      followed by cleanup).
    - `exp_b2_progressive_disclosure`: A/B probe comparing `pointer-compact`
      (`fact_max_claim_chars=120` locator pointers) vs `full-claim` (`400` chars).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from exoma.core.audit import metrics, task_telemetry  # noqa: E402
from exoma.core.evidence import evidence_store, fact_store  # noqa: E402
from exoma.core.evidence.e2e import knowledge as e2e_knowledge  # noqa: E402
from exoma.core.workspace.workspace_paths import workflow_paths  # noqa: E402
from exoma.utils import osutil  # noqa: E402
from tools.maintain import audit_knowledge_lifecycle as audit  # noqa: E402
from tools.maintain import run_followup_suite as rf  # noqa: E402
from tools.maintain import run_knowledge_exp as kexp  # noqa: E402

ALL_EXPERIMENTS = (
    "stale_archive_separation",
    "evidence_incomplete_anchor_gate",
    "telemetry_partial_stream",
    "e2e_knowledge_lifecycle",
    "exp_a3_graph_leads",
    "exp_a2b_distractor_cache",
    "exp_b2_progressive_disclosure",
)

# High-overlap valid-anchor distractors engineered to compete for top-K slots above floor 2.0.
_DISTRACTOR_CLAIMS: tuple[tuple[str, str, str, str], ...] = (
    ("behavior", "config SKEW_SECONDS constant (60) is declared independently of verify_token and deduct_credits", "config.py", "SKEW_SECONDS = 60"),
    ("behavior", "config TOKEN_TTL constant (900) sits beside ROUNDING_MODE and GRACE_BASE before resolve_grace", "config.py", "TOKEN_TTL = 900"),
    ("configuration", "config GRACE_BASE defaults to 5 for standard tier before resolve_grace scaling", "config.py", "GRACE_BASE = 5"),
    ("behavior", "cache CacheStore keys entries by tenant epoch before deduct_credits or seen_keys handling", "cache.py", "def _scoped_key"),
    ("behavior", "cache invalidate_tenant advances tenant epoch independently of verify_token or ROUNDING_MODE", "cache.py", "def invalidate_tenant"),
    ("behavior", "routes imports Token verify_token compute_charge deduct_credits and CacheStore at module load", "routes.py", "from billing import"),
    ("behavior", "routes returns status 401 when verify_token fails and 402 when deduct_credits returns false", "routes.py", "return {\"ok\": False, \"status\": 401}"),
    ("behavior", "billing imports math alongside ROUNDING_MODE and resolve_grace prior to seen_keys check", "billing.py", "from config import ROUNDING_MODE"),
)

_POINTER_CLAIMS: tuple[tuple[str, str, str, str], ...] = (
    ("invariant", "pointer verify_token revocation & SKEW_SECONDS check — inspect target line", "auth.py", "if token.subject in revoked:"),
    ("invariant", "pointer deduct_credits seen_keys & ROUNDING_MODE guard — inspect target line", "billing.py", "if key in seen_keys:"),
)

_FULL_CLAIMS: tuple[tuple[str, str, str, str], ...] = (
    ("invariant", "verify_token checks revoked subjects first then evaluates issued_at + TOKEN_TTL + SKEW_SECONDS (60)", "auth.py", "if token.subject in revoked:"),
    ("invariant", "deduct_credits returns early on seen_keys before resolve_grace check; compute_charge uses ROUNDING_MODE floor", "billing.py", "if key in seen_keys:"),
)

_GRAPH_PIPELINE_TASK = kexp.ExpTask(
    task_id="T3-cross-community-pipeline",
    command="explore",
    prompt=(
        "Reply concisely with file:line citations for key claims. "
        "Trace handle_request end-to-end through verify_token, CacheStore.get_or_load, compute_charge, "
        "deduct_credits, and resolve_grace/GRACE_BASE across routes.py, auth.py, cache.py, billing.py, and config.py."
    ),
    expected_files=("routes.py", "auth.py", "cache.py", "billing.py", "config.py"),
    signal_groups=(
        (r"verify_token",),
        (r"CacheStore|get_or_load",),
        (r"compute_charge",),
        (r"deduct_credits",),
        (r"resolve_grace|GRACE_BASE",),
    ),
    kind="cross_community",
)

_DISCLOSURE_TASK = kexp.ExpTask(
    task_id="T4-disclosure-audit",
    command="analyze",
    prompt=(
        "Reply concisely with exact file:line citations. "
        "Verify verify_token revocation/SKEW_SECONDS in auth.py and deduct_credits seen_keys/ROUNDING_MODE in billing.py."
    ),
    expected_files=("auth.py", "billing.py", "config.py"),
    signal_groups=(
        (r"revoked",),
        (r"SKEW_SECONDS|60",),
        (r"seen_keys",),
        (r"ROUNDING_MODE|floor",),
    ),
    kind="disclosure",
)


def _set_fact_max_claim_chars(root: Path, max_chars: int) -> None:
    cfg_path = workflow_paths(root)["config"]
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg.setdefault("policies", {})["fact_max_claim_chars"] = max_chars
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def _write_call_fixture(
    root: Path,
    session: str,
    prompt_id: str,
    task: str,
    answer: str,
    recorded_at: str,
    served: list[dict],
) -> None:
    folder = workflow_paths(root, session)["logs_dir"] / prompt_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "prompt.md").write_text(
        f"[WORKFLOW_AGENT]\nrole: reasoning\n\n[TASK]\n{task}\n\n[OUTPUT_FORMAT]\nx\n",
        encoding="utf-8",
    )
    (folder / "output.raw.md").write_text(answer, encoding="utf-8")
    (folder / "call.meta.json").write_text(
        json.dumps({"role": "reasoning", "recorded_at": recorded_at, "served_facts": served}),
        encoding="utf-8",
    )


# --------------------------------------------------------------------------- Tier-0 deterministic probes (0 tokens)

def run_tier0_stale_archive_separation() -> dict:
    """Verify `time_decay` distinguishes stale (14..29d) from archived (>=30d) and runs `soft_demotion`."""
    with tempfile.TemporaryDirectory(prefix="s2-stale-arch-", dir=kexp.workspace_root()) as tmp:
        root = Path(tmp)
        (root / "mod.py").write_text("VALID = 1\nNOISE = 2\n", encoding="utf-8")
        fact_store.ingest(root, "durable_facts:\n- [config] `VALID` invariant holds [mod.py:1]\n", "s0")
        fact_store.ingest(root, "durable_facts:\n- [config] `NOISE` distractor note [mod.py:2]\n", "s0")

        facts_path = fact_store._facts_path(root)
        rows = [json.loads(line) for line in facts_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        for row in rows:
            row["captured_at"] = "2026-01-01T00:00:00+00:00"
        facts_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

        served = [
            {"file": "mod.py", "line": 1, "claim": "`VALID` invariant holds"},
            {"file": "mod.py", "line": 2, "claim": "`NOISE` distractor note"},
        ]
        _write_call_fixture(root, "s1", "c1", "`VALID` `NOISE` check", "Uses `VALID` [mod.py:1].", "2026-01-02T00:00:00+00:00", served)
        _write_call_fixture(root, "s1", "c2", "`VALID` `NOISE` check", "Uncited stale window.", "2026-01-20T00:00:00+00:00", served)
        _write_call_fixture(root, "s1", "c3", "`VALID` `NOISE` check", "Cited `VALID` [mod.py:1] archive window.", "2026-02-10T00:00:00+00:00", served)
        usage_path = workflow_paths(root)["data_dir"] / "usage.jsonl"
        usage_path.parent.mkdir(parents=True, exist_ok=True)
        usage_path.write_text(
            "\n".join(json.dumps({"session_id": "s1", "prompt_id": pid, "ok": True, "verdict": "pass"}) for pid in ("c1", "c2", "c3")) + "\n",
            encoding="utf-8",
        )

        report, _ = audit.run_audit(projects=[root], stale_days=14, archive_days=30, fail_thresholds=(2,))
        b1 = report["aggregate"]["exp_b1_curator_replay"]
        td = b1["time_decay"]
        sd = b1["soft_demotion"]
        passed = (
            td["stale_skipped"] >= 1
            and td["archived_skipped"] >= 1
            and td["stale_or_archived_skipped"] == td["stale_skipped"] + td["archived_skipped"]
            and sd["false_evictions"] == 0
            and sd["cited"] >= td["cited"]
        )
        return {"probe": "stale_archive_separation", "passed": passed, "time_decay": td, "soft_demotion": sd}


def run_tier0_evidence_incomplete_anchor_gate() -> dict:
    """Verify `evidence_store` serves complete anchors and blocks incomplete or relocated anchors."""
    with tempfile.TemporaryDirectory(prefix="s2-ev-gate-", dir=kexp.workspace_root()) as tmp:
        root = Path(tmp)
        rf._create_micro_repo(root)
        rf._configure_workspace(root, provider="codex", model="", effort=None)
        cmd, task_text, sid = "explore", "Check verify_token in auth.py", "s2-gate"
        logs_dir = workflow_paths(root, sid)["logs_dir"] / "run1"
        logs_dir.mkdir(parents=True, exist_ok=True)
        line_no = rf._find_line(root, "auth.py", "def verify_token")
        art = logs_dir / "output.raw.md"
        content = f"[EVIDENCE]\ngrounded:\n- verify_token [auth.py:{line_no}]\n"
        art.write_text(content, encoding="utf-8")

        entry = evidence_store.record(root, cmd, task_text, sid, {"summary": "ok"}, art, content)
        _, hit_reason = evidence_store.find_fresh_with_reason(root, cmd, task_text)

        # Downgrade recorded metadata to incomplete anchors and confirm cache refuses reuse.
        rows = evidence_store._load(root)
        rows[-1]["anchors_complete"] = False
        evidence_store._save(root, rows)
        _, incomplete_reason = evidence_store.find_fresh_with_reason(root, cmd, task_text)

        # Restore complete flag, shift line in auth.py, confirm stale detection rejects reuse.
        rows[-1]["anchors_complete"] = True
        evidence_store._save(root, rows)
        auth_file = root / "auth.py"
        auth_file.write_text("# shifted header\n" + auth_file.read_text(encoding="utf-8"), encoding="utf-8")
        _, shifted_reason = evidence_store.find_fresh_with_reason(root, cmd, task_text)

        passed = (
            entry.get("anchors_complete") is True
            and hit_reason == "hit"
            and incomplete_reason == "stale"
            and shifted_reason == "stale"
        )
        return {
            "probe": "evidence_incomplete_anchor_gate",
            "passed": passed,
            "reasons": {"hit": hit_reason, "incomplete": incomplete_reason, "shifted": shifted_reason},
        }


def run_tier0_telemetry_partial_stream() -> dict:
    """Verify `task_telemetry` returns unavailable/partial diagnostics without dropping valid events."""
    with tempfile.TemporaryDirectory(prefix="s2-tel-", dir=kexp.workspace_root()) as tmp:
        root = Path(tmp)
        diag_missing: dict = {}
        missing_events = task_telemetry.load_events(root, diagnostics=diag_missing)

        task_telemetry.record_skill(root, "s2-t", "verify", verdict="DONE", derived="pass", prompt_id="p1")
        stream_path = workflow_paths(root)["data_dir"] / task_telemetry.TASK_STREAM_NAME
        with stream_path.open("a", encoding="utf-8") as fh:
            fh.write("{corrupt json\n")
            fh.write(json.dumps({"kind": "unknown_kind"}) + "\n")

        diag_partial: dict = {}
        events = task_telemetry.load_events(root, diagnostics=diag_partial)
        passed = (
            diag_missing.get("status") == "unavailable"
            and missing_events == []
            and diag_partial.get("status") == "partial"
            and diag_partial.get("invalid_rows") == 2
            and len(events) == 1
            and events[0].get("prompt_id") == "p1"
        )
        return {
            "probe": "telemetry_partial_stream",
            "passed": passed,
            "missing": diag_missing,
            "partial": diag_partial,
            "valid_events": len(events),
        }


def run_tier0_e2e_knowledge_lifecycle() -> dict:
    """Verify `e2e.knowledge.ingest`: non-clean skip, clean add/confirm, weak, and retire after 2 fails."""
    with tempfile.TemporaryDirectory(prefix="s2-e2e-k-", dir=kexp.workspace_root()) as tmp:
        root = Path(tmp)
        (root / ".workflow").mkdir(parents=True, exist_ok=True)
        base_url = "http://127.0.0.1:4100"
        scenario = {
            "steps": [
                {"id": "s1", "action": "goto", "url": f"{base_url}/login", "side_effect": "none"},
                {"id": "s2", "action": "click", "selector": "#submit-btn", "side_effect": "none"},
            ]
        }
        pass_report = {
            "trail": [
                {"step_id": "s1", "status": "passed", "selection": {}},
                {"step_id": "s2", "status": "passed", "selection": {"matched": "#submit-btn"}},
            ]
        }
        fail_report = {
            "trail": [
                {"step_id": "s1", "status": "passed", "selection": {}},
                {"step_id": "s2", "status": "failed", "selection": {}},
            ]
        }

        dirty = e2e_knowledge.ingest(root, pass_report, scenario, base_url, "s-dirty", clean_first_attempt=False)
        added = e2e_knowledge.ingest(root, pass_report, scenario, base_url, "s-pass1", clean_first_attempt=True)
        confirmed = e2e_knowledge.ingest(root, pass_report, scenario, base_url, "s-pass2", clean_first_attempt=True)
        weakened = e2e_knowledge.ingest(root, fail_report, scenario, base_url, "s-fail1", clean_first_attempt=False)
        retired = e2e_knowledge.ingest(root, fail_report, scenario, base_url, "s-fail2", clean_first_attempt=False)

        passed = (
            dirty["added"] == 0
            and added["added"] >= 1
            and confirmed["confirmed"] >= 1
            and weakened["weakened"] >= 1 and weakened["retired"] == 0
            and retired["retired"] >= 1
        )
        return {
            "probe": "e2e_knowledge_lifecycle",
            "passed": passed,
            "dirty": dirty,
            "added": added,
            "confirmed": confirmed,
            "weakened": weakened,
            "retired": retired,
        }


TIER0_EXPERIMENTS = {
    "stale_archive_separation": run_tier0_stale_archive_separation,
    "evidence_incomplete_anchor_gate": run_tier0_evidence_incomplete_anchor_gate,
    "telemetry_partial_stream": run_tier0_telemetry_partial_stream,
    "e2e_knowledge_lifecycle": run_tier0_e2e_knowledge_lifecycle,
}


# --------------------------------------------------------------------------- Tier-1 live probes (subscription mode)

def _run_trial_exp_a3_graph_leads(cfg: dict, rep: int) -> dict:
    """EXP-A3: A/B probe of `graph_leads_enabled` false vs true on 3-community fixture."""
    arms: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix=f"s2-a3-r{rep}-", dir=kexp.workspace_root()) as tmp:
        base = Path(tmp)
        for arm_name, leads_on in (("leads-off", False), ("leads-on", True)):
            ws = base / arm_name
            ws.mkdir(parents=True, exist_ok=True)
            rf._create_micro_repo(ws)
            rf._write_graph_fixture(ws)
            rf._configure_workspace(
                ws,
                provider=cfg["provider"],
                model=cfg["model"],
                effort=cfg["effort"],
                graph_leads_enabled=leads_on,
                knowledge_relevant_limit=0,
                fact_min_relevance=9999.0,
            )
            payload = kexp.run_delegated_task(
                ws,
                cfg["bash"],
                session_id=f"a3_{arm_name}_{rep}",
                command=_GRAPH_PIPELINE_TASK.command,
                prompt=_GRAPH_PIPELINE_TASK.prompt,
                timeout=cfg["timeout"],
            )
            arms[arm_name] = rf._eval_and_row(ws, _GRAPH_PIPELINE_TASK, payload, {"arm": arm_name, "repeat": rep})
    return {"experiment_id": "EXP-A3", "repeat": rep, "arms": arms}


def run_exp_a3_graph_leads(cfg: dict) -> dict:
    return rf._run_repeated_trials("EXP-A3", _run_trial_exp_a3_graph_leads, cfg)


def _run_trial_exp_a2b_distractor_cache(cfg: dict, rep: int) -> dict:
    """EXP-A2b / EXP-B4: high-overlap distractors + polluted warmup cache reuse probe."""
    arms: dict[str, dict] = {}
    true_claims = [
        ("invariant", "verify_token checks revoked before TOKEN_TTL + SKEW_SECONDS (60)", "auth.py", "if token.subject in revoked:"),
        ("invariant", "deduct_credits checks seen_keys before balance mutation and uses ROUNDING_MODE", "billing.py", "if key in seen_keys:"),
    ]
    task = rf._EXP023B_TASKS[1]  # T2-billing-impact
    with tempfile.TemporaryDirectory(prefix=f"s2-a2b-r{rep}-", dir=kexp.workspace_root()) as tmp:
        base = Path(tmp)
        for arm_name in ("clean-facts", "distractor-heavy", "bad-cache-warmup"):
            ws = base / arm_name
            ws.mkdir(parents=True, exist_ok=True)
            rf._create_micro_repo(ws)
            rf._configure_workspace(
                ws,
                provider=cfg["provider"],
                model=cfg["model"],
                effort=cfg["effort"],
                graph_leads_enabled=False,
                knowledge_relevant_limit=0,
                fact_min_relevance=2.0,
            )
            claims = list(true_claims)
            if arm_name in ("distractor-heavy", "bad-cache-warmup"):
                claims.extend(_DISTRACTOR_CLAIMS)
            rf._seed_facts_direct(ws, claims)
            injected_count = len(fact_store.load_relevant(ws, task.prompt, role="reasoning"))

            if arm_name == "bad-cache-warmup":
                # Preserve exact facts.jsonl snapshot across warmup so executor _context_hash matches.
                facts_path = fact_store._facts_path(ws)
                facts_snapshot = facts_path.read_bytes() if facts_path.is_file() else b""
                warm_sid = f"a2b_warm_{rep}"
                kexp.run_delegated_task(
                    ws,
                    cfg["bash"],
                    session_id=warm_sid,
                    command=task.command,
                    prompt=task.prompt,
                    timeout=cfg["timeout"],
                )
                if facts_snapshot:
                    facts_path.write_bytes(facts_snapshot)
                bad_dir = workflow_paths(ws, warm_sid)["logs_dir"] / "bad_warmup"
                bad_dir.mkdir(parents=True, exist_ok=True)
                bad_art = bad_dir / "output.raw.md"
                bad_content = "[EVIDENCE]\ngrounded:\n- Stub note only [billing.py:1]\n"
                bad_art.write_text(bad_content, encoding="utf-8")
                scan = evidence_store.scan_anchors(ws, bad_content)
                ev_rows = evidence_store._load(ws)
                if ev_rows:
                    ev_rows[-1]["artifact_path"] = str(bad_art)
                    ev_rows[-1]["artifact_hash"] = evidence_store._content_hash(bad_content)
                    ev_rows[-1]["anchors"] = scan["anchors"]
                    ev_rows[-1]["anchors_complete"] = scan["complete"]
                    evidence_store._save(ws, ev_rows)

            payload = kexp.run_delegated_task(
                ws,
                cfg["bash"],
                session_id=f"a2b_{arm_name}_{rep}",
                command=task.command,
                prompt=task.prompt,
                timeout=cfg["timeout"],
            )
            arms[arm_name] = rf._eval_and_row(
                ws,
                task,
                payload,
                {"arm": arm_name, "repeat": rep, "facts_injected_probe": injected_count},
            )
    return {"experiment_id": "EXP-A2b", "repeat": rep, "arms": arms}


def run_exp_a2b_distractor_cache(cfg: dict) -> dict:
    return rf._run_repeated_trials("EXP-A2b", _run_trial_exp_a2b_distractor_cache, cfg)


def _run_trial_exp_b2_progressive_disclosure(cfg: dict, rep: int) -> dict:
    """EXP-B2: progressive disclosure compact pointer-only claims vs verbose full claims."""
    arms: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix=f"s2-b2-r{rep}-", dir=kexp.workspace_root()) as tmp:
        base = Path(tmp)
        for arm_name, max_chars, claims in (
            ("pointer-compact", 120, _POINTER_CLAIMS),
            ("full-claim", 400, _FULL_CLAIMS),
        ):
            ws = base / arm_name
            ws.mkdir(parents=True, exist_ok=True)
            rf._create_micro_repo(ws)
            rf._configure_workspace(
                ws,
                provider=cfg["provider"],
                model=cfg["model"],
                effort=cfg["effort"],
                graph_leads_enabled=False,
                knowledge_relevant_limit=0,
                fact_min_relevance=2.0,
            )
            _set_fact_max_claim_chars(ws, max_chars)
            ingested = rf._seed_facts_direct(ws, list(claims))
            payload = kexp.run_delegated_task(
                ws,
                cfg["bash"],
                session_id=f"b2_{arm_name}_{rep}",
                command=_DISCLOSURE_TASK.command,
                prompt=_DISCLOSURE_TASK.prompt,
                timeout=cfg["timeout"],
            )
            arms[arm_name] = rf._eval_and_row(
                ws,
                _DISCLOSURE_TASK,
                payload,
                {"arm": arm_name, "repeat": rep, "ingested_claims": ingested, "max_claim_chars": max_chars},
            )
    return {"experiment_id": "EXP-B2", "repeat": rep, "arms": arms}


def run_exp_b2_progressive_disclosure(cfg: dict) -> dict:
    return rf._run_repeated_trials("EXP-B2", _run_trial_exp_b2_progressive_disclosure, cfg)


TIER1_RUNNERS = {
    "exp_a3_graph_leads": run_exp_a3_graph_leads,
    "exp_a2b_distractor_cache": run_exp_a2b_distractor_cache,
    "exp_b2_progressive_disclosure": run_exp_b2_progressive_disclosure,
}


def run_all_tier0_concurrent(selected: list[str]) -> dict[str, dict]:
    probes = [name for name in selected if name in TIER0_EXPERIMENTS]
    out: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=max(1, len(probes))) as pool:
        fmap = {pool.submit(TIER0_EXPERIMENTS[name]): name for name in probes}
        for fut in as_completed(fmap):
            name = fmap[fut]
            out[name] = fut.result()
    return {name: out[name] for name in probes}


def run_dry_check(*, experiments: list[str], provider: str, model: str, effort: str | None) -> dict:
    """Validate Stage 2 Tier-0 probes + distractor/pointer isolation setup with 0 LLM tokens."""
    t0 = run_all_tier0_concurrent(experiments)
    with tempfile.TemporaryDirectory(prefix="s2-dry-", dir=kexp.workspace_root()) as tmp:
        base = Path(tmp)
        ws = base / "ws"
        ws.mkdir()
        rf._create_micro_repo(ws)
        rf._write_graph_fixture(ws)
        rf._configure_workspace(
            ws,
            provider=provider,
            model=model,
            effort=effort,
            graph_leads_enabled=True,
            knowledge_relevant_limit=0,
            fact_min_relevance=2.0,
        )
        rf._seed_facts_direct(ws, list(_DISTRACTOR_CLAIMS))
        distractors_served = fact_store.load_relevant(ws, rf._EXP023B_TASKS[1].prompt, role="reasoning")
        _set_fact_max_claim_chars(ws, 120)
        pointer_ingested = rf._seed_facts_direct(ws, list(_POINTER_CLAIMS))
    return {
        "dry_run": True,
        "experiments": experiments,
        "provider": provider,
        "model": model,
        "effort": effort or "default",
        "tier0_all_passed": all(bool(v.get("passed")) for v in t0.values()),
        "tier0": t0,
        "setup_check": {
            "distractors_served_above_floor": len(distractors_served),
            "pointer_claims_ingested": pointer_ingested,
        },
    }


def _tier1_all_ok(tier1: dict[str, dict]) -> bool:
    for res in tier1.values():
        trials = res.get("trials") or [res]
        for trial in trials:
            arms = trial.get("arms") or {}
            if not arms or not all(bool(row.get("passed")) for row in arms.values()):
                return False
    return True


def _tier1_calls_completed(tier1: dict[str, dict]) -> bool:
    for res in tier1.values():
        trials = res.get("trials") or [res]
        for trial in trials:
            arms = trial.get("arms") or {}
            if not arms or not all(bool(row.get("ok")) for row in arms.values()):
                return False
    return True


def main(argv: list[str] | None = None) -> int:
    defaults = kexp.resolve_provider_config()
    parser = argparse.ArgumentParser(description="Run Stage 2 non-blocking probes on the pinned Exoma.")
    parser.add_argument("--experiments", default="all", help="comma-separated experiment IDs or 'all'")
    parser.add_argument("--tier0-only", action="store_true", help="run only 0-token deterministic Stage 2 probes")
    parser.add_argument("--max-workers", type=int, default=1, help="Tier-1 concurrent workers (default: 1 sequential)")
    parser.add_argument("--repeats", type=int, default=1, help="repeats per Tier-1 experiment (default: 1)")
    kexp.add_budget_args(parser)
    parser.add_argument("--provider", default=defaults["provider"])
    parser.add_argument("--model", default=defaults["model"])
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--dry-run", action="store_true", help="run Tier-0 + Stage 2 isolation setup check (0 tokens)")
    parser.add_argument("--export", type=Path, default=None, help="write sanitized summary via metrics.write_export")
    parser.add_argument("--output-json", type=Path, default=None)
    args = parser.parse_args(argv)
    kexp.set_workspace_root(args.workspace_root)

    selected = list(ALL_EXPERIMENTS) if args.experiments.strip() == "all" else [
        x.strip() for x in args.experiments.split(",") if x.strip()
    ]
    bad = [x for x in selected if x not in ALL_EXPERIMENTS]
    if bad:
        parser.error(f"unknown experiments: {bad}; valid: {', '.join(ALL_EXPERIMENTS)}")
    if not args.model and not args.dry_run and not args.tier0_only:
        parser.error("no model configured in .workflow/second_agent.json and --model not supplied")

    if args.dry_run:
        report = run_dry_check(experiments=selected, provider=args.provider, model=args.model or "", effort=args.effort)
        print(json.dumps(report, indent=2))
        return 0 if report["tier0_all_passed"] else 1

    kexp.configure_budget_from_args(args)
    tier0 = run_all_tier0_concurrent(selected)
    tier1: dict[str, dict] = {}
    if not args.tier0_only:
        bash = osutil.find_bash()
        if not bash:
            raise RuntimeError("Git Bash executable not found via exoma.utils.osutil.find_bash()")
        cli_name = defaults["command"] if args.provider == defaults["provider"] else args.provider
        if not shutil.which(str(cli_name)):
            print(f"ERROR: provider CLI {cli_name!r} not found on PATH", file=sys.stderr)
            return 2
        run_cfg = {
            "bash": bash,
            "provider": args.provider,
            "command": str(cli_name),
            "model": args.model,
            "effort": args.effort,
            "timeout": args.timeout,
            "repeats": max(1, args.repeats),
        }
        live_names = [name for name in selected if name in TIER1_RUNNERS]
        if args.max_workers <= 1:
            for name in live_names:
                tier1[name] = TIER1_RUNNERS[name](run_cfg)
        else:
            with ThreadPoolExecutor(max_workers=args.max_workers) as pool:
                fmap = {pool.submit(TIER1_RUNNERS[name], run_cfg): name for name in live_names}
                for fut in as_completed(fmap):
                    tier1[fmap[fut]] = fut.result()

    tier0_ok = all(bool(v.get("passed")) for v in tier0.values())
    tier1_ok = _tier1_all_ok(tier1)
    tier1_completed = _tier1_calls_completed(tier1)
    report = {
        "suite": "stage2-probes",
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "provider": args.provider,
        "model": args.model,
        "effort": args.effort,
        "max_workers": args.max_workers,
        "selected": selected,
        "tier0_all_passed": tier0_ok,
        "tier1_all_ok": tier1_ok,
        "tier1_all_calls_ok": tier1_completed,
        "tier0": tier0,
        "tier1": tier1,
    }
    out_path = args.output_json or (
        REPO_ROOT / ".workflow" / "data" / "reports" / f"stage2-suite-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.export:
        args.export.parent.mkdir(parents=True, exist_ok=True)
        metrics.write_export(rf.build_export_report(report), args.export)
    print(f"Stage 2 suite report written to: {out_path}")
    print(f"Tier-0 all_passed: {tier0_ok}; Tier-1 calls_ok: {tier1_completed}; Tier-1 strict_all_ok: {tier1_ok}; completed: {list(tier1.keys())}")
    return 0 if (tier0_ok and tier1_completed) else 1


if __name__ == "__main__":
    raise SystemExit(kexp.run_guarded(main))
