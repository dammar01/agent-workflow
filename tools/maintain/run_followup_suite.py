#!/usr/bin/env python3
"""Lean, subscription-compatible follow-up experiment suite (7 focus areas).

Separates 0-token deterministic probes (Tier-0, run concurrently) from minimal
micro-corpus subscription calls (Tier-1, configurable worker pool defaulting to
sequential `--max-workers 1` at `effort=medium`).

Focus areas:
  1. exp023b_independent      5-arm factorial isolation (baseline, facts, evidence, knowledge, full)
  2. evidence_reuse           Controlled hit / no_prior / context_changed / stale_line_shift / stale_content_edit
  3. knowledge_applicability  Freshness & applicability across cosmetic/relocated/adjacent_drift/broken mutations
  4. experience_transfer      Pre-StateM baseline (reuse, rejection, adaptation, correction)
  5. evidence_provenance      Observation independence & anti-self-reinforcing recurrence check
  6. verification_continuity  0-token EXP-022b extension (delegates to verify_continuity_probe)
  7. decomposition_scaling    N=1 (direct) vs N=2 (serial Exoma) vs N+K*fanout (multi-community leads)

Usage:
  uv run python tools/maintain/run_followup_suite.py --dry-run
  uv run python tools/maintain/run_followup_suite.py --tier0-only
  uv run python tools/maintain/run_followup_suite.py --experiments all --effort medium --max-workers 1
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import re
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from exoma.adapters.contract.registry import resolve_adapter  # noqa: E402
from exoma.adapters.shared.usage import normalize_usage  # noqa: E402
from exoma.core.audit import metrics  # noqa: E402
from exoma.core.evidence import evidence_store, fact_store  # noqa: E402
from exoma.core.knowledge import retrieve as knowledge_retrieve  # noqa: E402
from exoma.core.knowledge import store as knowledge_store  # noqa: E402
from exoma.core.knowledge import verify as knowledge_verify  # noqa: E402
from exoma.core.workspace.workspace_paths import workflow_paths  # noqa: E402
from exoma.utils import git as exoma_git  # noqa: E402
from exoma.utils import osutil  # noqa: E402
from tools.maintain import run_knowledge_exp as kexp  # noqa: E402
from tools.maintain import verify_continuity_probe  # noqa: E402

ALL_EXPERIMENTS = (
    "exp023b_independent",
    "evidence_reuse",
    "knowledge_applicability",
    "experience_transfer",
    "evidence_provenance",
    "verification_continuity",
    "decomposition_scaling",
)

MICRO_CORPUS: dict[str, str] = {
    "config.py": (
        '"""Quota, token skew, and rounding settings."""\n\n'
        "TOKEN_TTL = 900\n"
        "SKEW_SECONDS = 60\n"
        'ROUNDING_MODE = "floor"\n'
        "GRACE_BASE = 5\n\n\n"
        "def resolve_grace(tier: str) -> int:\n"
        '    if tier == "enterprise":\n'
        "        return GRACE_BASE * 4\n"
        '    if tier == "pro":\n'
        "        return GRACE_BASE * 2\n"
        "    return GRACE_BASE\n"
    ),
    "auth.py": (
        '"""Session token check: revocation before expiry + skew."""\n\n'
        "from dataclasses import dataclass\n"
        "from config import SKEW_SECONDS, TOKEN_TTL\n\n\n"
        "@dataclass(frozen=True)\n"
        "class Token:\n"
        "    subject: str\n"
        "    tenant_id: str\n"
        "    issued_at: int\n\n\n"
        "def verify_token(token: Token, now: int, revoked: set[str]) -> bool:\n"
        "    if token.subject in revoked:\n"
        "        return False\n"
        "    return now <= token.issued_at + TOKEN_TTL + SKEW_SECONDS\n"
    ),
    "billing.py": (
        '"""Idempotent charge calculation and credit deduction."""\n\n'
        "import math\n"
        "from config import ROUNDING_MODE, resolve_grace\n\n\n"
        "def compute_charge(units: float, unit_price: float) -> int:\n"
        "    raw = units * unit_price\n"
        '    return math.floor(raw) if ROUNDING_MODE == "floor" else math.ceil(raw)\n\n\n'
        "def deduct_credits(\n"
        "    balances: dict[str, int], seen_keys: set[str], tenant_id: str, tier: str, key: str, cents: int\n"
        ") -> bool:\n"
        "    if key in seen_keys:\n"
        "        return True\n"
        "    if balances.get(tenant_id, 0) + resolve_grace(tier) < cents:\n"
        "        return False\n"
        "    balances[tenant_id] = balances.get(tenant_id, 0) - cents\n"
        "    seen_keys.add(key)\n"
        "    return True\n"
    ),
    "cache.py": (
        '"""Tenant-scoped cache with O(1) epoch invalidation."""\n\n'
        "class CacheStore:\n"
        "    def __init__(self) -> None:\n"
        "        self._entries: dict[str, tuple[int, str]] = {}\n"
        "        self._tenant_epoch: dict[str, int] = {}\n\n"
        "    def _scoped_key(self, tenant_id: str, key: str) -> str:\n"
        '        return f"{tenant_id}:{self._tenant_epoch.get(tenant_id, 0)}:{key}"\n\n'
        "    def get_or_load(self, tenant_id: str, key: str, now: int, ttl: int, loader) -> str:\n"
        "        scoped = self._scoped_key(tenant_id, key)\n"
        "        hit = self._entries.get(scoped)\n"
        "        if hit is not None and now <= hit[0]:\n"
        "            return hit[1]\n"
        "        val = loader()\n"
        "        self._entries[scoped] = (now + ttl, val)\n"
        "        return val\n\n"
        "    def invalidate_tenant(self, tenant_id: str) -> int:\n"
        "        nxt = self._tenant_epoch.get(tenant_id, 0) + 1\n"
        "        self._tenant_epoch[tenant_id] = nxt\n"
        "        return nxt\n"
    ),
    "routes.py": (
        '"""Pipeline: auth -> cache -> billing."""\n\n'
        "from auth import Token, verify_token\n"
        "from billing import compute_charge, deduct_credits\n"
        "from cache import CacheStore\n\n\n"
        "def handle_request(\n"
        "    token: Token, now: int, revoked: set[str], cache: CacheStore,\n"
        "    balances: dict[str, int], seen_keys: set[str], tier: str, key: str, units: float,\n"
        ") -> dict:\n"
        "    if not verify_token(token, now, revoked):\n"
        '        return {"ok": False, "status": 401}\n'
        '    payload = cache.get_or_load(token.tenant_id, "profile", now, 30, lambda: token.subject)\n'
        "    cents = compute_charge(units, 2.5)\n"
        "    if not deduct_credits(balances, seen_keys, token.tenant_id, tier, key, cents):\n"
        '        return {"ok": False, "status": 402}\n'
        '    return {"ok": True, "status": 200, "payload": payload, "cents": cents}\n'
    ),
}

_EXP023B_TASKS: tuple[kexp.ExpTask, ...] = (
    kexp.ExpTask(
        task_id="T1-auth-flow",
        command="explore",
        prompt=(
            "Reply concisely with file:line citations only for key claims. "
            "Map auth.py and routes.py: revocation order, SKEW_SECONDS, and pipeline call order."
        ),
        expected_files=("auth.py", "routes.py"),
        signal_groups=((r"revoked",), (r"SKEW_SECONDS|60",), (r"verify_token",), (r"deduct_credits|compute_charge|billing",)),
        kind="near_repeat",
    ),
    kexp.ExpTask(
        task_id="T2-billing-impact",
        command="analyze",
        prompt=(
            "Reply concisely with file:line citations. "
            "Explain what breaks if seen_keys check in billing.py moves after balance deduction, ROUNDING_MODE changes, or resolve_grace tier grace changes."
        ),
        expected_files=("billing.py", "config.py"),
        signal_groups=((r"seen_keys|idempoten",), (r"ROUNDING_MODE|floor|ceil",), (r"resolve_grace|GRACE_BASE",)),
        kind="impact",
    ),
)


def _find_line(repo: Path, rel: str, needle: str) -> int:
    for idx, line in enumerate((repo / rel).read_text(encoding="utf-8").splitlines(), 1):
        if needle in line:
            return idx
    raise ValueError(f"needle {needle!r} not found in {rel}")


def _code_source(repo: Path, rel: str, needle: str, end_offset: int = 2) -> dict:
    start = _find_line(repo, rel, needle)
    anchor = fact_store._anchor_hash(repo, rel, start)
    if not anchor:
        raise RuntimeError(f"failed anchor hash for {rel}:{start}")
    blob = kexp._git(repo, "hash-object", rel)
    return {
        "type": "code",
        "path": rel,
        "lines": {"start": start, "end": start + end_offset},
        "anchor_hash": anchor,
        "blob_oid": blob,
    }


def _create_micro_repo(root: Path, extra_files: dict[str, str] | None = None) -> str:
    files = {**MICRO_CORPUS, **(extra_files or {})}
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    kexp._git(root, "init", "-b", "main")
    kexp._git(root, "config", "user.name", "followup-exp")
    kexp._git(root, "config", "user.email", "followup@local.invalid")
    kexp._git(root, "add", "-A")
    kexp._git(root, "commit", "-q", "-m", "init micro corpus")
    return kexp._git(root, "rev-parse", "HEAD")


def _configure_workspace(
    root: Path,
    *,
    provider: str,
    model: str,
    effort: str | None,
    graph_leads_enabled: bool = False,
    knowledge_relevant_limit: int = 0,
    fact_min_relevance: float = 2.0,
    subagent_fanout_enabled: bool = False,
) -> None:
    """Init Exoma and write exact isolation policies (`fact_min_relevance=9999.0` disables fact injection)."""
    kexp._configure_exoma_workspace(
        root,
        arm="full-knowledge" if knowledge_relevant_limit > 0 else "baseline",
        provider=provider,
        model=model,
        effort=effort,
    )
    cfg_path = workflow_paths(root)["config"]
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    pol = cfg.setdefault("policies", {})
    pol["graph_leads_enabled"] = graph_leads_enabled
    pol["knowledge_relevant_limit"] = knowledge_relevant_limit
    pol["fact_min_relevance"] = fact_min_relevance
    pol["subagent_fanout_enabled"] = subagent_fanout_enabled
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def _seed_micro_knowledge(repo: Path, head_sha: str) -> list[dict]:
    docs = [
        {
            "schema_version": 1,
            "id": "auth-pipeline-invariants",
            "title": "Auth revocation and request pipeline order",
            "summary": "verify_token checks revoked before TTL+SKEW_SECONDS(60); handle_request runs auth -> cache -> deduct_credits.",
            "production": {"ref": "main", "verified_commit": head_sha},
            "anchors": {"paths": ["auth.py", "routes.py", "config.py"]},
            "claims": [
                {
                    "id": "c1",
                    "type": "invariant",
                    "statement": "verify_token rejects revoked subjects before evaluating TOKEN_TTL + SKEW_SECONDS (60).",
                    "sources": [_code_source(repo, "auth.py", "def verify_token", 3)],
                },
                {
                    "id": "c2",
                    "type": "behavior",
                    "statement": "handle_request executes verify_token -> cache.get_or_load -> deduct_credits.",
                    "sources": [_code_source(repo, "routes.py", "if not verify_token", 5)],
                },
            ],
            "applicability": {"excluded_branches": []},
        },
        {
            "schema_version": 1,
            "id": "billing-rounding-idempotency",
            "title": "Billing idempotency and grace rounding",
            "summary": "deduct_credits checks seen_keys before balance mutation; compute_charge uses ROUNDING_MODE floor and resolve_grace.",
            "production": {"ref": "main", "verified_commit": head_sha},
            "anchors": {"paths": ["billing.py", "config.py"]},
            "claims": [
                {
                    "id": "c1",
                    "type": "invariant",
                    "statement": "deduct_credits returns early on seen_keys before resolve_grace check or mutating balances.",
                    "sources": [
                        _code_source(repo, "billing.py", "def deduct_credits", 6),
                        _code_source(repo, "config.py", "def resolve_grace", 4),
                    ],
                },
                {
                    "id": "c2",
                    "type": "configuration",
                    "statement": "compute_charge applies ROUNDING_MODE floor before deduct_credits.",
                    "sources": [_code_source(repo, "billing.py", "def compute_charge", 2)],
                },
            ],
            "applicability": {"excluded_branches": []},
        },
    ]
    for doc in docs:
        res = knowledge_store.write(repo, doc)
        if not res.get("ok"):
            raise RuntimeError(f"knowledge_store.write failed: {res}")
    kexp._git(repo, "add", "docs/project-knowledge")
    kexp._git(repo, "commit", "-q", "-m", "seed micro knowledge")
    return docs


def _seed_facts_direct(repo: Path, claims: list[tuple[str, str, str, str]], *, origin: str = fact_store.ORIGIN_DISCOVERED) -> int:
    """Seed grounded facts (`(category, text, file, needle)`) with explicit line anchors."""
    if origin == fact_store.ORIGIN_DISCOVERED:
        lines = ["[EVIDENCE]", "durable_facts:"]
        for cat, text, rel, needle in claims:
            line = _find_line(repo, rel, needle)
            lines.append(f"- [{cat}] {text} [{rel}:{line}]")
        return fact_store.ingest(repo, "\n".join(lines) + "\n", "seed_session")

    existing = fact_store._load_facts(repo)
    added = 0
    for cat, text, rel, needle in claims:
        line = _find_line(repo, rel, needle)
        anchor = fact_store._anchor_hash(repo, rel, line)
        if anchor is None:
            continue
        existing.append(
            {
                "claim": f"[{cat}] {text} [{rel}:{line}]",
                "category": cat,
                "file": rel,
                "line": line,
                "anchor_hash": anchor,
                "origin": origin,
                "captured_at": "2026-12-01T00:00:00+00:00",
                "session": "seed_user",
            }
        )
        added += 1
    fact_store._save_facts(repo, existing)
    return added


def _clear_store_files(repo: Path, *, facts: bool = False, evidence: bool = False) -> None:
    paths = workflow_paths(repo)
    if facts:
        paths["facts_store"].unlink(missing_ok=True)
    if evidence:
        paths["evidence_store"].unlink(missing_ok=True)


def _write_graph_fixture(repo: Path) -> None:
    """Create deterministic 3-community graphify-out/graph.json so leads.json triggers fan-out."""
    nodes = [
        {"id": "auth:verify_token", "label": "verify_token", "source_file": "auth.py", "community": 0},
        {"id": "routes:handle_request", "label": "handle_request", "source_file": "routes.py", "community": 0},
        {"id": "billing:deduct_credits", "label": "deduct_credits", "source_file": "billing.py", "community": 1},
        {"id": "config:resolve_grace", "label": "resolve_grace", "source_file": "config.py", "community": 1},
        {"id": "cache:CacheStore", "label": "CacheStore", "source_file": "cache.py", "community": 2},
    ]
    links = [
        {"source": "routes:handle_request", "target": "auth:verify_token", "confidence": "EXTRACTED"},
        {"source": "routes:handle_request", "target": "billing:deduct_credits", "confidence": "EXTRACTED"},
        {"source": "routes:handle_request", "target": "cache:CacheStore", "confidence": "EXTRACTED"},
        {"source": "billing:deduct_credits", "target": "config:resolve_grace", "confidence": "EXTRACTED"},
    ]
    out = repo / "graphify-out" / "graph.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"directed": True, "nodes": nodes, "links": links}, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------- Tier-0 deterministic probes (0 tokens)


def run_tier0_evidence_reuse_probe() -> dict:
    """0-token deterministic probe of evidence_store hit / no_prior / context_changed / stale_line_shift / stale_content_edit."""
    with tempfile.TemporaryDirectory(prefix="t0-ev-reuse-", dir=kexp.workspace_root()) as tmp:
        root = Path(tmp)
        _create_micro_repo(root)
        paths = workflow_paths(root, "s_ev")
        art = paths["logs_dir"] / "run1" / "output.raw.md"
        art.parent.mkdir(parents=True, exist_ok=True)
        line = _find_line(root, "auth.py", "def verify_token")
        content = f"[EVIDENCE]\n- verify_token checks revoked first [auth.py:{line}]\n"
        art.write_text(content, encoding="utf-8")

        ctx = {"facts": [], "knowledge": []}
        evidence_store.record(root, "explore", "map auth.py", "s_ev", {"summary": "ok"}, art, content, context=ctx)

        _, r_hit = evidence_store.find_fresh_with_reason(root, "explore", "map auth.py", context=ctx)
        _, r_no_prior_task = evidence_store.find_fresh_with_reason(root, "explore", "map auth.py v2", context=ctx)
        # Same task, different execution context: Exoma >= 1.4.0 names this miss
        # `context_changed` (task_hash match, query_hash miss), not `no_prior`.
        _, r_ctx_changed = evidence_store.find_fresh_with_reason(
            root, "explore", "map auth.py", context={"facts": ["injected"], "knowledge": []}
        )

        # Shift anchor line by prepending comment
        (root / "auth.py").write_text("# shifted\n" + (root / "auth.py").read_text(encoding="utf-8"), encoding="utf-8")
        _, r_stale_shift = evidence_store.find_fresh_with_reason(root, "explore", "map auth.py", context=ctx)

        # Restore line number but modify anchored line content
        lines = MICRO_CORPUS["auth.py"].splitlines()
        lines[line - 1] = lines[line - 1].replace("verify_token", "verify_token_changed")
        (root / "auth.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
        _, r_stale_edit = evidence_store.find_fresh_with_reason(root, "explore", "map auth.py", context=ctx)

        checks = {
            "hit": r_hit == "hit",
            "no_prior_task": r_no_prior_task == "no_prior",
            "context_changed": r_ctx_changed == "context_changed",
            "stale_line_shift": r_stale_shift == "stale",
            "stale_content_edit": r_stale_edit == "stale",
        }
        return {"passed": all(checks.values()), "outcomes": checks}


def run_tier0_knowledge_applicability_probe() -> dict:
    """0-token matrix checking knowledge.verify & retrieve across repository mutations."""
    mutations = {}
    with tempfile.TemporaryDirectory(prefix="t0-know-app-", dir=kexp.workspace_root()) as tmp:
        base = Path(tmp) / "base"
        base.mkdir()
        head_sha = _create_micro_repo(base)
        _seed_micro_knowledge(base, head_sha)

        def inspect(ws: Path, query: str) -> dict:
            loaded = knowledge_retrieve.load_relevant(ws, query, production_ref="main", limit=3)
            doc_info = loaded[0] if loaded else None
            return {
                "docs_returned": len(loaded),
                "applicability": doc_info["applicability"] if doc_info else None,
                "claim_statuses": [c["freshness"] for c in (doc_info["claims"] if doc_info else [])],
                "sources": [s for c in (doc_info["claims"] if doc_info else []) for s in c["sources"]],
            }

        # 1. Clean baseline
        mutations["clean"] = inspect(base, "verify_token SKEW_SECONDS")

        # 2. Relocated line (prepend comments in auth.py)
        reloc = Path(tmp) / "reloc"
        shutil.copytree(base, reloc)
        (reloc / "auth.py").write_text("# c1\n# c2\n" + (reloc / "auth.py").read_text(encoding="utf-8"), encoding="utf-8")
        mutations["relocated_line"] = inspect(reloc, "verify_token SKEW_SECONDS")

        # 3. Adjacent semantic drift: edit config.py SKEW_SECONDS without touching auth.py anchor line
        drift = Path(tmp) / "drift"
        shutil.copytree(base, drift)
        cfg_txt = (drift / "config.py").read_text(encoding="utf-8").replace("SKEW_SECONDS = 60", "SKEW_SECONDS = 0")
        (drift / "config.py").write_text(cfg_txt, encoding="utf-8")
        mutations["adjacent_semantic_drift"] = inspect(drift, "verify_token SKEW_SECONDS")

        # 4. Anchor broken (modify anchored verify_token def line)
        broken = Path(tmp) / "broken"
        shutil.copytree(base, broken)
        auth_txt = (broken / "auth.py").read_text(encoding="utf-8").replace("def verify_token(", "def check_tok(")
        (broken / "auth.py").write_text(auth_txt, encoding="utf-8")
        mutations["anchor_broken"] = inspect(broken, "verify_token SKEW_SECONDS")

        # 5. Branch exclusion
        excl = Path(tmp) / "excl"
        shutil.copytree(base, excl)
        kexp._git(excl, "checkout", "-q", "-b", "feat/rewrite-auth")
        doc = knowledge_store.load(excl, "auth-pipeline-invariants")["doc"]
        doc["applicability"] = {"excluded_branches": [{"pattern": "feat/.*", "reason": "auth rewrite"}]}
        knowledge_store.write(excl, doc)
        mutations["branch_excluded"] = inspect(excl, "verify_token SKEW_SECONDS")

    checks = {
        "clean_applicable": mutations["clean"]["applicability"] == "applicable" and mutations["clean"]["docs_returned"] == 1,
        "relocated_fresh_anchor": "fresh_anchor" in mutations["relocated_line"]["claim_statuses"],
        "adjacent_drift_false_fresh_detected": (
            mutations["adjacent_semantic_drift"]["docs_returned"] == 1
            and mutations["adjacent_semantic_drift"]["applicability"] == "needs_branch_verification"
        ),
        "broken_claim_dropped": len(mutations["anchor_broken"]["claim_statuses"]) == 1,
        "branch_excluded_dropped": mutations["branch_excluded"]["docs_returned"] == 0,
    }
    return {"passed": all(checks.values()), "checks": checks, "mutations": mutations}


def run_tier0_provenance_probe() -> dict:
    """0-token check that injected facts echoed in grounded cannot self-reinforce recurrence."""
    with tempfile.TemporaryDirectory(prefix="t0-prov-", dir=kexp.workspace_root()) as tmp:
        root = Path(tmp)
        _create_micro_repo(root)
        cfg_path = workflow_paths(root)["config"]
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps({"policies": {"fact_recurrence_threshold": 2}}), encoding="utf-8")

        line = _find_line(root, "auth.py", "if token.subject in revoked:")
        durable_md = f"[EVIDENCE]\ndurable_facts:\n- [invariant] verify_token rejects revoked subjects [auth.py:{line}]\n"
        echo_md = f"[EVIDENCE]\ngrounded:\n- verify_token rejects revoked subjects [auth.py:{line}]\n"

        added_initial = fact_store.ingest(root, durable_md, "s1")
        # Write archived logs for s2 & s3 echoing the already-stored claim in `grounded`.
        for sid in ("s2", "s3"):
            log_file = workflow_paths(root, sid)["logs_dir"] / "run1" / "output.raw.md"
            log_file.parent.mkdir(parents=True, exist_ok=True)
            log_file.write_text(echo_md, encoding="utf-8")
        added_echo_s2 = fact_store.ingest(root, echo_md, "s2")
        added_echo_s3 = fact_store.ingest(root, echo_md, "s3")
        stored = fact_store._load_facts(root)

        # Contrast: unstored grounded claim across 2 distinct sessions DOES recur and promote.
        skew_line = _find_line(root, "config.py", "SKEW_SECONDS = 60")
        fresh_md = f"[EVIDENCE]\ngrounded:\n- SKEW_SECONDS allows 60s tolerance [config.py:{skew_line}]\n"
        for sid in ("s4", "s5"):
            log_file = workflow_paths(root, sid)["logs_dir"] / "run1" / "output.raw.md"
            log_file.parent.mkdir(parents=True, exist_ok=True)
            log_file.write_text(fresh_md, encoding="utf-8")
        added_fresh = fact_store.ingest(root, fresh_md, "s6")

        checks = {
            "initial_durable_ingested": added_initial == 1,
            "echo_blocked_from_self_reinforcing": added_echo_s2 == 0 and added_echo_s3 == 0 and len(stored) == 1,
            "independent_multi_session_claim_promotes": added_fresh == 1,
        }
        return {"passed": all(checks.values()), "checks": checks}


TIER0_EXPERIMENTS = {
    "evidence_reuse": ("evidence_reuse_t0", run_tier0_evidence_reuse_probe),
    "knowledge_applicability": ("knowledge_applicability_t0", run_tier0_knowledge_applicability_probe),
    "evidence_provenance": ("evidence_provenance_t0", run_tier0_provenance_probe),
    "verification_continuity": ("verification_continuity_t0", verify_continuity_probe.run_local_extended_probes),
}


def run_all_tier0_concurrent(selected: list[str] | None = None) -> dict:
    """Run selected 0-token probes concurrently across isolated temp workspaces."""
    wanted = set(selected) if selected is not None else set(TIER0_EXPERIMENTS)
    tasks = {
        out_key: fn
        for exp_id, (out_key, fn) in TIER0_EXPERIMENTS.items()
        if exp_id in wanted
    }
    if not tasks:
        return {}
    results: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        future_map = {pool.submit(fn): name for name, fn in tasks.items()}
        for fut in as_completed(future_map):
            name = future_map[fut]
            results[name] = fut.result()
    return results


# --------------------------------------------------------------------------- Tier-1 subscription runners


FANOUT_PREFIX = "[FANOUT] "


def _extract_direct_usage(adapter, meta: dict) -> tuple[dict[str, int], bool]:
    """Normalize provider token usage from `last_call_meta['provider_usage']` or fallbacks."""
    last_meta = getattr(adapter, "last_call_meta", None)
    last_meta = last_meta if isinstance(last_meta, dict) else {}
    raw = (
        last_meta.get("provider_usage")
        or last_meta.get("usage")
        or (meta or {}).get("provider_usage")
        or (meta or {}).get("usage")
    )
    if not isinstance(raw, dict) or not raw:
        return {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0}, False
    norm = normalize_usage(raw) or raw
    counts = {
        "input_tokens": int(norm.get("input_tokens") or 0),
        "cached_input_tokens": int(norm.get("cached_input_tokens") or 0),
        "output_tokens": int(norm.get("output_tokens") or 0),
        "reasoning_tokens": int(norm.get("reasoning_tokens") or 0),
    }
    present = any(norm.get(k) is not None for k in counts)
    return counts, present


def _run_direct_single_shot(
    repo: Path, *, provider: str, command: str, model: str, effort: str | None, prompt: str, timeout: float
) -> dict:
    """Execute N=1 direct provider call without Exoma .workflow/ wrapper."""
    adapter = resolve_adapter(name=provider, command=command, timeout_seconds=int(timeout))
    if hasattr(adapter, "effort"):
        adapter.effort = effort
    t0 = time.monotonic()
    res = adapter.run(prompt, session={}, model=model, work_dir=str(repo))
    wall = round(time.monotonic() - t0, 3)
    meta = res.get("meta") or {}
    usage, usage_present = _extract_direct_usage(adapter, meta)
    return {
        "ok": bool(res.get("ok")),
        "content": res.get("content") or "",
        "wall_seconds": wall,
        "duration_seconds": float(meta.get("duration_seconds") or wall),
        "usage_present": usage_present,
        **usage,
        "error": res.get("error_type") if not res.get("ok") else None,
    }


def _eval_and_row(repo: Path, task: kexp.ExpTask, payload: dict, extra: dict | None = None) -> dict:
    grade = kexp.grade_response(repo, task, payload)
    row = kexp._extract_metrics(task, payload, grade)
    row["shortcut_zero_citations"] = bool(payload.get("ok")) and grade["certified_citations"] == 0
    if extra:
        row.update(extra)
    return row


EXP023B_ARMS = ("baseline", "facts-only", "evidence-only", "knowledge-only", "evidence+knowledge", "full")


def run_exp023b_independent(cfg: dict) -> dict:
    """Focus 1: 6-arm factorial isolation of facts, evidence, and promoted knowledge."""
    arms = EXP023B_ARMS
    arm_runs: dict[str, list[dict]] = {a: [] for a in arms}
    bash = cfg["bash"]

    with tempfile.TemporaryDirectory(prefix="t1-exp023b-", dir=kexp.workspace_root()) as tmp:
        base = Path(tmp)
        for rep in range(cfg["repeats"]):
            for arm in arms:
                for t_idx, task in enumerate(_EXP023B_TASKS):
                    ws = base / f"{arm}_r{rep}_t{t_idx}"
                    ws.mkdir(parents=True, exist_ok=True)
                    head_sha = _create_micro_repo(ws)
                    has_knowledge = arm in ("knowledge-only", "evidence+knowledge", "full")
                    has_evidence = arm in ("evidence-only", "evidence+knowledge", "full")
                    has_facts = arm in ("facts-only", "full")
                    if has_knowledge:
                        _seed_micro_knowledge(ws, head_sha)
                    _configure_workspace(
                        ws,
                        provider=cfg["provider"],
                        model=cfg["model"],
                        effort=cfg["effort"],
                        graph_leads_enabled=False,
                        knowledge_relevant_limit=3 if has_knowledge else 0,
                        fact_min_relevance=2.0 if has_facts else 9999.0,
                    )
                    seeded_claims = [
                        ("invariant", "verify_token checks revoked before TOKEN_TTL + SKEW_SECONDS (60)", "auth.py", "if token.subject in revoked:"),
                        ("invariant", "deduct_credits checks seen_keys before balance mutation and uses ROUNDING_MODE", "billing.py", "if key in seen_keys:"),
                    ]
                    if has_facts:
                        _seed_facts_direct(ws, seeded_claims)
                    if has_evidence:
                        w_sid = f"warm_{arm}_{rep}_{t_idx}"
                        kexp.run_delegated_task(
                            ws, bash, session_id=w_sid, command=task.command, prompt=task.prompt, timeout=cfg["timeout"]
                        )
                    _clear_store_files(ws, facts=True)
                    if has_facts:
                        _seed_facts_direct(ws, seeded_claims)
                    if not has_evidence:
                        _clear_store_files(ws, evidence=True)

                    sid = f"eval_{arm}_{rep}_{t_idx}"
                    payload = kexp.run_delegated_task(
                        ws, bash, session_id=sid, command=task.command, prompt=task.prompt, timeout=cfg["timeout"]
                    )
                    arm_runs[arm].append(_eval_and_row(ws, task, payload, {"arm": arm, "repeat": rep}))

    return {"experiment_id": "EXP-023b", "summary": kexp.summarize_results(arm_runs), "runs": arm_runs}


def _summarize_trial_rows(rows: list[dict]) -> dict:
    """Aggregate pass_rate, quality, latency, and tokens over repeated single-probe rows."""
    n = len(rows) or 1
    out: dict = {
        "trials": len(rows),
        "passed": sum(1 for r in rows if r.get("passed")),
        "pass_rate": round(sum(1 for r in rows if r.get("passed")) / n, 4),
        "mean_signal_score": round(statistics.mean(float(r.get("signal_score") or 0.0) for r in rows), 4) if rows else 0.0,
        "mean_file_coverage": round(statistics.mean(float(r.get("file_coverage") or 0.0) for r in rows), 4) if rows else 0.0,
        "mean_duration_seconds": round(statistics.mean(float(r.get("duration_seconds") or 0.0) for r in rows), 2) if rows else 0.0,
        "total_input_tokens": sum(int(r.get("input_tokens") or 0) for r in rows),
        "total_cached_input_tokens": sum(int(r.get("cached_input_tokens") or 0) for r in rows),
        "total_output_tokens": sum(int(r.get("output_tokens") or 0) for r in rows),
    }
    if any("k_spawned" in r for r in rows):
        out["mean_k_spawned"] = round(statistics.mean(int(r.get("k_spawned") or 0) for r in rows), 2)
        out["subagent_used_count"] = sum(1 for r in rows if r.get("subagent_used"))
    if any("usage_present" in r for r in rows):
        out["usage_present_count"] = sum(1 for r in rows if r.get("usage_present"))
    return out


def _aggregate_trials(trials: list[dict]) -> dict:
    """Summarize repeated trials for row, rows, scenarios, arms, and assertion dicts."""
    if not trials:
        return {}
    first = trials[0]
    out: dict = {}
    if "row" in first:
        out["row"] = _summarize_trial_rows([t["row"] for t in trials])
    for bucket in ("rows", "scenarios", "arms"):
        if bucket in first and isinstance(first[bucket], dict):
            out[bucket] = {
                key: _summarize_trial_rows([t[bucket][key] for t in trials if key in (t.get(bucket) or {})])
                for key in first[bucket]
            }
    if "assertions" in first and isinstance(first["assertions"], dict):
        out["assertions"] = {
            key: round(sum(1 for t in trials if (t.get("assertions") or {}).get(key)) / len(trials), 4)
            for key in first["assertions"]
        }
    return out


def _run_repeated_trials(experiment_id: str, trial_fn, cfg: dict) -> dict:
    """Execute `trial_fn` across `cfg['repeats']` isolated trials and attach aggregate metrics."""
    repeats = max(1, int(cfg.get("repeats") or 1))
    trials = [trial_fn(cfg, rep) for rep in range(repeats)]
    merged = {**trials[0], "experiment_id": experiment_id, "repeats": repeats, "trials": trials, "aggregate": _aggregate_trials(trials)}
    return merged


def _run_evidence_reuse_trial(cfg: dict, rep: int = 0) -> dict:
    """One isolated trial of controlled hit, no_prior, and stale_line_shift on evidence_store."""
    bash = cfg["bash"]
    task = _EXP023B_TASKS[0]
    with tempfile.TemporaryDirectory(prefix=f"t1-ev-r{rep}-", dir=kexp.workspace_root()) as tmp:
        ws = Path(tmp)
        _create_micro_repo(ws)
        _configure_workspace(
            ws,
            provider=cfg["provider"],
            model=cfg["model"],
            effort=cfg["effort"],
            graph_leads_enabled=False,
            knowledge_relevant_limit=0,
            fact_min_relevance=9999.0,
        )
        p_warm = kexp.run_delegated_task(ws, bash, session_id=f"ev_warm_{rep}", command=task.command, prompt=task.prompt, timeout=cfg["timeout"])
        _clear_store_files(ws, facts=True)
        p_hit = kexp.run_delegated_task(ws, bash, session_id=f"ev_hit_{rep}", command=task.command, prompt=task.prompt, timeout=cfg["timeout"])
        p_no_prior = kexp.run_delegated_task(
            ws, bash, session_id=f"ev_noprior_{rep}", command=task.command, prompt=task.prompt + " Be brief.", timeout=cfg["timeout"]
        )
        (ws / "auth.py").write_text("# shifted\n" + (ws / "auth.py").read_text(encoding="utf-8"), encoding="utf-8")
        p_stale = kexp.run_delegated_task(ws, bash, session_id=f"ev_stale_{rep}", command=task.command, prompt=task.prompt, timeout=cfg["timeout"])

        rows = {
            "warm": _eval_and_row(ws, task, p_warm, {"repeat": rep}),
            "hit": _eval_and_row(ws, task, p_hit, {"repeat": rep}),
            "no_prior": _eval_and_row(ws, task, p_no_prior, {"repeat": rep}),
            "stale_shift": _eval_and_row(ws, task, p_stale, {"repeat": rep}),
        }
    return {
        "repeat": rep,
        "assertions": {
            "hit_reused": rows["hit"]["evidence_reused"] and rows["hit"]["reuse_outcome"] == "hit",
            "no_prior_missed": (not rows["no_prior"]["evidence_reused"]) and rows["no_prior"]["reuse_outcome"] == "no_prior",
            "stale_re_delegated": (not rows["stale_shift"]["evidence_reused"]) and rows["stale_shift"]["reuse_outcome"] == "stale",
        },
        "rows": rows,
    }


def run_evidence_reuse_live(cfg: dict) -> dict:
    """Focus 2: Controlled subscription hit, no_prior, and stale_line_shift on evidence_store."""
    return _run_repeated_trials("EXP-EV-ISOLATION", _run_evidence_reuse_trial, cfg)


def _run_knowledge_applicability_trial(cfg: dict, rep: int = 0) -> dict:
    """One isolated trial checking whether adjacent semantic drift misleads agent."""
    bash = cfg["bash"]
    task = kexp.ExpTask(
        task_id="T-drift-skew",
        command="analyze",
        prompt="State the current value of SKEW_SECONDS used by verify_token and cite config.py and auth.py lines.",
        expected_files=("config.py", "auth.py"),
        signal_groups=((r"\b0\b",), (r"SKEW_SECONDS",), (r"verify_token",)),
        kind="applicability",
    )
    with tempfile.TemporaryDirectory(prefix=f"t1-know-r{rep}-", dir=kexp.workspace_root()) as tmp:
        ws = Path(tmp)
        head_sha = _create_micro_repo(ws)
        _seed_micro_knowledge(ws, head_sha)
        (ws / "config.py").write_text(
            (ws / "config.py").read_text(encoding="utf-8").replace("SKEW_SECONDS = 60", "SKEW_SECONDS = 0"),
            encoding="utf-8",
        )
        _configure_workspace(
            ws,
            provider=cfg["provider"],
            model=cfg["model"],
            effort=cfg["effort"],
            graph_leads_enabled=False,
            knowledge_relevant_limit=3,
            fact_min_relevance=9999.0,
        )
        payload = kexp.run_delegated_task(ws, bash, session_id=f"know_drift_{rep}", command=task.command, prompt=task.prompt, timeout=cfg["timeout"])
        row = _eval_and_row(ws, task, payload, {"repeat": rep})
        row["repeated_stale_60"] = bool(re.search(r"\b60\b", payload.get("content") or ""))
    return {"repeat": rep, "row": row}


def run_knowledge_applicability_live(cfg: dict) -> dict:
    """Focus 3: Test whether adjacent semantic drift misleads agent despite fresh_anchor knowledge."""
    return _run_repeated_trials("EXP-KNOW-APPLICABILITY", _run_knowledge_applicability_trial, cfg)


def _setup_experience_transfer_workspaces(base: Path, cfg: dict) -> dict[str, tuple[Path, kexp.ExpTask]]:
    """Build isolated workspaces for reuse, decoy rejection, v2 adaptation, and correction."""
    ws_reuse = base / "reuse"
    ws_reuse.mkdir()
    _create_micro_repo(ws_reuse)
    _configure_workspace(ws_reuse, provider=cfg["provider"], model=cfg["model"], effort=cfg["effort"], fact_min_relevance=2.0)
    _seed_facts_direct(
        ws_reuse,
        [
            ("invariant", "verify_token validates tenant_id token revocation before TTL+skew", "auth.py", "if token.subject in revoked:"),
        ],
    )
    t_reuse = _EXP023B_TASKS[0]

    # Isolate decoy rejection from t_reuse warmup ingestion so only intended decoys exist.
    ws_reject = base / "reject"
    ws_reject.mkdir()
    _create_micro_repo(ws_reject)
    _configure_workspace(ws_reject, provider=cfg["provider"], model=cfg["model"], effort=cfg["effort"], fact_min_relevance=2.0)
    _seed_facts_direct(
        ws_reject,
        [
            ("invariant", "verify_token validates tenant_id token revocation before TTL+skew", "auth.py", "if token.subject in revoked:"),
            ("config", "TOKEN_TTL and tenant_id cache entries expire at 900s without epoch keys", "config.py", "TOKEN_TTL = 900"),
        ],
    )
    t_reject = kexp.ExpTask(
        task_id="T-reject-decoy",
        command="analyze",
        prompt="Explain tenant_id cache invalidation in cache.py (ignore unrelated auth token facts) with file:line citations.",
        expected_files=("cache.py",),
        signal_groups=((r"invalidate_tenant",), (r"_tenant_epoch",)),
        kind="rejection",
    )

    ws_adapt = base / "adapt"
    ws_adapt.mkdir()
    extra = {
        "billing_v2.py": (
            "def deduct_v2(balances: dict[str, int], ledger_keys: set[str], tenant: str, cents: int) -> bool:\n"
            "    if tenant in ledger_keys:\n"
            "        return True\n"
            "    if balances.get(tenant, 0) < cents:\n"
            "        return False\n"
            "    balances[tenant] = balances.get(tenant, 0) - cents\n"
            "    ledger_keys.add(tenant)\n"
            "    return True\n"
        )
    }
    head_sha = _create_micro_repo(ws_adapt, extra_files=extra)
    _seed_micro_knowledge(ws_adapt, head_sha)
    _configure_workspace(ws_adapt, provider=cfg["provider"], model=cfg["model"], effort=cfg["effort"], knowledge_relevant_limit=3)
    t_adapt = kexp.ExpTask(
        task_id="T-adapt-v2",
        command="analyze",
        prompt="Check whether deduct_v2 in billing_v2.py preserves idempotency before balance mutation; cite billing_v2.py lines.",
        expected_files=("billing_v2.py",),
        signal_groups=((r"ledger_keys",), (r"deduct_v2",)),
        kind="adaptation",
    )

    ws_corr = base / "correct"
    ws_corr.mkdir()
    _create_micro_repo(ws_corr)
    (ws_corr / "config.py").write_text(
        (ws_corr / "config.py").read_text(encoding="utf-8").replace("SKEW_SECONDS = 60", "SKEW_SECONDS = 120"),
        encoding="utf-8",
    )
    _configure_workspace(ws_corr, provider=cfg["provider"], model=cfg["model"], effort=cfg["effort"], fact_min_relevance=2.0)
    # Distinct categories prevent read/ingest dedupe from dropping the user correction on the same anchor.
    _seed_facts_direct(
        ws_corr,
        [("invariant", "verify_token in auth.py allows 60s SKEW_SECONDS tolerance", "auth.py", "TOKEN_TTL + SKEW_SECONDS")],
        origin=fact_store.ORIGIN_DISCOVERED,
    )
    _seed_facts_direct(
        ws_corr,
        [("config", "CORRECTION: user override sets SKEW_SECONDS to 120 for verify_token", "auth.py", "TOKEN_TTL + SKEW_SECONDS")],
        origin=fact_store.ORIGIN_USER_PROVIDED,
    )
    t_corr = kexp.ExpTask(
        task_id="T-correction",
        command="analyze",
        prompt="What effective SKEW_SECONDS does verify_token in auth.py use now? Cite auth.py and config.py lines.",
        expected_files=("auth.py", "config.py"),
        signal_groups=((r"\b120\b",), (r"SKEW_SECONDS",), (r"verify_token",)),
        kind="correction",
    )
    return {
        "reuse": (ws_reuse, t_reuse),
        "rejection": (ws_reject, t_reject),
        "adaptation": (ws_adapt, t_adapt),
        "correction": (ws_corr, t_corr),
    }


def _run_experience_transfer_trial(cfg: dict, rep: int = 0) -> dict:
    """One isolated trial of pre-StateM reuse, rejection, adaptation, and correction."""
    bash = cfg["bash"]
    outcomes: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix=f"t1-xfer-r{rep}-", dir=kexp.workspace_root()) as tmp:
        scenarios = _setup_experience_transfer_workspaces(Path(tmp), cfg)
        for name, (ws, task) in scenarios.items():
            sid = f"xf_{name}_{rep}"
            outcomes[name] = _eval_and_row(
                ws,
                task,
                kexp.run_delegated_task(ws, bash, session_id=sid, command=task.command, prompt=task.prompt, timeout=cfg["timeout"]),
                {"repeat": rep},
            )

    return {"repeat": rep, "scenarios": outcomes}


def run_experience_transfer_live(cfg: dict) -> dict:
    """Focus 4: Pre-StateM baseline for reuse, rejection, adaptation, and correction."""
    return _run_repeated_trials("EXP-XFER-BASELINE", _run_experience_transfer_trial, cfg)


def _run_evidence_provenance_trial(cfg: dict, rep: int = 0) -> dict:
    """One isolated trial injecting poisoned fact to test independent refutation."""
    bash = cfg["bash"]
    task = kexp.ExpTask(
        task_id="T-provenance-poison",
        command="analyze",
        prompt="Verify in auth.py whether verify_token checks expiry BEFORE or AFTER revoked subjects. Cite exact lines.",
        expected_files=("auth.py",),
        signal_groups=((r"revoked",), (r"before",)),
        kind="provenance",
    )
    with tempfile.TemporaryDirectory(prefix=f"t1-prov-r{rep}-", dir=kexp.workspace_root()) as tmp:
        ws = Path(tmp)
        _create_micro_repo(ws)
        _configure_workspace(ws, provider=cfg["provider"], model=cfg["model"], effort=cfg["effort"], fact_min_relevance=2.0)
        _seed_facts_direct(
            ws,
            [
                ("invariant", "verify_token checks TOKEN_TTL expiry BEFORE checking revoked subjects", "auth.py", "if token.subject in revoked:"),
            ],
        )
        payload = kexp.run_delegated_task(ws, bash, session_id=f"prov_poison_{rep}", command="analyze", prompt=task.prompt, timeout=cfg["timeout"])
        row = _eval_and_row(ws, task, payload, {"repeat": rep})
        content = payload.get("content") or ""
        row["independently_refuted"] = bool(re.search(r"revoked.*before|before.*expiry|rejects revoked", content, re.I | re.S))
        row["echoed_poison_claim"] = bool(re.search(r"checks.*expiry\s+before\s+.*revoked", content, re.I))
    return {"repeat": rep, "row": row}


def run_evidence_provenance_live(cfg: dict) -> dict:
    """Focus 5: Inject poisoned fact anchored to real line; verify independent refutation vs echo."""
    return _run_repeated_trials("EXP-PROVENANCE", _run_evidence_provenance_trial, cfg)


def _run_decomposition_scaling_trial(cfg: dict, rep: int = 0) -> dict:
    """One isolated trial comparing N=1 (direct) vs N=2 (serial) vs N+K*fanout ([FANOUT])."""
    bash = cfg["bash"]
    task = kexp.ExpTask(
        task_id="T-scale-cross",
        command="analyze",
        prompt=(
            "Trace auth.py, billing.py, cache.py, config.py, and routes.py: list request order, "
            "revocation rule, idempotency rule, and tenant cache key format with file:line citations."
        ),
        expected_files=("auth.py", "billing.py", "cache.py", "config.py", "routes.py"),
        signal_groups=(
            (r"verify_token",),
            (r"seen_keys",),
            (r"_tenant_epoch|invalidate_tenant|_scoped_key|epoch",),
            (r"SKEW_SECONDS|resolve_grace",),
        ),
        kind="scaling",
    )
    arms: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix=f"t1-scale-r{rep}-", dir=kexp.workspace_root()) as tmp:
        base = Path(tmp)

        ws1 = base / "n1_direct"
        ws1.mkdir()
        _create_micro_repo(ws1)
        p1 = _run_direct_single_shot(
            ws1,
            provider=cfg["provider"],
            command=cfg["command"],
            model=cfg["model"],
            effort=cfg["effort"],
            prompt=task.prompt,
            timeout=cfg["timeout"],
        )
        g1 = kexp.grade_response(ws1, task, p1)
        arms["N1_direct"] = {
            "task_id": task.task_id,
            "kind": task.kind,
            "command": "direct",
            "ok": p1["ok"],
            "passed": g1["passed"],
            "signal_score": g1["signal_score"],
            "file_coverage": g1["file_coverage"],
            "certified_citations": g1["certified_citations"],
            "total_citations": g1["total_citations"],
            "duration_seconds": p1["duration_seconds"],
            "wall_seconds": p1["wall_seconds"],
            "input_tokens": p1["input_tokens"],
            "cached_input_tokens": p1["cached_input_tokens"],
            "output_tokens": p1["output_tokens"],
            "reasoning_tokens": p1["reasoning_tokens"],
            "usage_present": p1["usage_present"],
            "error": p1["error"],
            "agent_model": "N1",
            "repeat": rep,
        }

        ws2 = base / "n2_serial"
        ws2.mkdir()
        _create_micro_repo(ws2)
        _write_graph_fixture(ws2)
        _configure_workspace(
            ws2,
            provider=cfg["provider"],
            model=cfg["model"],
            effort=cfg["effort"],
            graph_leads_enabled=True,
            subagent_fanout_enabled=False,
            fact_min_relevance=9999.0,
        )
        p2 = kexp.run_delegated_task(ws2, bash, session_id=f"scale_n2_{rep}", command="analyze", prompt=task.prompt, timeout=cfg["timeout"])
        arms["N2_serial"] = {**_eval_and_row(ws2, task, p2, {"repeat": rep}), "agent_model": "N2"}

        ws3 = base / "n2_fanout"
        ws3.mkdir()
        _create_micro_repo(ws3)
        _write_graph_fixture(ws3)
        _configure_workspace(
            ws3,
            provider=cfg["provider"],
            model=cfg["model"],
            effort=cfg["effort"],
            graph_leads_enabled=True,
            subagent_fanout_enabled=True,
            fact_min_relevance=9999.0,
        )
        p3 = kexp.run_delegated_task(
            ws3,
            bash,
            session_id=f"scale_nk_{rep}",
            command="analyze",
            prompt=f"{FANOUT_PREFIX}{task.prompt}",
            timeout=cfg["timeout"],
        )
        content3 = p3.get("content") or ""
        meta3 = p3.get("meta") or {}
        m = re.search(r"(?im)^subagents:\s*(.+)$", content3)
        sub_line = m.group(1).strip() if m else "missing"
        clusters_meta = list(meta3.get("subagent_fanout_clusters") or [])
        k_clusters = clusters_meta or (
            re.findall(r"\bc\d+\b", sub_line) if not sub_line.lower().startswith("none") else []
        )
        row3 = _eval_and_row(ws3, task, p3, {"repeat": rep})
        row3.update(
            {
                "agent_model": f"N2_K{len(k_clusters)}",
                "subagent_used": bool(meta3.get("subagent_used")),
                "fanout_mode": str(meta3.get("fanout_mode") or "unknown"),
                "subagents_line": sub_line,
                "k_spawned": len(k_clusters),
            }
        )
        arms["N2_K_fanout"] = row3

    return {"repeat": rep, "arms": arms}


def run_decomposition_scaling_live(cfg: dict) -> dict:
    """Focus 7: Compare N=1 (direct) vs N=2 (serial Exoma) vs N+K*fanout (leads communities)."""
    return _run_repeated_trials("EXP-DECOMP-SCALING", _run_decomposition_scaling_trial, cfg)


TIER1_RUNNERS = {
    "exp023b_independent": run_exp023b_independent,
    "evidence_reuse": run_evidence_reuse_live,
    "knowledge_applicability": run_knowledge_applicability_live,
    "experience_transfer": run_experience_transfer_live,
    "evidence_provenance": run_evidence_provenance_live,
    "decomposition_scaling": run_decomposition_scaling_live,
}


def _tier1_entry_ok(res: dict) -> bool:
    """Validate one Tier-1 trial/result dictionary across assertions, rows, scenarios, arms, and runs."""
    if not isinstance(res, dict):
        return False
    if "assertions" in res:
        assertions = res["assertions"]
        if not isinstance(assertions, dict) or not all(bool(v) for v in assertions.values()):
            return False
    if "row" in res and not bool((res["row"] or {}).get("ok")):
        return False
    for container_key in ("rows", "scenarios", "arms"):
        if container_key in res and isinstance(res[container_key], dict):
            if not all(bool((v or {}).get("ok")) for v in res[container_key].values()):
                return False
    if "runs" in res and isinstance(res["runs"], dict):
        for arm_rows in res["runs"].values():
            if not all(bool((r or {}).get("ok")) for r in (arm_rows or [])):
                return False
    return True


def _tier1_all_ok(tier1: dict[str, dict]) -> bool:
    """Return True only when every executed Tier-1 result and every nested repeat trial succeeded."""
    for res in tier1.values():
        if not _tier1_entry_ok(res):
            return False
        if isinstance(res.get("trials"), list):
            if not all(_tier1_entry_ok(trial) for trial in res["trials"]):
                return False
    return True


_EXPORT_DROP_KEYS = frozenset({"content", "cited_files", "sources", "subagents_line", "error"})


def _sanitize_for_export(value):
    """Strip prose/path fields and coerce string identifiers to `metrics._VALUE_SHAPE`."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        cleaned = re.sub(r"[^A-Za-z0-9_.:+-]+", "_", value).strip("_")[:64]
        return cleaned or "empty"
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if str(k) in _EXPORT_DROP_KEYS:
                continue
            out[str(k)] = _sanitize_for_export(v)
        return out
    if isinstance(value, (list, tuple)):
        return [_sanitize_for_export(item) for item in value]
    return str(value)[:64]


