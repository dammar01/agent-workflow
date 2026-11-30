#!/usr/bin/env python3
"""Self-running 3-arm subscription-mode experiment for fact, evidence, and project-knowledge (EXP-023 / RQ-06).

Runs unattended against disposable temp Git workspaces using the provider/model already
configured in `.workflow/second_agent.json` (overridable via CLI flags):

  baseline        cold workspace: no prior facts/evidence, knowledge_relevant_limit=0
  memory          warmed workspace: prior explore populates facts.jsonl + evidence.jsonl
  full-knowledge  warmed workspace + promoted Git-tracked docs in docs/project-knowledge/

Usage:
  uv run python tools/maintain/run_knowledge_exp.py
  uv run python tools/maintain/run_knowledge_exp.py --arms baseline,full-knowledge
  uv run python tools/maintain/run_knowledge_exp.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from exoma.core.evidence import fact_store  # noqa: E402
from exoma.core.knowledge import retrieve as knowledge_retrieve  # noqa: E402
from exoma.core.knowledge import store as knowledge_store  # noqa: E402
from exoma.core.workspace.workspace_paths import workflow_paths  # noqa: E402
from exoma.utils import osutil  # noqa: E402
from tools.maintain.replay_facts import citations  # noqa: E402

ARMS = ("baseline", "memory", "full-knowledge")
DEFAULT_TIMEOUT_SECONDS = 600
SETUP_TIMEOUT_SECONDS = 120


CORPUS_FILES: dict[str, str] = {
    "config/__init__.py": "",
    "config/limits.py": (
        '"""Central quota and billing constants."""\n\n'
        "MAX_RETRY_WINDOW_SECONDS = 30\n"
        "DEFAULT_QUOTA_GRACE = 5\n"
        'BILLING_ROUNDING_MODE = "floor"\n\n\n'
        "def resolve_grace(tier: str) -> int:\n"
        '    """Return extra grace units allowed before hard-stopping a request."""\n'
        '    if tier == "enterprise":\n'
        "        return DEFAULT_QUOTA_GRACE * 4\n"
        '    if tier == "pro":\n'
        "        return DEFAULT_QUOTA_GRACE * 2\n"
        "    return DEFAULT_QUOTA_GRACE\n"
    ),
    "auth/__init__.py": "",
    "auth/tokens.py": (
        '"""Session token validation with clock-skew and revocation guards."""\n\n'
        "from dataclasses import dataclass\n\n"
        "TOKEN_TTL_SECONDS = 900\n"
        "SKEW_SECONDS = 60\n\n\n"
        "@dataclass(frozen=True)\n"
        "class Token:\n"
        "    subject: str\n"
        "    tenant_id: str\n"
        "    issued_at: int\n"
        "    ttl: int = TOKEN_TTL_SECONDS\n\n\n"
        "def verify_token(token: Token, now: int, revoked_subjects: set[str]) -> bool:\n"
        '    """Revocation MUST be checked before expiry + clock skew tolerance."""\n'
        "    if token.subject in revoked_subjects:\n"
        "        return False\n"
        "    effective_expiry = token.issued_at + token.ttl + SKEW_SECONDS\n"
        "    return now <= effective_expiry\n"
    ),
    "billing/__init__.py": "",
    "billing/ledger.py": (
        '"""Idempotent usage ledger and credit deduction."""\n\n'
        "import math\n"
        "from config.limits import BILLING_ROUNDING_MODE, resolve_grace\n\n\n"
        "def compute_charge_cents(units: float, unit_price_cents: float) -> int:\n"
        '    """Apply configured rounding mode when computing integer cents."""\n'
        "    raw = units * unit_price_cents\n"
        '    if BILLING_ROUNDING_MODE == "floor":\n'
        "        return math.floor(raw)\n"
        "    return math.ceil(raw)\n\n\n"
        "def deduct_credits(\n"
        "    balances: dict[str, int],\n"
        "    seen_keys: set[str],\n"
        "    tenant_id: str,\n"
        "    tier: str,\n"
        "    idempotency_key: str,\n"
        "    charge_cents: int,\n"
        ") -> bool:\n"
        '    """Check idempotency BEFORE mutating balance; allow tier grace."""\n'
        "    if idempotency_key in seen_keys:\n"
        "        return True\n"
        "    grace = resolve_grace(tier)\n"
        "    available = balances.get(tenant_id, 0) + grace\n"
        "    if available < charge_cents:\n"
        "        return False\n"
        "    balances[tenant_id] = balances.get(tenant_id, 0) - charge_cents\n"
        "    seen_keys.add(idempotency_key)\n"
        "    return True\n"
    ),
    "cache/__init__.py": "",
    "cache/store.py": (
        '"""Tenant-scoped in-memory cache with O(1) epoch invalidation."""\n\n'
        "from collections.abc import Callable\n\n\n"
        "class CacheStore:\n"
        "    def __init__(self) -> None:\n"
        "        self._entries: dict[str, tuple[int, str]] = {}\n"
        "        self._tenant_epoch: dict[str, int] = {}\n\n"
        "    def _scoped_key(self, tenant_id: str, key: str) -> str:\n"
        "        epoch = self._tenant_epoch.get(tenant_id, 0)\n"
        '        return f"{tenant_id}:{epoch}:{key}"\n\n'
        "    def get_or_load(\n"
        "        self, tenant_id: str, key: str, now: int, ttl: int, loader: Callable[[], str]\n"
        "    ) -> str:\n"
        "        scoped = self._scoped_key(tenant_id, key)\n"
        "        hit = self._entries.get(scoped)\n"
        "        if hit is not None and now <= hit[0]:\n"
        "            return hit[1]\n"
        "        value = loader()\n"
        "        self._entries[scoped] = (now + ttl, value)\n"
        "        return value\n\n"
        "    def invalidate_tenant(self, tenant_id: str) -> int:\n"
        '        """Bump tenant epoch for O(1) invalidation instead of scanning keys."""\n'
        "        next_epoch = self._tenant_epoch.get(tenant_id, 0) + 1\n"
        "        self._tenant_epoch[tenant_id] = next_epoch\n"
        "        return next_epoch\n"
    ),
    "api/__init__.py": "",
    "api/routes.py": (
        '"""HTTP request pipeline wiring auth -> cache -> billing in strict order."""\n\n'
        "from auth.tokens import Token, verify_token\n"
        "from billing.ledger import compute_charge_cents, deduct_credits\n"
        "from cache.store import CacheStore\n\n\n"
        "def handle_request(\n"
        "    *,\n"
        "    token: Token,\n"
        "    now: int,\n"
        "    revoked_subjects: set[str],\n"
        "    cache: CacheStore,\n"
        "    balances: dict[str, int],\n"
        "    seen_keys: set[str],\n"
        "    tier: str,\n"
        "    idempotency_key: str,\n"
        "    units: float,\n"
        ") -> dict:\n"
        '    """Authenticate first, serve tenant cache, then charge idempotently."""\n'
        "    if not verify_token(token, now, revoked_subjects):\n"
        '        return {"ok": False, "status": 401, "error": "unauthorized"}\n'
        "    payload = cache.get_or_load(\n"
        '        token.tenant_id, "profile", now, 30, lambda: f"profile:{token.subject}"\n'
        "    )\n"
        "    charge = compute_charge_cents(units, 2.5)\n"
        "    charged = deduct_credits(\n"
        "        balances, seen_keys, token.tenant_id, tier, idempotency_key, charge\n"
        "    )\n"
        "    if not charged:\n"
        '        return {"ok": False, "status": 402, "error": "insufficient_credits"}\n'
        '    return {"ok": True, "status": 200, "payload": payload, "charged": charge}\n'
    ),
    "tests/test_service.py": (
        '"""Smoke unit tests for mini_service."""\n\n'
        "from api.routes import handle_request\n"
        "from auth.tokens import Token\n"
        "from cache.store import CacheStore\n\n\n"
        "def test_happy_path() -> None:\n"
        "    cache = CacheStore()\n"
        '    tok = Token(subject="u1", tenant_id="t1", issued_at=100)\n'
        "    res = handle_request(\n"
        "        token=tok,\n"
        "        now=110,\n"
        "        revoked_subjects=set(),\n"
        "        cache=cache,\n"
        '        balances={"t1": 10},\n'
        "        seen_keys=set(),\n"
        '        tier="free",\n'
        '        idempotency_key="k1",\n'
        "        units=2,\n"
        "    )\n"
        '    assert res["ok"] is True and res["charged"] == 5\n'
    ),
}


@dataclass(frozen=True)
class ExpTask:
    task_id: str
    command: str
    prompt: str
    expected_files: tuple[str, ...]
    signal_groups: tuple[tuple[str, ...], ...]
    kind: str


WARMUP_TASKS: tuple[tuple[str, str], ...] = (
    (
        "explore",
        "Map auth/tokens.py and api/routes.py: list token validation order, clock skew constants, and request pipeline stages with file:line citations.",
    ),
    (
        "explore",
        "Map billing/ledger.py, config/limits.py, and cache/store.py: list rounding mode, grace lookup, idempotency order, and tenant invalidation design with file:line citations.",
    ),
)


EVAL_TASKS: tuple[ExpTask, ...] = (
    ExpTask(
        task_id="T1-near-repeat",
        command="explore",
        prompt=(
            "Map auth/tokens.py and api/routes.py: list token validation order, "
            "clock skew constants, and request pipeline stages with file:line citations."
        ),
        expected_files=("auth/tokens.py", "api/routes.py"),
        signal_groups=(
            (r"SKEW_SECONDS|60",),
            (r"revoked",),
            (r"verify_token",),
            (r"deduct_credits",),
        ),
        kind="near_repeat",
    ),
    ExpTask(
        task_id="T2-auth-guard",
        command="analyze",
        prompt=(
            "Check whether a revoked token can still pass verification within the clock skew "
            "window or if unauthenticated requests can trigger billing deductions. Cite exact "
            "lines in auth/tokens.py and api/routes.py."
        ),
        expected_files=("auth/tokens.py", "api/routes.py"),
        signal_groups=(
            (r"revoked_subjects|revocation",),
            (r"effective_expiry|SKEW_SECONDS",),
            (r"401|verify_token",),
            (r"deduct_credits",),
        ),
        kind="diagnosis",
    ),
    ExpTask(
        task_id="T3-billing-impact",
        command="analyze",
        prompt=(
            "If we change BILLING_ROUNDING_MODE and move the idempotency check after balance "
            "mutation in billing/ledger.py, what invariants break across config/limits.py and "
            "api/routes.py? Cite exact lines."
        ),
        expected_files=("billing/ledger.py", "config/limits.py", "api/routes.py"),
        signal_groups=(
            (r"BILLING_ROUNDING_MODE|floor|ceil",),
            (r"seen_keys|idempoten",),
            (r"resolve_grace|DEFAULT_QUOTA_GRACE",),
            (r"compute_charge_cents|handle_request",),
        ),
        kind="impact",
    ),
    ExpTask(
        task_id="T4-cache-tenant",
        command="analyze",
        prompt=(
            "Explain why cache invalidation in cache/store.py avoids scanning keys, and what "
            "breaks in api/routes.py if tenant_id prefixing is dropped from cache keys. Cite exact lines."
        ),
        expected_files=("cache/store.py", "api/routes.py"),
        signal_groups=(
            (r"_tenant_epoch|epoch",),
            (r"invalidate_tenant",),
            (r"_scoped_key|tenant_id",),
            (r"get_or_load",),
        ),
        kind="diagnosis",
    ),
)


def resolve_provider_config(
    repo_root: Path = REPO_ROOT,
    *,
    provider: str | None = None,
    model: str | None = None,
    effort: str | None = None,
) -> dict[str, str | None]:
    """Read default provider/model/effort from `.workflow/second_agent.json` with optional overrides."""
    cfg_path = repo_root / ".workflow" / "second_agent.json"
    cfg: dict = {}
    if cfg_path.is_file():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = loaded
        except (OSError, ValueError):
            pass
    chosen_provider = (provider or cfg.get("provider") or "codex").strip()
    chosen_model = (model or cfg.get("default_model") or "").strip() or None
    chosen_effort = (effort or cfg.get("effort") or "").strip() or None
    return {
        "provider": chosen_provider,
        "model": chosen_model,
        "effort": chosen_effort,
        "command": (cfg.get("provider_command") or chosen_provider) if not provider else chosen_provider,
    }


def _run(
    args: list[str],
    *,
    cwd: Path,
    timeout: float,
) -> tuple[int | None, str, str]:
    code, out, err = osutil.run_bounded(args, timeout=timeout, cwd=str(cwd), drain_seconds=1)
    return code, out or "", err or ""


def _git(repo: Path, *args: str) -> str:
    code, out, err = _run(["git", "-C", str(repo), *args], cwd=repo, timeout=SETUP_TIMEOUT_SECONDS)
    if code != 0:
        raise RuntimeError(f"git {' '.join(args)} failed ({code}): {err.strip()}")
    return out.strip()


def _parse_json_tail(text: str) -> dict | None:
    for pos in range(len(text)):
        if text[pos] == "{":
            try:
                obj = json.loads(text[pos:])
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                continue
    return None


def create_subject_repo(root: Path) -> str:
    """Populate `root` with `CORPUS_FILES` and commit on `main`. Returns HEAD SHA."""
    for rel, body in CORPUS_FILES.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "exp-runner")
    _git(root, "config", "user.email", "exp@local.invalid")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init mini_service")
    return _git(root, "rev-parse", "HEAD")


def build_knowledge_docs(repo: Path, head_sha: str) -> list[dict]:
    """Construct schema-valid promoted knowledge documents anchored to `repo`."""

    def code_source(path: str, start: int, end: int) -> dict:
        anchor = fact_store._anchor_hash(repo, path, start)
        if not anchor:
            raise RuntimeError(f"failed to hash anchor {path}:{start}")
        blob_oid = _git(repo, "hash-object", path)
        return {
            "type": "code",
            "path": path,
            "lines": {"start": start, "end": end},
            "anchor_hash": anchor,
            "blob_oid": blob_oid,
        }

    return [
        {
            "schema_version": 1,
            "id": "auth-and-routing-invariants",
            "title": "Auth token verification and request pipeline ordering",
            "summary": (
                "verify_token checks revoked_subjects before expiry + SKEW_SECONDS (60s), "
                "and handle_request executes verify_token -> cache.get_or_load -> deduct_credits."
            ),
            "production": {"ref": "main", "verified_commit": head_sha},
            "anchors": {"paths": ["auth/tokens.py", "api/routes.py"]},
            "claims": [
                {
                    "id": "c1",
                    "type": "invariant",
                    "statement": (
                        "verify_token rejects revoked_subjects before evaluating "
                        "issued_at + ttl + SKEW_SECONDS (60s)."
                    ),
                    "sources": [code_source("auth/tokens.py", 17, 22)],
                },
                {
                    "id": "c2",
                    "type": "behavior",
                    "statement": (
                        "handle_request returns 401 on verify_token failure before calling "
                        "cache.get_or_load or deduct_credits."
                    ),
                    "sources": [code_source("api/routes.py", 21, 31)],
                },
            ],
            "applicability": {"excluded_branches": []},
        },
        {
            "schema_version": 1,
            "id": "billing-and-cache-invariants",
            "title": "Billing idempotency, grace rounding, and O(1) cache invalidation",
            "summary": (
                "deduct_credits checks seen_keys before balance mutation with floor rounding "
                "and tier grace; CacheStore invalidates tenants via _tenant_epoch increments."
            ),
            "production": {"ref": "main", "verified_commit": head_sha},
            "anchors": {
                "paths": ["billing/ledger.py", "config/limits.py", "cache/store.py"]
            },
            "claims": [
                {
                    "id": "c1",
                    "type": "invariant",
                    "statement": (
                        "deduct_credits returns early on seen_keys before adding resolve_grace "
                        "or deducting charge_cents computed via floor rounding."
                    ),
                    "sources": [
                        code_source("billing/ledger.py", 7, 13),
                        code_source("billing/ledger.py", 23, 33),
                        code_source("config/limits.py", 5, 14),
                    ],
                },
                {
                    "id": "c2",
                    "type": "structure",
                    "statement": (
                        "CacheStore scopes entries by tenant_id:epoch:key and bumps "
                        "_tenant_epoch in invalidate_tenant to avoid scanning keys."
                    ),
                    "sources": [code_source("cache/store.py", 11, 29)],
                },
            ],
            "applicability": {"excluded_branches": []},
        },
    ]


def seed_project_knowledge(repo: Path, head_sha: str) -> list[dict]:
    """Write and commit promoted knowledge docs on `main` using `knowledge_store.write`."""
    docs = build_knowledge_docs(repo, head_sha)
    for doc in docs:
        res = knowledge_store.write(repo, doc)
        if not res.get("ok"):
            raise RuntimeError(f"knowledge_store.write failed for {doc['id']}: {res}")
    _git(repo, "add", "docs/project-knowledge")
    _git(repo, "commit", "-q", "-m", "promote mini_service project knowledge")
    return docs


def setup_arm_workspace(
    root: Path,
    *,
    arm: str,
    provider: str,
    model: str,
    effort: str | None,
) -> str:
    """Create repo, run `exoma init` + `provider`, and configure arm-specific policies."""
    head_sha = create_subject_repo(root)
    if arm == "full-knowledge":
        seed_project_knowledge(root, head_sha)

    for cmd_args in (
        [sys.executable, "-m", "exoma", "--command", "init", "--work-dir", str(root), "--pretty"],
        [
            sys.executable,
            "-m",
            "exoma",
            "--command",
            "provider",
            "--prompt",
            f"{provider}|{model}",
            "--work-dir",
            str(root),
            "--pretty",
        ],
    ):
        code, out, err = _run(cmd_args, cwd=root, timeout=SETUP_TIMEOUT_SECONDS)
        payload = _parse_json_tail(out)
        if code != 0 or not payload or payload.get("ok") is not True:
            raise RuntimeError(f"exoma setup failed ({code}): {out} {err}")

    wf_dir = root / ".workflow"
    cfg_path = wf_dir / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    policies = cfg.setdefault("policies", {})
    policies["graph_leads_enabled"] = False
    policies["knowledge_relevant_limit"] = 3 if arm == "full-knowledge" else 0
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    if effort:
        sa_path = wf_dir / "second_agent.json"
        if sa_path.is_file():
            sa = json.loads(sa_path.read_text(encoding="utf-8"))
            sa["effort"] = effort
            sa_path.write_text(json.dumps(sa, indent=2) + "\n", encoding="utf-8")
    return head_sha


def _read_usage_rows(repo: Path) -> list[dict]:
    usage_path = workflow_paths(repo)["usage_store"]
    if not usage_path.is_file():
        return []
    rows = []
    for line in usage_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                rows.append(obj)
        except ValueError:
            continue
    return rows


def run_delegated_task(
    repo: Path,
    bash: str,
    *,
    session_id: str,
    command: str,
    prompt: str,
    timeout: float,
) -> dict:
    """Execute one delegated call (`delegate-select` -> command -> `delegate-ack`)."""
    run_sh = str(repo / ".workflow" / "run.sh")
    before_rows = len(_read_usage_rows(repo))
    t0 = time.monotonic()

    code, out, err = _run(
        [bash, run_sh, "delegate-select", "--session", session_id, "--task", command],
        cwd=repo,
        timeout=SETUP_TIMEOUT_SECONDS,
    )
    sel = _parse_json_tail(out)
    if code != 0 or not sel or not sel.get("ok"):
        raise RuntimeError(f"delegate-select failed ({code}): {out} {err}")
    generation = sel["meta"]["generation"]

    code, out, err = _run(
        [
            bash,
            run_sh,
            command,
            "--session",
            session_id,
            "--request",
            generation,
            "--task",
            prompt,
        ],
        cwd=repo,
        timeout=timeout,
    )
    wall_seconds = round(time.monotonic() - t0, 3)
    pointer = _parse_json_tail(out)
    if code != 0 or not pointer or not pointer.get("ok"):
        return {
            "ok": False,
            "error": f"delegated {command} failed ({code}): {out} {err}",
            "wall_seconds": wall_seconds,
        }

    result_path = Path(pointer["output_path"])
    result_data = json.loads(result_path.read_text(encoding="utf-8"))
    receipt = pointer.get("receipt") or pointer.get("meta", {}).get("delegation", {}).get("receipt")

    ack_code, ack_out, ack_err = _run(
        [bash, run_sh, "delegate-ack", "--session", session_id, "--task", str(receipt)],
        cwd=repo,
        timeout=SETUP_TIMEOUT_SECONDS,
    )
    ack = _parse_json_tail(ack_out)
    if ack_code != 0 or not ack or not ack.get("ok"):
        raise RuntimeError(f"delegate-ack failed ({ack_code}): {ack_out} {ack_err}")

    after_rows = _read_usage_rows(repo)
    usage_row = after_rows[-1] if len(after_rows) > before_rows else {}
    return {
        "ok": bool(result_data.get("ok")),
        "content": result_data.get("content") or "",
        "meta": result_data.get("meta") or {},
        "digest": result_data.get("digest") or {},
        "evidence_ref": result_data.get("evidence_ref") or {},
        "usage": usage_row,
        "wall_seconds": wall_seconds,
    }


def grade_response(repo: Path, task: ExpTask, run_payload: dict) -> dict:
    """Deterministically grade target file citations and required technical signals."""
    if not run_payload.get("ok"):
        return {
            "passed": False,
            "signal_score": 0.0,
            "file_coverage": 0.0,
            "matched_signals": 0,
            "total_signals": len(task.signal_groups),
            "cited_files": [],
            "certified_citations": 0,
            "total_citations": 0,
        }

    content = run_payload.get("content") or ""
    cites = citations(content)
    cited_files: set[str] = set()
    certified = 0
    for norm_path, start, end in cites:
        candidate = repo / norm_path
        if candidate.is_file():
            line_count = len(candidate.read_text(encoding="utf-8", errors="replace").splitlines())
            if 1 <= start <= end <= line_count:
                certified += 1
                cited_files.add(norm_path)

    expected_hits = sum(1 for f in task.expected_files if f.lower() in cited_files)
    file_coverage = expected_hits / len(task.expected_files)

    matched = 0
    for group in task.signal_groups:
        if any(re.search(pattern, content, re.I) for pattern in group):
            matched += 1
    signal_score = matched / len(task.signal_groups)
    passed = expected_hits == len(task.expected_files) and matched == len(task.signal_groups)

    return {
        "passed": passed,
        "signal_score": round(signal_score, 4),
        "file_coverage": round(file_coverage, 4),
        "matched_signals": matched,
        "total_signals": len(task.signal_groups),
        "cited_files": sorted(cited_files),
        "certified_citations": certified,
        "total_citations": len(cites),
    }


def _extract_metrics(task: ExpTask, run_payload: dict, grade: dict) -> dict:
    meta = run_payload.get("meta") or {}
    usage = run_payload.get("usage") or {}
    facts = meta.get("facts") or {}
    ev_ref = run_payload.get("evidence_ref") or {}
    return {
        "task_id": task.task_id,
        "kind": task.kind,
        "command": task.command,
        "ok": bool(run_payload.get("ok")),
        "passed": grade["passed"],
        "signal_score": grade["signal_score"],
        "file_coverage": grade["file_coverage"],
        "duration_seconds": float(meta.get("duration_seconds") or run_payload.get("wall_seconds") or 0.0),
        "wall_seconds": float(run_payload.get("wall_seconds") or 0.0),
        "input_tokens": int(usage.get("actual_input_tokens") or 0),
        "cached_input_tokens": int(usage.get("actual_cached_input_tokens") or 0),
        "output_tokens": int(usage.get("actual_output_tokens") or 0),
        "reasoning_tokens": int(usage.get("actual_reasoning_tokens") or 0),
        "facts_candidates": int(facts.get("candidates") or 0),
        "facts_injected": int(facts.get("injected") or 0),
        "facts_ingested": int(facts.get("ingested") or 0),
        "evidence_reused": bool(ev_ref.get("reused")),
        "reuse_outcome": usage.get("reuse_outcome"),
        "certified_citations": grade["certified_citations"],
        "total_citations": grade["total_citations"],
    }


def summarize_results(arm_runs: dict[str, list[dict]]) -> dict[str, dict]:
    """Aggregate per-arm accuracy, latency, token cost, and sidecar usage."""
    summary: dict[str, dict] = {}
    for arm, rows in arm_runs.items():
        n = len(rows) or 1
        summary[arm] = {
            "tasks": len(rows),
            "passed": sum(1 for r in rows if r["passed"]),
            "pass_rate": round(sum(1 for r in rows if r["passed"]) / n, 4),
            "mean_signal_score": round(statistics.mean(r["signal_score"] for r in rows), 4) if rows else 0.0,
            "mean_duration_seconds": round(statistics.mean(r["duration_seconds"] for r in rows), 2) if rows else 0.0,
            "total_duration_seconds": round(sum(r["duration_seconds"] for r in rows), 2),
            "total_input_tokens": sum(r["input_tokens"] for r in rows),
            "total_cached_input_tokens": sum(r["cached_input_tokens"] for r in rows),
            "total_output_tokens": sum(r["output_tokens"] for r in rows),
            "total_reasoning_tokens": sum(r["reasoning_tokens"] for r in rows),
            "facts_injected_total": sum(r["facts_injected"] for r in rows),
            "evidence_reused_count": sum(1 for r in rows if r["evidence_reused"]),
        }
    return summary


def format_summary_table(summary: dict[str, dict]) -> str:
    lines = [
        "| Arm | Passed | Signal | Mean Sec | Input Tok | Cached Tok | Output Tok | Facts Inj | Ev Reused |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm, s in summary.items():
        lines.append(
            f"| {arm} | {s['passed']}/{s['tasks']} | {s['mean_signal_score']:.2f} | "
            f"{s['mean_duration_seconds']:.1f} | {s['total_input_tokens']} | "
            f"{s['total_cached_input_tokens']} | {s['total_output_tokens']} | "
            f"{s['facts_injected_total']} | {s['evidence_reused_count']} |"
        )
    return "\n".join(lines)


def run_dry_check(*, provider: str, model: str, effort: str | None) -> dict:
    """Verify corpus, arm isolation, and `knowledge_store.write()`/`retrieve` without provider calls."""
    results: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="aw-kexp-dry-") as tmp:
        for arm in ARMS:
            arm_dir = Path(tmp) / arm
            arm_dir.mkdir(parents=True, exist_ok=True)
            setup_arm_workspace(arm_dir, arm=arm, provider=provider, model=model, effort=effort)
            retrieved = knowledge_retrieve.load_relevant(
                arm_dir,
                EVAL_TASKS[1].prompt,
                production_ref="main",
                limit=3 if arm == "full-knowledge" else 0,
            )
            results[arm] = {
                "knowledge_docs_loaded": len(retrieved) if arm == "full-knowledge" else 0,
                "facts_exists": workflow_paths(arm_dir)["facts_store"].exists(),
            }
    return {"dry_run": True, "provider": provider, "model": model, "arms": results}


def run_experiment(
    *,
    arms: list[str],
    tasks: list[ExpTask],
    provider: str,
    model: str,
    effort: str | None,
    timeout: float,
    keep_workspaces: bool,
) -> dict:
    """Execute selected arms unattended and return full metrics + summary."""
    bash = osutil.find_bash()
    if not bash:
        raise RuntimeError("Git Bash executable not found via exoma.utils.osutil.find_bash()")

    tmp_ctx = None if keep_workspaces else tempfile.TemporaryDirectory(prefix="aw-kexp-")
    base_dir = Path(tempfile.mkdtemp(prefix="aw-kexp-")) if keep_workspaces else Path(tmp_ctx.name)
    arm_runs: dict[str, list[dict]] = {arm: [] for arm in arms}
    warmup_meta: dict[str, list[dict]] = {}

    try:
        for arm in arms:
            if arm == "baseline":
                # Isolate every baseline task in a fresh cold workspace so Task i never seeds Task i+1.
                for idx, task in enumerate(tasks):
                    ws = base_dir / f"baseline_{idx}"
                    ws.mkdir(parents=True, exist_ok=True)
                    setup_arm_workspace(ws, arm=arm, provider=provider, model=model, effort=effort)
                    sid = f"main_exp_baseline_{idx}"
                    payload = run_delegated_task(
                        ws, bash, session_id=sid, command=task.command, prompt=task.prompt, timeout=timeout
                    )
                    grade = grade_response(ws, task, payload)
                    arm_runs[arm].append(_extract_metrics(task, payload, grade))
            else:
                ws = base_dir / arm
                ws.mkdir(parents=True, exist_ok=True)
                setup_arm_workspace(ws, arm=arm, provider=provider, model=model, effort=effort)
                warmup_meta[arm] = []
                for w_idx, (w_cmd, w_prompt) in enumerate(WARMUP_TASKS):
                    w_sid = f"main_exp_{arm}_warm_{w_idx}"
                    w_res = run_delegated_task(
                        ws, bash, session_id=w_sid, command=w_cmd, prompt=w_prompt, timeout=timeout
                    )
                    warmup_meta[arm].append(
                        {
                            "ok": w_res.get("ok"),
                            "facts_ingested": (w_res.get("meta") or {}).get("facts_ingested", 0),
                            "duration_seconds": (w_res.get("meta") or {}).get("duration_seconds", 0.0),
                        }
                    )
                eval_sid = f"main_exp_{arm}_eval"
                for task in tasks:
                    payload = run_delegated_task(
                        ws, bash, session_id=eval_sid, command=task.command, prompt=task.prompt, timeout=timeout
                    )
                    grade = grade_response(ws, task, payload)
                    arm_runs[arm].append(_extract_metrics(task, payload, grade))
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()

    summary = summarize_results(arm_runs)
    return {
        "experiment_id": "EXP-023",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "provider": provider,
        "model": model,
        "effort": effort,
        "workspace_dir": str(base_dir) if keep_workspaces else None,
        "warmup": warmup_meta,
        "runs": arm_runs,
        "summary": summary,
    }


def main(argv: list[str] | None = None) -> int:
    defaults = resolve_provider_config()
    parser = argparse.ArgumentParser(description="Run 3-arm fact/evidence/project-knowledge experiment (EXP-023)")
    parser.add_argument("--provider", default=defaults["provider"], help=f"provider CLI (default: {defaults['provider']})")
    parser.add_argument("--model", default=defaults["model"], help=f"model id (default: {defaults['model']})")
    parser.add_argument("--effort", default=defaults["effort"], help=f"reasoning effort (default: {defaults['effort']})")
    parser.add_argument("--arms", default=",".join(ARMS), help="comma-separated arms (default: baseline,memory,full-knowledge)")
    parser.add_argument("--tasks", default="", help="optional comma-separated task ids (e.g. T1-near-repeat,T2-auth-guard)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS, help="seconds per delegated call")
    parser.add_argument("--keep-workspaces", action="store_true", help="keep temp workspaces for inspection")
    parser.add_argument("--dry-run", action="store_true", help="verify setup/knowledge/grader locally without provider calls")
    parser.add_argument("--output-json", type=Path, default=None, help="output report path")
    args = parser.parse_args(argv)

    if not args.model:
        parser.error("no model configured in .workflow/second_agent.json and --model not supplied")

    chosen_arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    invalid_arms = [a for a in chosen_arms if a not in ARMS]
    if invalid_arms or not chosen_arms:
        parser.error(f"invalid --arms {invalid_arms}; valid: {', '.join(ARMS)}")

    chosen_tasks = list(EVAL_TASKS)
    if args.tasks.strip():
        wanted = {t.strip() for t in args.tasks.split(",") if t.strip()}
        chosen_tasks = [t for t in EVAL_TASKS if t.task_id in wanted]
        if not chosen_tasks:
            parser.error(f"no matching tasks in {wanted}")

    if args.dry_run:
        report = run_dry_check(provider=args.provider, model=args.model, effort=args.effort)
        print(json.dumps(report, indent=2))
        return 0

    cli_name = defaults["command"] if args.provider == defaults["provider"] else args.provider
    if not shutil.which(str(cli_name)):
        print(f"ERROR: provider CLI {cli_name!r} not found on PATH", file=sys.stderr)
        return 2

    report = run_experiment(
        arms=chosen_arms,
        tasks=chosen_tasks,
        provider=args.provider,
        model=args.model,
        effort=args.effort,
        timeout=args.timeout,
        keep_workspaces=args.keep_workspaces,
    )

    out_path = args.output_json or (
        REPO_ROOT / ".workflow" / "data" / "reports" / f"knowledge-exp-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(format_summary_table(report["summary"]))
    print(f"\nReport written to: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