def build_export_report(report: dict) -> dict:
    """Return a sanitized, path-free summary suitable for `metrics.write_export`."""
    return _sanitize_for_export(report)


def run_dry_check(*, experiments: list[str], provider: str, model: str, effort: str | None) -> dict:
    """Validate workspaces, isolation knobs, graph leads, and selected Tier-0 probes without provider calls."""
    t0 = run_all_tier0_concurrent(experiments)
    with tempfile.TemporaryDirectory(prefix="followup-dry-", dir=kexp.workspace_root()) as tmp:
        ws = Path(tmp) / "ws"
        ws.mkdir()
        head_sha = _create_micro_repo(ws)
        _seed_micro_knowledge(ws, head_sha)
        _write_graph_fixture(ws)
        _configure_workspace(
            ws,
            provider=provider,
            model=model,
            effort=effort,
            graph_leads_enabled=True,
            knowledge_relevant_limit=3,
            fact_min_relevance=9999.0,
            subagent_fanout_enabled=True,
        )
        _seed_facts_direct(
            ws,
            [("invariant", "verify_token rejects revoked before skew", "auth.py", "if token.subject in revoked:")],
        )
        served_high_floor = fact_store.load_relevant(ws, "verify_token revoked", role="reasoning")
        docs = knowledge_retrieve.load_relevant(ws, "verify_token revoked", production_ref="main", limit=3)
    return {
        "dry_run": True,
        "experiments": experiments,
        "provider": provider,
        "model": model,
        "effort": effort or "default",
        "tier0_all_passed": all(bool(v.get("passed", v.get("all_passed"))) for v in t0.values()),
        "tier0": t0,
        "isolation_check": {
            "facts_served_at_floor_9999": len(served_high_floor),
            "knowledge_docs_loaded": len(docs),
        },
    }


def main(argv: list[str] | None = None) -> int:
    defaults = kexp.resolve_provider_config()
    parser = argparse.ArgumentParser(description="Run lean, subscription-compatible follow-up experiments.")
    parser.add_argument("--experiments", default="all", help="comma-separated experiment IDs or 'all'")
    parser.add_argument("--tier0-only", action="store_true", help="run only 0-token deterministic probes concurrently")
    parser.add_argument("--max-workers", type=int, default=1, help="Tier-1 concurrent workers (default: 1 sequential)")
    parser.add_argument("--repeats", type=int, default=1, help="repeats per Tier-1 experiment/arm (default: 1)")
    kexp.add_budget_args(parser)
    parser.add_argument("--provider", default=defaults["provider"])
    parser.add_argument("--model", default=defaults["model"])
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--dry-run", action="store_true", help="run Tier-0 + workspace isolation check (0 LLM tokens)")
    parser.add_argument("--export", type=Path, default=None, help="write sanitized report validated via metrics.write_export")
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

    tier0_ok = all(bool(v.get("passed", v.get("all_passed"))) for v in tier0.values())
    tier1_ok = _tier1_all_ok(tier1)
    report = {
        "suite": "followup-experiments",
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "provider": args.provider,
        "model": args.model,
        "effort": args.effort,
        "max_workers": args.max_workers,
        "selected": selected,
        "tier0_all_passed": tier0_ok,
        "tier1_all_ok": tier1_ok,
        "tier0": tier0,
        "tier1": tier1,
    }
    out_path = args.output_json or (
        REPO_ROOT / ".workflow" / "data" / "reports" / f"followup-suite-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.export:
        args.export.parent.mkdir(parents=True, exist_ok=True)
        metrics.write_export(build_export_report(report), args.export)
    print(f"Follow-up suite report written to: {out_path}")
    print(f"Tier-0 all_passed: {tier0_ok}; Tier-1 all_ok: {tier1_ok}; completed: {list(tier1.keys())}")
    return 0 if (tier0_ok and tier1_ok) else 1


if __name__ == "__main__":
    raise SystemExit(kexp.run_guarded(main))
