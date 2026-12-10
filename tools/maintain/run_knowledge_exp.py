#!/usr/bin/env python3
"""Self-running 3-arm subscription-mode experiment for fact, evidence, and project-knowledge (EXP-023 / RQ-06).

Runs unattended against disposable temp Git workspaces using the provider/model already
configured in `.workflow/second_agent.json` (overridable via CLI flags):

  baseline        cold workspace: no prior facts/evidence, knowledge_relevant_limit=0
  memory          warmed workspace: prior explore populates facts.jsonl + evidence.jsonl
  full-knowledge  warmed workspace + promoted Git-tracked docs in docs/project-knowledge/

Usage:
  uv run python tools/maintain/run_knowledge_exp.py
  uv run python tools/maintain/run_knowledge_exp.py --mode real --export exp-real.json
  uv run python tools/maintain/run_knowledge_exp.py --arms baseline,full-knowledge
  uv run python tools/maintain/run_knowledge_exp.py --dry-run
"""

from __future__ import annotations

import argparse
from collections import Counter
import contextlib
import hashlib
import importlib.metadata
import json
import math
import os
import re
import shutil
import stat
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from exoma.core.audit import metrics  # noqa: E402
from exoma.core.evidence import fact_store  # noqa: E402
from exoma.core.knowledge import retrieve as knowledge_retrieve  # noqa: E402
from exoma.core.knowledge import store as knowledge_store  # noqa: E402
from exoma.core.policy.secret_patterns import is_secret_path  # noqa: E402
from exoma.core.workspace.workspace_paths import workflow_paths  # noqa: E402
from exoma.utils import osutil  # noqa: E402
from exoma.utils.redact import redact  # noqa: E402
from tools.maintain.replay_facts import citations  # noqa: E402

ARMS = ("baseline", "memory", "full-knowledge")
DEFAULT_TIMEOUT_SECONDS = 600
SETUP_TIMEOUT_SECONDS = 300
DEFAULT_EXCLUDE_PROJECTS = ("agent-workflow", "exoma")
_IDENTIFIER_TOKEN = re.compile(r"\b(?:[A-Z][A-Z0-9_]{3,}|[a-z]+_[a-z0-9_]{2,}|[a-z]+[A-Z][A-Za-z0-9]{2,})\b")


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


def _configure_exoma_workspace(
    root: Path,
    *,
    arm: str,
    provider: str,
    model: str,
    effort: str | None,
) -> None:
    """Run `exoma init` + `provider` and isolate sidecar policies for `arm`."""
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


def setup_arm_workspace(
    root: Path,
    *,
    arm: str,
    provider: str,
    model: str,
    effort: str | None,
) -> str:
    """Create synthetic repo, seed knowledge for full-knowledge, and configure Exoma."""
    head_sha = create_subject_repo(root)
    if arm == "full-knowledge":
        seed_project_knowledge(root, head_sha)
    _configure_exoma_workspace(root, arm=arm, provider=provider, model=model, effort=effort)
    return head_sha


def discover_real_projects(
    projects_root: Path,
    *,
    names: list[str] | None = None,
    exclude: tuple[str, ...] = DEFAULT_EXCLUDE_PROJECTS,
    max_projects: int = 3,
    require_knowledge: bool = True,
) -> list[tuple[str, Path]]:
    """Return `(masked_label, path)` pairs (`PA`, `PB`, ...) for eligible real Git repos."""
    if not projects_root.is_dir():
        raise ValueError(f"projects root does not exist: {projects_root}")

    candidates: list[Path] = []
    if names:
        for raw_name in names:
            path = (projects_root / raw_name).resolve()
            if not path.is_dir() or not (path / ".git").exists():
                raise ValueError(f"selected project is missing or not a git repository: {raw_name}")
            if require_knowledge and not knowledge_store.list_docs(path):
                raise ValueError(f"selected project has no docs/project-knowledge/*.json: {raw_name}")
            candidates.append(path)
    else:
        for entry in sorted(projects_root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir() or entry.name in exclude:
                continue
            if not (entry / ".git").exists():
                continue
            if not workflow_paths(entry)["facts_store"].is_file():
                continue
            if require_knowledge and not knowledge_store.list_docs(entry):
                continue
            candidates.append(entry.resolve())
        if max_projects > 0:
            candidates = candidates[:max_projects]

    if not candidates:
        raise ValueError(
            "no eligible real projects found (need .git, .workflow/data/facts.jsonl, and docs/project-knowledge/)"
        )
    return [(f"P{metrics.project_letters(idx)}", path) for idx, path in enumerate(candidates)]


def _copy_sanitized_facts(src_repo: Path, dest_repo: Path) -> int:
    """Copy `facts.jsonl` from `src_repo` to `dest_repo` with credential-shaped text redacted."""
    src_facts = workflow_paths(src_repo)["facts_store"]
    if not src_facts.is_file():
        return 0
    dest_facts = workflow_paths(dest_repo)["facts_store"]
    dest_facts.parent.mkdir(parents=True, exist_ok=True)
    kept_lines: list[str] = []
    for raw_line in src_facts.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        file_rel = str(obj.get("file") or "")
        if file_rel and is_secret_path(file_rel):
            continue
        if isinstance(obj.get("claim"), str):
            clean_claim, _ = redact(obj["claim"])
            obj["claim"] = clean_claim
        kept_lines.append(json.dumps(obj, ensure_ascii=False))
    dest_facts.write_text("\n".join(kept_lines) + ("\n" if kept_lines else ""), encoding="utf-8")
    return len(kept_lines)


def _create_base_real_snapshot(src_repo: Path, base_dir: Path) -> dict:
    """Shallow-clone `src_repo` HEAD into `base_dir`, drop remotes/secrets, and pin branch `main`."""
    base_dir.mkdir(parents=True, exist_ok=True)
    code, _, err = _run(
        [
            "git",
            "-c",
            "core.autocrlf=false",
            "-c",
            "core.safecrlf=false",
            "clone",
            "--quiet",
            "--depth",
            "1",
            "--no-tags",
            "--single-branch",
            src_repo.resolve().as_uri(),
            ".",
        ],
        cwd=base_dir,
        timeout=SETUP_TIMEOUT_SECONDS,
    )
    if code != 0:
        raise RuntimeError(f"git shallow clone failed ({code}): {err.strip()}")

    _git(base_dir, "remote", "remove", "origin")
    _git(base_dir, "branch", "-M", "main")
    _git(base_dir, "config", "core.autocrlf", "false")
    _git(base_dir, "config", "core.safecrlf", "false")
    _git(base_dir, "config", "user.name", "exp-runner")
    _git(base_dir, "config", "user.email", "exp@local.invalid")

    def _rmtree_force(path: Path) -> None:
        def _chmod_retry(func, target, _exc_info) -> None:
            os.chmod(target, stat.S_IWRITE)
            func(target)

        shutil.rmtree(path, onerror=_chmod_retry)

    tracked = [line.strip() for line in _git(base_dir, "ls-files").splitlines() if line.strip()]
    blocked = [rel for rel in tracked if is_secret_path(rel) or rel.startswith(".workflow/")]
    if blocked:
        for rel in blocked:
            target = base_dir / rel
            if target.exists():
                target.unlink()
        # Re-initialize .git from scrubbed working tree so secret blobs never persist in .git/objects.
        _rmtree_force(base_dir / ".git")
        _git(base_dir, "init", "-b", "main")
        _git(base_dir, "config", "core.autocrlf", "false")
        _git(base_dir, "config", "core.safecrlf", "false")
        _git(base_dir, "config", "user.name", "exp-runner")
        _git(base_dir, "config", "user.email", "exp@local.invalid")
        _git(base_dir, "add", "-A")
        _git(base_dir, "commit", "-q", "-m", "sanitized snapshot")

    return {"extracted_files": len(tracked) - len(blocked), "skipped_secrets": len(blocked)}


def snapshot_real_repo(
    src_repo: Path,
    dest_dir: Path,
    *,
    arm: str,
    provider: str,
    model: str,
    effort: str | None,
    base_snapshot: Path | None = None,
    base_meta: dict | None = None,
) -> dict:
    """Prepare one arm workspace from `base_snapshot` (or fresh shallow clone), isolating knowledge/facts."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    if base_snapshot is not None:
        code, _, err = _run(
            [
                "git",
                "-c",
                "core.autocrlf=false",
                "-c",
                "core.safecrlf=false",
                "clone",
                "--quiet",
                "--local",
                "--no-hardlinks",
                base_snapshot.resolve().as_uri(),
                ".",
            ],
            cwd=dest_dir,
            timeout=SETUP_TIMEOUT_SECONDS,
        )
        if code != 0:
            raise RuntimeError(f"git local clone failed ({code}): {err.strip()}")
        _git(dest_dir, "remote", "remove", "origin")
        _git(dest_dir, "branch", "-M", "main")
        _git(dest_dir, "config", "core.autocrlf", "false")
        _git(dest_dir, "config", "user.name", "exp-runner")
        _git(dest_dir, "config", "user.email", "exp@local.invalid")
        meta = dict(base_meta or {})
    else:
        meta = _create_base_real_snapshot(src_repo, dest_dir)

    kdir_rel = knowledge_store.knowledge_dir(src_repo).relative_to(src_repo.resolve()).as_posix().rstrip("/")
    kdir_path = dest_dir / kdir_rel
    if arm != "full-knowledge" and kdir_path.exists():
        _git(dest_dir, "rm", "-rfq", "--ignore-unmatch", kdir_rel)
        shutil.rmtree(kdir_path, ignore_errors=True)
        _git(dest_dir, "commit", "-q", "-m", "strip project knowledge for non-knowledge arm")

    _configure_exoma_workspace(dest_dir, arm=arm, provider=provider, model=model, effort=effort)

    facts_copied = 0
    if arm in ("memory", "full-knowledge"):
        facts_copied = _copy_sanitized_facts(src_repo, dest_dir)
    return {
        "extracted_files": int(meta.get("extracted_files", 0)),
        "skipped_secrets": int(meta.get("skipped_secrets", 0)),
        "facts_seeded": facts_copied,
    }


def _identifier_variants(token: str) -> tuple[str, ...]:
    """Return exact and separator/case-normalized regex variants for a code identifier."""
    exact = re.escape(token)
    camel_split = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", token)
    parts = [p for p in re.split(r"[_\W]+", camel_split) if len(p) >= 2]
    if len(parts) < 2:
        return (exact,)
    flex = r"\b" + r"[\s_.-]*".join(re.escape(p) for p in parts) + r"\b"
    return (exact, flex) if flex != exact else (exact,)


def _extract_grounded_signals(
    repo: Path, files: list[str], texts: list[str], limit: int = 3
) -> tuple[tuple[str, ...], ...]:
    """Build semantic identifier signal groups from `texts` verified present in `files`."""
    corpus = ""
    for rel in files:
        p = repo / rel
        if p.is_file():
            try:
                corpus += "\n" + p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
    groups: list[tuple[str, ...]] = []
    seen: set[str] = set()
    for text in texts:
        for token in _IDENTIFIER_TOKEN.findall(text or ""):
            low = token.lower()
            if low in seen:
                continue
            if token in corpus:
                seen.add(low)
                groups.append(_identifier_variants(token))
                if len(groups) >= limit:
                    break
        if len(groups) >= limit:
            break
    if groups:
        return tuple(groups)
    # Fallback: require at least the file stems so grading remains grounded in `files`.
    stems = [re.escape(Path(f).stem) for f in files if Path(f).stem and Path(f).stem != "__init__"]
    return tuple((s,) for s in stems[:limit]) or ((r"\S+",),)


def build_tasks_from_knowledge(repo: Path, *, max_tasks: int = 3) -> tuple[tuple[str, str], list[ExpTask]]:
    """Derive 1 warmup explore + up to `max_tasks` grounded tasks from `docs/project-knowledge/`."""
    doc_ids = knowledge_store.list_docs(repo)
    candidates: list[dict] = []
    for doc_id in doc_ids:
        loaded = knowledge_store.load(repo, doc_id)
        doc = loaded.get("doc") if isinstance(loaded, dict) else None
        if not isinstance(doc, dict):
            continue
        doc_files: list[str] = []
        claim_entries: list[tuple[set[str], str]] = []
        for claim in doc.get("claims") or []:
            if not isinstance(claim, dict):
                continue
            cfiles: set[str] = set()
            for src in claim.get("sources") or []:
                if isinstance(src, dict) and src.get("type") == "code":
                    rel = str(src.get("path") or "").replace("\\", "/")
                    if rel and not is_secret_path(rel) and (repo / rel).is_file():
                        cfiles.add(rel)
                        if rel not in doc_files:
                            doc_files.append(rel)
            if cfiles and claim.get("statement"):
                claim_entries.append((cfiles, str(claim.get("statement") or "")))
        selected_files = doc_files[:2]
        if selected_files:
            selected_set = set(selected_files)
            matched_texts = [stmt for cfiles, stmt in claim_entries if cfiles & selected_set]
            if not matched_texts and doc.get("summary"):
                matched_texts = [str(doc.get("summary") or "")]
            candidates.append({"doc": doc, "files": selected_files, "texts": matched_texts})

    if not candidates:
        raise ValueError("no valid docs/project-knowledge/*.json documents with existing source files")

    first = candidates[0]
    first_files_str = ", ".join(first["files"])
    warmup = (
        "explore",
        f"Map {first_files_str}: explain primary responsibilities, key invariants, key symbol names, and cross-file dependencies with file:line citations for each named file.",
    )
    tasks: list[ExpTask] = [
        ExpTask(
            task_id="T1-near-repeat",
            command="explore",
            prompt=warmup[1],
            expected_files=tuple(first["files"]),
            signal_groups=_extract_grounded_signals(repo, first["files"], first["texts"]),
            kind="near_repeat",
        )
    ]

    diag_pool = candidates[1:] if len(candidates) > 1 else candidates[:1]
    for entry in diag_pool[: max(0, max_tasks - 1)]:
        files = entry["files"]
        files_str = ", ".join(files)
        title = str(entry["doc"].get("title") or "module invariants").strip()
        cmd = "analyze"
        prompt = (
            f"Analyze {files_str} regarding {title}: explain how invariants or validation guards "
            "are enforced across these files, naming the key functions/symbols and what breaks if they "
            "are bypassed. Cite file:line for every named file."
        )
        tasks.append(
            ExpTask(
                task_id=f"T{len(tasks) + 1}-real-analyze",
                command=cmd,
                prompt=prompt,
                expected_files=tuple(files),
                signal_groups=_extract_grounded_signals(repo, files, entry["texts"]),
                kind="diagnosis",
            )
        )
    return warmup, tasks[:max_tasks]


def load_custom_tasks(tasks_file: Path, *, label: str, raw_name: str) -> tuple[tuple[str, str], list[ExpTask]]:
    """Load optional per-project tasks from a local gitignored JSON file."""
    data = json.loads(tasks_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("tasks-file must be a JSON object keyed by project name or label")
    entry = data.get(raw_name) or data.get(label)
    if not isinstance(entry, dict) or not entry.get("tasks"):
        raise ValueError(f"tasks-file has no entry for {label} ({raw_name})")
    raw_warm = entry.get("warmup") or ["explore", entry["tasks"][0]["prompt"]]
    warmup = (str(raw_warm[0]), str(raw_warm[1]))
    parsed: list[ExpTask] = []
    for row in entry["tasks"]:
        parsed.append(
            ExpTask(
                task_id=str(row["task_id"]),
                command=str(row["command"]),
                prompt=str(row["prompt"]),
                expected_files=tuple(str(f) for f in row["expected_files"]),
                signal_groups=tuple(tuple(str(p) for p in grp) for grp in row["signal_groups"]),
                kind=str(row.get("kind") or "diagnosis"),
            )
        )
    return warmup, parsed


def _read_usage_rows(repo: Path) -> list[dict]:
    usage_path = workflow_paths(repo)["usage_stream"]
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


class BudgetExceeded(RuntimeError):
    """Raised before a delegated call when the call/token/throttle budget is exhausted."""


_THROTTLE_PATTERN = re.compile(r"rate[ _-]?limit|too many requests|\b429\b|quota|usage limit|overloaded", re.I)
_TIMEOUT_PATTERN = re.compile(r"timed out|timeout", re.I)
_JSON_PATTERN = re.compile(r"invalid json|jsondecode|parse|empty output", re.I)
_EXIT_PATTERN = re.compile(r"failed \(\d+\)|exit(?:ed)? \d+|returncode", re.I)
_MAX_CHECKPOINT_ERROR_CHARS = 240


def _classify_error(error: str) -> str:
    """Bucket a raw failure string into a privacy-safe category label."""
    if not error:
        return "unknown"
    if _THROTTLE_PATTERN.search(error):
        return "throttle"
    if _TIMEOUT_PATTERN.search(error):
        return "timeout"
    if _JSON_PATTERN.search(error):
        return "invalid_json"
    if _EXIT_PATTERN.search(error):
        return "nonzero_exit"
    return "unknown"


def _sanitize_error(error: str, limit: int = _MAX_CHECKPOINT_ERROR_CHARS) -> str:
    """Redact credential patterns, collapse whitespace, and bound checkpoint error length."""
    cleaned, _ = redact(error or "")
    compact = " ".join(cleaned.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3].rstrip() + "..."


# Export-safe identifier (metrics.write_export accepts only this shape for string values).
_IDENT_PATTERN = re.compile(r"[A-Za-z0-9_.:+-]{1,64}")


def _ident(value) -> str | None:
    text = str(value or "").strip()
    return text if text and _IDENT_PATTERN.fullmatch(text) else None


def _failure_meta(pointer: dict | None) -> dict:
    """Exoma's `error_type`/`reason` for a failed call, from the pointer and its `result.json`.

    A failed `run.sh <command>` still prints a pointer whose `output_path` holds the result
    with `meta.error_type`; only identifier-shaped values are kept, never message text.
    """
    meta: dict = {}
    if isinstance(pointer, dict):
        meta = dict(pointer.get("meta") or {})
        output_path = pointer.get("output_path")
        if output_path:
            try:
                data = json.loads(Path(str(output_path)).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            if isinstance(data, dict):
                meta = {**meta, **(data.get("meta") or {})}
    return {"exoma_error_type": _ident(meta.get("error_type")), "exoma_reason": _ident(meta.get("reason"))}


# Codex Windows sandbox launch failures seen in tool output (lower-cased match): the sandboxed
# process cannot be created (`CreateProcessWithLogonW failed: 267`, ERROR_DIRECTORY), or the
# shell started outside the workspace and is refused it (`Set-Location : Access is denied`;
# `rg` walking `C:\` reports `Access is denied. (os error 5)`). A bare "access is denied" is not
# a sign: ordinary tool output can contain it.
#
# Two tiers. `launch_failed`: a sandboxed command could not start (codex usually recovers by
# issuing the next command differently). `shell_fallback`: the shell ran outside the workspace
# and was refused it (answers from such sessions often lack evidence).
_LAUNCH_FAILED_SIGNS = ("createprocesswithlogonw failed", "createprocessasuserw")
_SHELL_FALLBACK_SIGNS = ("set-location : access is denied", "access is denied. (os error 5)")
_SANDBOX_SIGNS = _LAUNCH_FAILED_SIGNS + _SHELL_FALLBACK_SIGNS
SANDBOX_SIGNAL_TIERS = ("none", "launch_failed", "shell_fallback")
_TOOL_OUTPUT_TYPES = ("function_call_output", "custom_tool_call_output")
# Failed calls with a sandbox sign in a row before the run stops: two tasks that used up their
# retries (1 + MAX_SANDBOX_RETRIES attempts each).
DEFAULT_MAX_CONSECUTIVE_SANDBOX_FAILURES = 6

# Root for experiment workspaces. None keeps tempfile's default (%TEMP%). On Windows, codex's
# sandbox fails to start in %TEMP% workspaces far more often than in other locations, so
# research runs pass `--workspace-root` (or AW_EXP_WORKSPACE_ROOT) outside the user profile
# and outside this repository (workspaces are git clones).
_WORKSPACE_ROOT: Path | None = None


def set_workspace_root(root: Path | str | None) -> Path | None:
    """Set (and create) the experiment workspace root; None restores tempfile's default."""
    global _WORKSPACE_ROOT
    if root is None or str(root).strip() == "":
        _WORKSPACE_ROOT = None
        return None
    path = Path(root).expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True)
    _WORKSPACE_ROOT = path
    return path


def workspace_root() -> str | None:
    """`dir=` for tempfile: the configured root, else AW_EXP_WORKSPACE_ROOT, else None."""
    if _WORKSPACE_ROOT is not None:
        return str(_WORKSPACE_ROOT)
    env = os.environ.get("AW_EXP_WORKSPACE_ROOT", "").strip()
    if env:
        return str(set_workspace_root(env))
    return None


def _codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def _session_dirs(sessions: Path, since: float) -> list[Path]:
    """Codex date folders (`YYYY/MM/DD`) that can hold a session started at or after `since`."""
    days = set()
    for moment in (since, time.time()):
        for stamp in (datetime.fromtimestamp(moment), datetime.fromtimestamp(moment, timezone.utc)):
            days.add(stamp.strftime("%Y/%m/%d"))
    return [sessions / day for day in sorted(days) if (sessions / day).is_dir()]


def codex_sandbox_suspected(workspace: Path, since: float) -> bool | None:
    """True/False/None view of `codex_sandbox_signal`: any tier above `none` is True."""
    return sandbox_suspected_from_signal(codex_sandbox_signal(workspace, since))


def sandbox_suspected_from_signal(signal: str | None) -> bool | None:
    return None if signal is None else signal != "none"


def _codex_events(lines: list[str]):
    """The `payload` dicts of a codex rollout file's event lines (header excluded)."""
    for line in lines[1:]:
        try:
            event = json.loads(line)
            item = event.get("payload") or {}
            item.get("type")
        except (ValueError, AttributeError):
            continue
        if isinstance(item, dict):
            yield item


def codex_sandbox_signal(workspace: Path, since: float) -> str | None:
    """Worst codex sandbox tier seen in `workspace` since `since`.

    Reads codex's own session logs (`$CODEX_HOME/sessions`, default `~/.codex/sessions`),
    keeps only sessions whose `cwd` is this workspace and that started at or after `since`,
    and scans every tool output. Returns `shell_fallback` over `launch_failed` over `none`;
    None when no matching session exists (another provider, or no log).
    """
    sessions = _matched_codex_sessions(workspace, since)
    if not sessions:
        return None
    worst = 0
    for lines in sessions:
        for item in _codex_events(lines):
            if item.get("type") not in _TOOL_OUTPUT_TYPES:
                continue
            text = json.dumps(item.get("output"), ensure_ascii=False).lower()
            if any(sign in text for sign in _SHELL_FALLBACK_SIGNS):
                return SANDBOX_SIGNAL_TIERS[2]
            if any(sign in text for sign in _LAUNCH_FAILED_SIGNS):
                worst = max(worst, 1)
    return SANDBOX_SIGNAL_TIERS[worst]


# Exoma hands the second agent its memory/knowledge as sidecar files (`runtime/leads.json`,
# `runtime/facts.json`) that it must read itself. On Windows codex often issues that read with
# a relative path plus `workdir`, the sandboxed launch fails, and some sessions never read them:
# the call still returns evidence, so a memory/knowledge arm silently ran without its knowledge.
_SIDECAR_PATH = re.compile(r"runtime[\\/]+(?:leads|facts)\.json", re.I)
_TOOL_CALL_TYPES = ("function_call", "custom_tool_call", "local_shell_call")
_READ_FAILED_SIGNS = (
    "script failed",
    "exec_command failed",
    "cannot find path",
    "does not exist",
    "no such file",
    "access is denied",
    "createprocess",
)
SIDECAR_READ_STATES = ("read", "unread", "empty")
# Sidecars Exoma writes per session (`runtime/<name>`); `knowledge.json` carries the reviewed
# project knowledge, `facts.json` the runtime facts, `leads.json` the graph leads.
_SIDECAR_FILES = ("leads.json", "facts.json", "knowledge.json")
_SNIPPET_RUN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_ ]{22,}[A-Za-z0-9_]")
_SNIPPETS_PER_FILE = 8


def _json_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _json_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _json_strings(item)


def _sidecar_snippets(workspace: Path, session_id: str) -> dict[str, list[str]]:
    """Distinctive text runs from each non-empty sidecar Exoma wrote for `session_id`.

    Session directories are `<session_id>` or `<session_id>--<hash>`; a retry id such as
    `<session_id>_r1` is a different session and is not matched.
    """
    sessions_dir = Path(workflow_paths(workspace)["sessions_dir"])
    if not sessions_dir.is_dir():
        return {}
    out: dict[str, list[str]] = {}
    for sdir in sessions_dir.iterdir():
        if sdir.name != session_id and not sdir.name.startswith(f"{session_id}--"):
            continue
        for name in _SIDECAR_FILES:
            try:
                data = json.loads((sdir / "runtime" / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            snippets: list[str] = []
            for text in _json_strings(data):
                match = _SNIPPET_RUN.search(text)
                if match:
                    snippets.append(match.group(0)[:40])
                if len(snippets) >= _SNIPPETS_PER_FILE:
                    break
            if snippets:
                out.setdefault(name, []).extend(snippets)
    return out


def _output_text(item: dict) -> str:
    """Plain text of a codex tool output (a string, or a list of `{type, text}` parts)."""
    output = item.get("output")
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        return "\n".join(str(part.get("text") or "") for part in output if isinstance(part, dict))
    return json.dumps(output, ensure_ascii=False)


def codex_sidecar_read(workspace: Path, since: float, session_id: str | None = None) -> str | None:
    """Whether codex read Exoma's sidecar files in `workspace` since `since`.

    With `session_id` (the harness path) the check is by content: `read` when text from every
    non-empty sidecar Exoma wrote for that session appears in some tool output, `unread` when
    any did not, `empty` when the session's sidecars carry nothing. Content beats parsing the
    commands: codex reads the files many ways (relative or absolute paths, several files per
    command, `Join-Path`), and a sidecar's own text can contain words that look like errors.
    Without `session_id` it falls back to the command check: `read` when a tool call naming
    `runtime/leads.json` or `runtime/facts.json` returned without a failure sign.
    None when no matching codex session exists.
    """
    sessions = _matched_codex_sessions(workspace, since)
    if not sessions:
        return None
    if session_id is not None:
        snippets = _sidecar_snippets(workspace, session_id)
        if not snippets:
            return SIDECAR_READ_STATES[2]
        texts = "\n".join(
            _output_text(item)
            for lines in sessions
            for item in _codex_events(lines)
            if item.get("type") in _TOOL_OUTPUT_TYPES
        )
        seen_all = all(any(snip in texts for snip in snips) for snips in snippets.values())
        return SIDECAR_READ_STATES[0] if seen_all else SIDECAR_READ_STATES[1]
    for lines in sessions:
        sidecar_calls: set[str] = set()
        for item in _codex_events(lines):
            kind = item.get("type")
            if kind in _TOOL_CALL_TYPES:
                spec = item.get("input") or item.get("arguments") or item.get("action") or ""
                text = spec if isinstance(spec, str) else json.dumps(spec, ensure_ascii=False)
                if _SIDECAR_PATH.search(text):
                    sidecar_calls.add(str(item.get("call_id") or ""))
            elif kind in _TOOL_OUTPUT_TYPES and str(item.get("call_id") or "") in sidecar_calls:
                out = json.dumps(item.get("output"), ensure_ascii=False).lower()
                if not any(sign in out for sign in _READ_FAILED_SIGNS):
                    return SIDECAR_READ_STATES[0]
    return SIDECAR_READ_STATES[1]


def _matched_codex_sessions(workspace: Path, since: float) -> list[list[str]]:
    """Lines of each codex rollout whose `cwd` is `workspace`, started at or after `since`."""
    sessions = _codex_home() / "sessions"
    if not sessions.is_dir():
        return []
    try:
        target = os.path.normcase(str(Path(workspace).resolve()))
    except OSError:
        return []
    since_utc = datetime.fromtimestamp(since - 5, timezone.utc)
    found: list[list[str]] = []
    for day in _session_dirs(sessions, since):
        for path in day.glob("*.jsonl"):
            try:
                if path.stat().st_mtime < since - 5:
                    continue
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            if not lines:
                continue
            try:
                head = json.loads(lines[0])
                payload = head.get("payload") or {}
                cwd = payload.get("cwd")
                started = str(head.get("timestamp") or payload.get("timestamp") or "")
            except (ValueError, AttributeError):
                continue
            if not cwd:
                continue
            try:
                if os.path.normcase(str(Path(cwd).resolve())) != target:
                    continue
                if started:
                    stamp = datetime.fromisoformat(started.replace("Z", "+00:00"))
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=timezone.utc)
                    if stamp < since_utc:
                        continue
            except (OSError, ValueError, TypeError):
                continue
            found.append(lines)
    return found


class CallBudget:
    """Per-run guard for subscription-backed delegated calls with an append-only JSONL checkpoint.

    Stops before a call once `max_calls`/`max_tokens` is reached, after a throttle-looking
    failure, or after `max_consecutive_failures` failed calls in a row. Each finished call is
    appended to `checkpoint` (one JSON row per call) so partial runs keep mergeable data.
    """

    def __init__(
        self,
        *,
        max_calls: int | None = None,
        max_tokens: int | None = None,
        max_consecutive_failures: int = 3,
        max_consecutive_sandbox_failures: int = DEFAULT_MAX_CONSECUTIVE_SANDBOX_FAILURES,
        checkpoint: Path | None = None,
        run_id: str = "",
    ) -> None:
        self.max_calls = max_calls
        self.max_tokens = max_tokens
        self.max_consecutive_failures = max(1, int(max_consecutive_failures))
        self.max_consecutive_sandbox_failures = max(1, int(max_consecutive_sandbox_failures))
        self.consecutive_sandbox_failures = 0
        self.checkpoint = checkpoint
        self.run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.calls = 0
        self.in_flight = 0
        self.tokens = 0
        self.consecutive_failures = 0
        self.stop_reason: str | None = None
        self._lock = threading.Lock()
        self._token_gate = threading.Lock()

    def token_gate(self):
        """Serialize calls only when a token cap is active so usage is accounted before next admission."""
        return self._token_gate if self.max_tokens is not None else contextlib.nullcontext()

    def before_call(self) -> None:
        with self._lock:
            reason = self.stop_reason
            if reason is None and self.max_calls is not None and (self.calls + self.in_flight) >= self.max_calls:
                reason = f"max_calls={self.max_calls} reached"
            if reason is None and self.max_tokens is not None and self.tokens >= self.max_tokens:
                reason = f"max_tokens={self.max_tokens} reached ({self.tokens} used)"
            if reason is None and self.consecutive_failures >= self.max_consecutive_failures:
                reason = f"{self.consecutive_failures} consecutive failed calls (throttle suspected)"
            if reason is None and self.consecutive_sandbox_failures >= self.max_consecutive_sandbox_failures:
                reason = (
                    f"{self.consecutive_sandbox_failures} consecutive calls disrupted by the codex sandbox "
                    "(failed with a launch failure, or never read the required sidecars; check --workspace-root)"
                )
            if reason is not None:
                self.stop_reason = reason
                raise BudgetExceeded(reason)
            self.in_flight += 1

    def release(self) -> None:
        with self._lock:
            self.in_flight = max(0, self.in_flight - 1)

    def record(self, *, session_id: str, command: str, payload: dict) -> None:
        usage = payload.get("usage") or {}
        used = int(usage.get("actual_input_tokens") or 0) + int(usage.get("actual_output_tokens") or 0)
        ok = bool(payload.get("ok"))
        err_text = "" if ok else str(payload.get("error") or "")
        sandbox = payload.get("sandbox_suspected")
        sidecar = _ident(payload.get("sidecar_read"))
        required = bool(payload.get("sidecar_required"))
        with self._lock:
            self.in_flight = max(0, self.in_flight - 1)
            self.calls += 1
            self.tokens += used
            # A codex sandbox launch failure is environmental, not provider throttling: it does
            # not count toward the consecutive-failure (throttle) guard. A call that returned but
            # never read sidecars it needed counts as sandbox-disrupted.
            if ok and required and sidecar == "unread":
                self.consecutive_failures = 0
                self.consecutive_sandbox_failures += 1
            elif ok:
                self.consecutive_failures = 0
                self.consecutive_sandbox_failures = 0
            elif sandbox is True:
                self.consecutive_sandbox_failures += 1
            else:
                self.consecutive_failures += 1
            if not ok and _THROTTLE_PATTERN.search(err_text):
                self.stop_reason = "throttle detected in provider error"
            row = {
                "run_id": self.run_id,
                "seq": self.calls,
                "session_id": session_id,
                "command": command,
                "ok": ok,
                "wall_seconds": float(payload.get("wall_seconds") or 0.0),
                "input_tokens": int(usage.get("actual_input_tokens") or 0),
                "cached_input_tokens": int(usage.get("actual_cached_input_tokens") or 0),
                "output_tokens": int(usage.get("actual_output_tokens") or 0),
                "reasoning_tokens": int(usage.get("actual_reasoning_tokens") or 0),
                "reuse_outcome": str(usage.get("reuse_outcome") or "unknown"),
                "attempt": int(payload.get("attempt") or 0),
            }
            if sandbox is not None:
                row["sandbox_suspected"] = bool(sandbox)
            signal = _ident(payload.get("sandbox_signal"))
            if signal:
                row["sandbox_signal"] = signal
            if sidecar:
                row["sidecar_read"] = sidecar
            if required:
                row["sidecar_required"] = True
            if not ok:
                row["error_category"] = _classify_error(err_text)
                for key in ("exoma_error_type", "exoma_reason"):
                    value = _ident(payload.get(key))
                    if value:
                        row[key] = value
                sanitized_err = _sanitize_error(err_text)
                if sanitized_err:
                    row["error"] = sanitized_err
            if self.checkpoint is not None:
                self.checkpoint.parent.mkdir(parents=True, exist_ok=True)
                with self.checkpoint.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, sort_keys=True) + "\n")

    def summary(self) -> dict:
        return {
            "run_id": self.run_id,
            "calls": self.calls,
            "tokens": self.tokens,
            "max_calls": self.max_calls,
            "max_tokens": self.max_tokens,
            "stop_reason": self.stop_reason,
        }


_ACTIVE_BUDGET: CallBudget | None = None


def set_active_budget(budget: CallBudget | None) -> None:
    global _ACTIVE_BUDGET
    _ACTIVE_BUDGET = budget


def add_budget_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--max-calls", type=int, default=None, help="stop before exceeding this many delegated calls (default: unlimited)")
    parser.add_argument("--max-tokens", type=int, default=None, help="stop once input+output tokens reach this total (default: unlimited)")
    parser.add_argument("--max-consecutive-failures", type=int, default=3, help="stop after N failed calls in a row (throttle guard, default: 3)")
    parser.add_argument("--checkpoint", type=Path, default=None, help="append one JSONL row per delegated call (local only, never export)")
    parser.add_argument(
        "--max-consecutive-sandbox-failures",
        type=int,
        default=DEFAULT_MAX_CONSECUTIVE_SANDBOX_FAILURES,
        help=f"stop after N failed calls in a row with a codex sandbox launch failure (default: {DEFAULT_MAX_CONSECUTIVE_SANDBOX_FAILURES})",
    )
    parser.add_argument(
        "--workspace-root",
        type=Path,
        default=None,
        help="directory for experiment workspaces (default: AW_EXP_WORKSPACE_ROOT, else the system temp dir); "
        "on Windows use a path outside the user profile and outside this repository",
    )


def configure_budget_from_args(args: argparse.Namespace) -> CallBudget | None:
    """Install a budget when any budget flag is set; otherwise leave behaviour unchanged.

    Also applies `--workspace-root`, which every CLI that takes the budget flags shares.
    """
    if getattr(args, "workspace_root", None) is not None:
        set_workspace_root(args.workspace_root)
    sandbox_cap = getattr(args, "max_consecutive_sandbox_failures", DEFAULT_MAX_CONSECUTIVE_SANDBOX_FAILURES)
    if (
        args.max_calls is None
        and args.max_tokens is None
        and args.checkpoint is None
        and args.max_consecutive_failures == 3
        and sandbox_cap == DEFAULT_MAX_CONSECUTIVE_SANDBOX_FAILURES
    ):
        set_active_budget(None)
        return None
    budget = CallBudget(
        max_calls=args.max_calls,
        max_tokens=args.max_tokens,
        max_consecutive_failures=args.max_consecutive_failures,
        max_consecutive_sandbox_failures=sandbox_cap,
        checkpoint=args.checkpoint,
    )
    set_active_budget(budget)
    return budget


def estimate_real_calls(
    *,
    projects: int,
    tasks_per_project: int,
    arms: list[str],
    tasks_total: int | None = None,
) -> int:
    """Planning estimate: one call per task per arm, plus one warmup per non-baseline arm per project."""
    warmups = max(0, projects) * sum(1 for a in arms if a != "baseline")
    if tasks_total is not None:
        return len(arms) * max(0, tasks_total) + warmups
    return max(0, projects) * (len(arms) * max(0, tasks_per_project)) + warmups


def wilson_interval(passed: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a pass rate; (0.0, 0.0) when n == 0."""
    if n <= 0:
        return 0.0, 0.0
    p = passed / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / denom
    return round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)


def run_delegated_task(
    repo: Path,
    bash: str,
    *,
    session_id: str,
    command: str,
    prompt: str,
    timeout: float,
    require_sidecar: bool = False,
) -> dict:
    """Run one delegated call, repeating it when codex's sandbox disrupted it.

    A call is repeated under a fresh session id, at most `MAX_SANDBOX_RETRIES` times, when it
    failed (`ok` false) while its codex session shows a sandbox launch failure
    (`sandbox_suspected` true), or, with `require_sidecar`, when it returned but never read
    Exoma's sidecar files (`sidecar_read` == `unread`): an arm that needs memory/knowledge then
    ran without it. With `require_sidecar` the workspace's Exoma state (`.workflow/data` minus
    sessions, reports and the usage stream) is saved first and restored before each repeat, so a
    repeat does not inherit facts, evidence or provider threads the disrupted attempt left.
    Every attempt is budgeted and recorded; the returned payload carries `attempt` (0 for the
    first try) and `sidecar_required`.
    """
    saved = _save_exoma_state(repo) if require_sidecar else None
    try:
        attempt = 0
        current = session_id
        while True:
            payload = _run_budgeted_once(
                repo,
                bash,
                session_id=current,
                command=command,
                prompt=prompt,
                timeout=timeout,
                attempt=attempt,
                sidecar_required=require_sidecar,
            )
            payload["attempt"] = attempt
            payload["sidecar_required"] = require_sidecar
            if attempt >= MAX_SANDBOX_RETRIES or not _needs_repeat(payload, require_sidecar=require_sidecar):
                return payload
            if saved is not None:
                _restore_exoma_state(repo, saved)
            attempt += 1
            current = f"{session_id}_r{attempt}"
    finally:
        if saved is not None:
            shutil.rmtree(saved, ignore_errors=True)


def _needs_repeat(payload: dict, *, require_sidecar: bool) -> bool:
    if not payload.get("ok"):
        return payload.get("sandbox_suspected") is True
    return require_sidecar and payload.get("sidecar_read") == "unread"


# Workspace Exoma state left out of a save/restore: per-session logs and pointers, local
# reports, and the usage stream the harness reads token accounting from.
_STATE_KEEP_KEYS = ("sessions_dir", "usage_stream")
_STATE_KEEP_NAMES = ("reports",)


def _state_kept(repo: Path) -> set[str]:
    paths = workflow_paths(repo)
    return {Path(paths[key]).name for key in _STATE_KEEP_KEYS} | set(_STATE_KEEP_NAMES)


def _save_exoma_state(repo: Path) -> Path | None:
    """Copy the workspace's `.workflow/data` (minus kept entries) beside it; None if absent."""
    data_dir = Path(workflow_paths(repo)["data_dir"])
    if not data_dir.is_dir():
        return None
    kept = _state_kept(repo)
    saved = Path(tempfile.mkdtemp(prefix="aw-kexp-state-", dir=workspace_root()))
    for entry in data_dir.iterdir():
        if entry.name in kept:
            continue
        if entry.is_dir():
            shutil.copytree(entry, saved / entry.name)
        else:
            shutil.copy2(entry, saved / entry.name)
    return saved


def _restore_exoma_state(repo: Path, saved: Path) -> None:
    """Put `.workflow/data` back to `saved`, leaving the kept entries as they are."""
    data_dir = Path(workflow_paths(repo)["data_dir"])
    kept = _state_kept(repo)
    for entry in list(data_dir.iterdir()):
        if entry.name in kept:
            continue
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    for entry in saved.iterdir():
        if entry.is_dir():
            shutil.copytree(entry, data_dir / entry.name)
        else:
            shutil.copy2(entry, data_dir / entry.name)


MAX_SANDBOX_RETRIES = 2


def _run_budgeted_once(
    repo: Path,
    bash: str,
    *,
    session_id: str,
    command: str,
    prompt: str,
    timeout: float,
    attempt: int,
    sidecar_required: bool = False,
) -> dict:
    """Budget-guarded single call: reserves capacity atomically, runs one call, records it."""
    budget = _ACTIVE_BUDGET
    if budget is None:
        return _run_delegated_task_raw(
            repo, bash, session_id=session_id, command=command, prompt=prompt, timeout=timeout
        )
    with budget.token_gate():
        budget.before_call()
        recorded = False
        try:
            payload = _run_delegated_task_raw(
                repo, bash, session_id=session_id, command=command, prompt=prompt, timeout=timeout
            )
            payload["attempt"] = attempt
            payload["sidecar_required"] = sidecar_required
            budget.record(session_id=session_id, command=command, payload=payload)
            recorded = True
            return payload
        except RuntimeError as exc:
            budget.record(
                session_id=session_id, command=command, payload={"ok": False, "error": str(exc), "attempt": attempt}
            )
            recorded = True
            raise
        finally:
            if not recorded:
                budget.release()


def _run_delegated_task_raw(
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
    started_at = time.time()
    t0 = time.monotonic()

    code, out, err = _run(
        [bash, run_sh, "session-init", "--session", session_id],
        cwd=repo,
        timeout=SETUP_TIMEOUT_SECONDS,
    )
    init_res = _parse_json_tail(out)
    if code != 0 or not init_res or not init_res.get("ok"):
        raise RuntimeError(f"session-init failed ({code}): {out} {err}")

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
        after_rows = _read_usage_rows(repo)
        signal = codex_sandbox_signal(repo, started_at)
        return {
            "ok": False,
            "error": f"delegated {command} failed ({code}): {out} {err}",
            "wall_seconds": wall_seconds,
            "usage": after_rows[-1] if len(after_rows) > before_rows else {},
            "sandbox_signal": signal,
            "sandbox_suspected": sandbox_suspected_from_signal(signal),
            "sidecar_read": codex_sidecar_read(repo, started_at, session_id),
            **_failure_meta(pointer),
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
    signal = codex_sandbox_signal(repo, started_at)
    return {
        "ok": bool(result_data.get("ok")),
        "content": result_data.get("content") or "",
        "meta": result_data.get("meta") or {},
        "digest": result_data.get("digest") or {},
        "evidence_ref": result_data.get("evidence_ref") or {},
        "usage": usage_row,
        "wall_seconds": wall_seconds,
        "sandbox_signal": signal,
        "sandbox_suspected": sandbox_suspected_from_signal(signal),
        "sidecar_read": codex_sidecar_read(repo, started_at, session_id),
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
        "reuse_outcome": str(usage.get("reuse_outcome") or "unknown"),
        "provider_resumed": bool(meta.get("resumed") or usage.get("provider_resumed")),
        "certified_citations": grade["certified_citations"],
        "total_citations": grade["total_citations"],
        "sandbox_suspected": run_payload.get("sandbox_suspected"),
        "sandbox_signal": run_payload.get("sandbox_signal"),
        "sidecar_read": run_payload.get("sidecar_read"),
        "attempt": int(run_payload.get("attempt") or 0),
        "task_digest": task_digest(task),
    }


def task_digest(task: ExpTask) -> str:
    """Short hash of what a task asks and how it is graded, to check two runs posed the same task."""
    spec = json.dumps(
        [task.command, task.prompt, list(task.expected_files), [list(g) for g in task.signal_groups], task.kind],
        ensure_ascii=False,
    )
    return hashlib.sha256(spec.encode("utf-8")).hexdigest()[:16]


def _sandbox_degraded(row: dict) -> bool:
    signal = str(row.get("sandbox_signal") or "")
    if signal == "shell_fallback":
        return True
    return row.get("ok") is False and signal == "launch_failed"


def _is_row_ok(row: dict) -> bool:
    return row.get("ok") is not False


def _is_row_hit(row: dict) -> bool:
    return _is_row_ok(row) and (
        bool(row.get("evidence_reused")) or str(row.get("reuse_outcome") or "") == "hit"
    )


def _aggregate_rows(rows: list[dict], *, include_breakdown: bool = False) -> dict:
    """Aggregate accuracy, coverage, latency, tokens, and reuse metrics for a set of task rows."""
    n = len(rows) or 1
    ok_rows = [r for r in rows if _is_row_ok(r)]
    hit_rows = [r for r in ok_rows if _is_row_hit(r)]
    active_rows = [r for r in ok_rows if not _is_row_hit(r)]
    active_n = len(active_rows)
    active_dur = round(sum(float(r.get("duration_seconds") or 0.0) for r in active_rows), 2)
    active_in = sum(int(r.get("input_tokens") or 0) for r in active_rows)
    active_cached = sum(int(r.get("cached_input_tokens") or 0) for r in active_rows)
    active_out = sum(int(r.get("output_tokens") or 0) for r in active_rows)
    active_reason = sum(int(r.get("reasoning_tokens") or 0) for r in active_rows)
    out: dict = {
        "tasks": len(rows),
        "passed": sum(1 for r in rows if r.get("passed")),
        "pass_rate": round(sum(1 for r in rows if r.get("passed")) / n, 4),
        "pass_rate_ci95": list(wilson_interval(sum(1 for r in rows if r.get("passed")), len(rows))),
        "ok_calls": len(ok_rows),
        "failed_calls": len(rows) - len(ok_rows),
        # Pass rate over calls that returned (`ok`), so a provider/sandbox failure is not read
        # as a wrong answer; `passed` above keeps every task in the denominator.
        "passed_of_ok": sum(1 for r in ok_rows if r.get("passed")),
        "pass_rate_of_ok": round(sum(1 for r in ok_rows if r.get("passed")) / len(ok_rows), 4) if ok_rows else 0.0,
        "sandbox_suspected_tasks": sum(1 for r in rows if r.get("sandbox_suspected") is True),
        # Degraded: the shell fell back outside the workspace, or the call failed with any sign.
        # A launch failure the call recovered from is counted in `sandbox_signals` only.
        "sandbox_degraded_tasks": sum(1 for r in rows if _sandbox_degraded(r)),
        "sandbox_signals": dict(
            sorted(Counter(str(r["sandbox_signal"]) for r in rows if _ident(r.get("sandbox_signal"))).items())
        ),
        "retried_tasks": sum(1 for r in rows if int(r.get("attempt") or 0) > 0),
        # Whether codex read Exoma's sidecar files (None for other providers: not counted).
        "sidecar_read_tasks": sum(1 for r in rows if r.get("sidecar_read") == "read"),
        "sidecar_unread_tasks": sum(1 for r in rows if r.get("sidecar_read") == "unread"),
        # `empty`: the call's sidecars carried nothing (or none were found for its session);
        # in a memory/knowledge arm a high count means the check saw nothing to verify.
        "sidecar_empty_tasks": sum(1 for r in rows if r.get("sidecar_read") == "empty"),
        "reuse_hit_calls": len(hit_rows),
        "active_llm_calls": active_n,
        "mean_signal_score": round(statistics.mean(float(r.get("signal_score") or 0.0) for r in rows), 4) if rows else 0.0,
        "mean_file_coverage": round(statistics.mean(float(r.get("file_coverage") or 0.0) for r in rows), 4) if rows else 0.0,
        "mean_duration_seconds": round(statistics.mean(float(r.get("duration_seconds") or 0.0) for r in rows), 2) if rows else 0.0,
        "total_duration_seconds": round(sum(float(r.get("duration_seconds") or 0.0) for r in rows), 2),
        "active_duration_seconds": active_dur,
        "mean_active_duration_seconds": round(active_dur / active_n, 2) if active_n else 0.0,
        "total_input_tokens": sum(int(r.get("input_tokens") or 0) for r in rows),
        "total_cached_input_tokens": sum(int(r.get("cached_input_tokens") or 0) for r in rows),
        "total_output_tokens": sum(int(r.get("output_tokens") or 0) for r in rows),
        "total_reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in rows),
        "active_input_tokens": active_in,
        "active_cached_input_tokens": active_cached,
        "active_output_tokens": active_out,
        "active_reasoning_tokens": active_reason,
        "mean_active_input_tokens": round(active_in / active_n, 1) if active_n else 0.0,
        "facts_injected_total": sum(int(r.get("facts_injected") or 0) for r in rows),
        "evidence_reused_count": sum(1 for r in rows if r.get("evidence_reused")),
        "provider_resumed_count": sum(1 for r in rows if r.get("provider_resumed")),
        "certified_citations_total": sum(int(r.get("certified_citations") or 0) for r in rows),
        "total_citations_total": sum(int(r.get("total_citations") or 0) for r in rows),
        "reuse_outcomes": dict(sorted(Counter(str(r.get("reuse_outcome") or "unknown") for r in rows).items())),
    }
    if include_breakdown:
        grouped: dict[str, list[dict]] = {}
        for row in rows:
            grouped.setdefault(str(row.get("kind") or "unknown"), []).append(row)
        out["by_kind"] = {
            kind: _aggregate_rows(kind_rows, include_breakdown=False)
            for kind, kind_rows in sorted(grouped.items())
        }
    return out


def summarize_results(arm_runs: dict[str, list[dict]]) -> dict[str, dict]:
    """Aggregate per-arm accuracy, latency, token cost, and sidecar usage."""
    return {
        arm: _aggregate_rows(rows, include_breakdown=True)
        for arm, rows in arm_runs.items()
    }


def format_summary_table(summary: dict[str, dict]) -> str:
    lines = [
        "| Arm | Passed | OK | Signal | FileCov | Mean Sec | Input Tok | ActiveIn/Call | Cached Tok | Output Tok | Facts Inj | Ev Reused | Resumed |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm, s in summary.items():
        ok_n = s.get("ok_calls", s["tasks"])
        lines.append(
            f"| {arm} | {s['passed']}/{s['tasks']} | {ok_n}/{s['tasks']} | {s['mean_signal_score']:.2f} | "
            f"{s.get('mean_file_coverage', 0.0):.2f} | "
            f"{s['mean_duration_seconds']:.1f} | {s['total_input_tokens']} | "
            f"{s.get('mean_active_input_tokens', 0.0):.0f} | "
            f"{s['total_cached_input_tokens']} | {s['total_output_tokens']} | "
            f"{s['facts_injected_total']} | {s['evidence_reused_count']} | "
            f"{s.get('provider_resumed_count', 0)} |"
        )
    return "\n".join(lines)


def _pool_summary_buckets(buckets: list[dict], *, include_breakdown: bool = True) -> dict:
    """Pool already-aggregated `_aggregate_rows` dicts across projects or batches."""
    tasks = sum(int(b.get("tasks") or 0) for b in buckets)
    passed = sum(int(b.get("passed") or 0) for b in buckets)
    denom = tasks or 1
    ok_calls = sum(int(b.get("ok_calls", b.get("tasks") or 0)) for b in buckets)
    failed_calls = sum(int(b.get("failed_calls") or 0) for b in buckets)
    reuse_hit_calls = sum(int(b.get("reuse_hit_calls", b.get("evidence_reused_count") or 0)) for b in buckets)
    active_calls = sum(
        int(
            b.get(
                "active_llm_calls",
                max(
                    0,
                    int(b.get("ok_calls", b.get("tasks") or 0))
                    - int(b.get("reuse_hit_calls", b.get("evidence_reused_count") or 0)),
                ),
            )
        )
        for b in buckets
    )
    total_dur = round(sum(float(b.get("total_duration_seconds") or 0.0) for b in buckets), 2)
    active_dur = round(
        sum(float(b.get("active_duration_seconds", b.get("total_duration_seconds") or 0.0)) for b in buckets), 2
    )
    active_in = sum(int(b.get("active_input_tokens", b.get("total_input_tokens") or 0)) for b in buckets)
    active_cached = sum(
        int(b.get("active_cached_input_tokens", b.get("total_cached_input_tokens") or 0)) for b in buckets
    )
    active_out = sum(int(b.get("active_output_tokens", b.get("total_output_tokens") or 0)) for b in buckets)
    active_reason = sum(int(b.get("active_reasoning_tokens", b.get("total_reasoning_tokens") or 0)) for b in buckets)
    outcomes: Counter[str] = Counter()
    signals: Counter[str] = Counter()
    for b in buckets:
        outcomes.update({str(k): int(v) for k, v in (b.get("reuse_outcomes") or {}).items()})
        signals.update({str(k): int(v) for k, v in (b.get("sandbox_signals") or {}).items()})

    out: dict = {
        "tasks": tasks,
        "passed": passed,
        "pass_rate": round(passed / denom, 4),
        "pass_rate_ci95": list(wilson_interval(passed, tasks)),
        "ok_calls": ok_calls,
        "failed_calls": failed_calls,
        # A failed call never passes, so passes over ok calls equal `passed` (also for older
        # buckets that predate these fields).
        "passed_of_ok": passed,
        "pass_rate_of_ok": round(passed / ok_calls, 4) if ok_calls else 0.0,
        "sandbox_suspected_tasks": sum(int(b.get("sandbox_suspected_tasks") or 0) for b in buckets),
        "sandbox_degraded_tasks": sum(int(b.get("sandbox_degraded_tasks") or 0) for b in buckets),
        "retried_tasks": sum(int(b.get("retried_tasks") or 0) for b in buckets),
        "sidecar_read_tasks": sum(int(b.get("sidecar_read_tasks") or 0) for b in buckets),
        "sidecar_unread_tasks": sum(int(b.get("sidecar_unread_tasks") or 0) for b in buckets),
        "sidecar_empty_tasks": sum(int(b.get("sidecar_empty_tasks") or 0) for b in buckets),
        "sandbox_signals": dict(sorted(signals.items())),
        "reuse_hit_calls": reuse_hit_calls,
        "active_llm_calls": active_calls,
        "mean_signal_score": round(
            sum(float(b.get("mean_signal_score") or 0.0) * int(b.get("tasks") or 0) for b in buckets) / denom, 4
        ) if tasks else 0.0,
        "mean_file_coverage": round(
            sum(float(b.get("mean_file_coverage") or 0.0) * int(b.get("tasks") or 0) for b in buckets) / denom, 4
        ) if tasks else 0.0,
        "mean_duration_seconds": round(total_dur / denom, 2) if tasks else 0.0,
        "total_duration_seconds": total_dur,
        "active_duration_seconds": active_dur,
        "mean_active_duration_seconds": round(active_dur / active_calls, 2) if active_calls else 0.0,
        "total_input_tokens": sum(int(b.get("total_input_tokens") or 0) for b in buckets),
        "total_cached_input_tokens": sum(int(b.get("total_cached_input_tokens") or 0) for b in buckets),
        "total_output_tokens": sum(int(b.get("total_output_tokens") or 0) for b in buckets),
        "total_reasoning_tokens": sum(int(b.get("total_reasoning_tokens") or 0) for b in buckets),
        "active_input_tokens": active_in,
        "active_cached_input_tokens": active_cached,
        "active_output_tokens": active_out,
        "active_reasoning_tokens": active_reason,
        "mean_active_input_tokens": round(active_in / active_calls, 1) if active_calls else 0.0,
        "facts_injected_total": sum(int(b.get("facts_injected_total") or 0) for b in buckets),
        "evidence_reused_count": sum(int(b.get("evidence_reused_count") or 0) for b in buckets),
        "provider_resumed_count": sum(int(b.get("provider_resumed_count") or 0) for b in buckets),
        "certified_citations_total": sum(int(b.get("certified_citations_total") or 0) for b in buckets),
        "total_citations_total": sum(int(b.get("total_citations_total") or 0) for b in buckets),
        "reuse_outcomes": dict(sorted(outcomes.items())),
    }
    if include_breakdown:
        kinds: dict[str, list[dict]] = {}
        for b in buckets:
            for kind, km in (b.get("by_kind") or {}).items():
                if isinstance(km, dict):
                    kinds.setdefault(str(kind), []).append(km)
        if kinds:
            out["by_kind"] = {
                kind: _pool_summary_buckets(kind_buckets, include_breakdown=False)
                for kind, kind_buckets in sorted(kinds.items())
            }
    return out


def summarize_checkpoint(checkpoint_path: Path, *, arms: list[str] | tuple[str, ...] = ARMS) -> dict:
    """Summarize call-level JSONL telemetry without exposing session IDs, error text, or project names."""
    rows = [
        json.loads(line)
        for line in checkpoint_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_arm: dict[str, dict] = {}
    for arm in arms:
        eval_rows = [
            r for r in rows
            if f"_{arm}_" in str(r.get("session_id") or "") and "_warm" not in str(r.get("session_id") or "")
        ]
        warm_rows = [r for r in rows if f"_{arm}_warm" in str(r.get("session_id") or "")]
        by_arm[arm] = {
            "eval": {
                "calls": len(eval_rows),
                "ok": sum(1 for r in eval_rows if r.get("ok")),
                "failed": sum(1 for r in eval_rows if not r.get("ok")),
            },
            "warmup": {
                "calls": len(warm_rows),
                "ok": sum(1 for r in warm_rows if r.get("ok")),
                "failed": sum(1 for r in warm_rows if not r.get("ok")),
            },
        }
    return {
        "total_calls": len(rows),
        "ok_calls": sum(1 for r in rows if r.get("ok")),
        "failed_calls": sum(1 for r in rows if not r.get("ok")),
        "total_wall_seconds": round(sum(float(r.get("wall_seconds") or 0.0) for r in rows), 2),
        "total_input_tokens": sum(int(r.get("input_tokens") or 0) for r in rows),
        "total_cached_input_tokens": sum(int(r.get("cached_input_tokens") or 0) for r in rows),
        "total_output_tokens": sum(int(r.get("output_tokens") or 0) for r in rows),
        "total_reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in rows),
        "failed_by_command": dict(
            sorted(Counter(str(r.get("command") or "unknown") for r in rows if not r.get("ok")).items())
        ),
        "failed_by_category": dict(
            sorted(Counter(str(r.get("error_category") or "unknown") for r in rows if not r.get("ok")).items())
        ),
        "failed_by_exoma_type": dict(
            sorted(
                Counter(
                    str(_ident(r.get("exoma_error_type")) or "unrecorded") for r in rows if not r.get("ok")
                ).items()
            )
        ),
        "sandbox_suspected_calls": sum(1 for r in rows if r.get("sandbox_suspected") is True),
        "sandbox_degraded_calls": sum(1 for r in rows if _sandbox_degraded(r)),
        "sandbox_signals": dict(
            sorted(Counter(str(r["sandbox_signal"]) for r in rows if _ident(r.get("sandbox_signal"))).items())
        ),
        "retried_calls": sum(1 for r in rows if int(r.get("attempt") or 0) > 0),
        "sidecar_read_calls": sum(1 for r in rows if r.get("sidecar_read") == "read"),
        "sidecar_unread_calls": sum(1 for r in rows if r.get("sidecar_read") == "unread"),
        "sidecar_unread_required_calls": sum(
            1 for r in rows if r.get("sidecar_read") == "unread" and r.get("sidecar_required")
        ),
        "sidecar_empty_calls": sum(1 for r in rows if r.get("sidecar_read") == "empty"),
        "sidecar_empty_required_calls": sum(
            1 for r in rows if r.get("sidecar_read") == "empty" and r.get("sidecar_required")
        ),
        "by_arm": by_arm,
    }


def exoma_build() -> dict:
    """The Exoma build this process imports: version and, for a git install, its commit."""
    try:
        dist = importlib.metadata.distribution("exoma")
    except importlib.metadata.PackageNotFoundError:
        return {"version": None, "commit": None}
    commit = None
    try:
        direct = json.loads(dist.read_text("direct_url.json") or "{}")
        commit = _ident(str((direct.get("vcs_info") or {}).get("commit_id") or "")[:12])
    except (ValueError, AttributeError):
        commit = None
    return {"version": _ident(dist.version), "commit": commit}


def source_fingerprint(src_repo: Path) -> str:
    """Short hash of what a real-project run reads from `src_repo`: HEAD, facts and knowledge.

    Two runs meant as a pair must start from the same fingerprint; the raw commit and file
    contents never leave the machine.
    """
    h = hashlib.sha256()
    try:
        h.update(_git(src_repo, "rev-parse", "HEAD").encode("utf-8"))
    except RuntimeError:
        h.update(b"no-head")
    facts = workflow_paths(src_repo)["facts_store"]
    h.update(b"\0facts\0")
    if Path(facts).is_file():
        h.update(Path(facts).read_bytes())
    kdir = knowledge_store.knowledge_dir(src_repo)
    h.update(b"\0knowledge\0")
    if kdir.is_dir():
        for path in sorted(p for p in kdir.rglob("*") if p.is_file()):
            h.update(path.relative_to(kdir).as_posix().encode("utf-8") + b"\0")
            h.update(path.read_bytes())
    return h.hexdigest()[:16]


_TASK_ROW_NUMBERS = (
    "signal_score",
    "file_coverage",
    "input_tokens",
    "cached_input_tokens",
    "output_tokens",
    "duration_seconds",
    "attempt",
)


def task_rows(rows: list[dict]) -> list[dict]:
    """Export-safe per-task rows (index, digest, outcome, cost, disruption) for paired analysis."""
    out = []
    for idx, row in enumerate(rows):
        item = {
            "index": idx,
            "task_digest": _ident(row.get("task_digest")),
            "kind": _ident(row.get("kind")),
            "ok": bool(row.get("ok")),
            "passed": bool(row.get("passed")),
            "reuse_outcome": _ident(row.get("reuse_outcome")),
            "sandbox_signal": _ident(row.get("sandbox_signal")),
            "sidecar_read": _ident(row.get("sidecar_read")),
        }
        for key in _TASK_ROW_NUMBERS:
            item[key] = row.get(key) if isinstance(row.get(key), (int, float)) else 0
        out.append(item)
    return out


def warmup_record(payload: dict | None) -> dict:
    """Export-safe warmup outcome; `valid` is false when it failed or never read its sidecars."""
    payload = payload or {}
    ok = bool(payload.get("ok"))
    sidecar = _ident(payload.get("sidecar_read"))
    return {
        "ok": ok,
        "sidecar_read": sidecar,
        "sandbox_signal": _ident(payload.get("sandbox_signal")),
        "attempt": int(payload.get("attempt") or 0),
        "valid": ok and sidecar != "unread",
    }


def merge_real_reports(report_paths: list[Path], *, checkpoint_path: Path | None = None) -> dict:
    """Merge multiple masked real-mode EXP-023 reports into one pooled report with `PA`..`PN` labels."""
    if not report_paths:
        raise ValueError("at least one report path is required for --merge")

    loaded = [json.loads(Path(p).read_text(encoding="utf-8")) for p in report_paths]
    ref_meta = {
        k: loaded[0].get(k)
        for k in ("experiment_id", "mode", "provider", "model", "effort")
    }
    if ref_meta["mode"] != "real":
        raise ValueError(f"--merge only supports real-mode reports, got mode={ref_meta['mode']!r}")

    arm_order: list[str] = list((loaded[0].get("summary") or {}).keys())
    per_project: dict[str, dict] = {}
    by_project: dict[str, dict] = {}
    arm_buckets: dict[str, list[dict]] = {arm: [] for arm in arm_order}
    proj_idx = 0
    # Reports from different Exoma builds must never pool. Reports that predate the stamp
    # (none carries `exoma`) may still merge among themselves.
    builds = {json.dumps(rep.get("exoma"), sort_keys=True) for rep in loaded}
    if len(builds) > 1:
        raise ValueError("refusing to merge reports from different or unrecorded Exoma builds")

    for idx, rep in enumerate(loaded):
        for k in ("experiment_id", "mode", "provider", "model", "effort"):
            if rep.get(k) != ref_meta[k]:
                raise ValueError(
                    f"incompatible {k} in report #{idx + 1}: {rep.get(k)!r} != {ref_meta[k]!r}"
                )
        proj_map = rep.get("per_project")
        if not isinstance(proj_map, dict) or not proj_map:
            raise ValueError(f"report #{idx + 1} has no per_project summaries")
        if list((rep.get("summary") or {}).keys()) != arm_order:
            raise ValueError(f"report #{idx + 1} has mismatched arms: {list((rep.get('summary') or {}).keys())}")

        details = rep.get("by_project") if isinstance(rep.get("by_project"), dict) else {}
        for old_label, proj_entry in proj_map.items():
            proj_summary = proj_entry.get("summary") if isinstance(proj_entry, dict) and "summary" in proj_entry else proj_entry
            if not isinstance(proj_summary, dict):
                raise ValueError(f"report #{idx + 1} has invalid per_project summary")
            new_label = f"P{metrics.project_letters(proj_idx)}"
            proj_idx += 1
            per_project[new_label] = {"summary": proj_summary}
            if isinstance(details.get(old_label), dict):
                by_project[new_label] = details[old_label]
            for arm in arm_order:
                arm_buckets[arm].append(proj_summary[arm])

    merged_summary = {arm: _pool_summary_buckets(buckets, include_breakdown=True) for arm, buckets in arm_buckets.items()}
    merged: dict = {
        "experiment_id": str(ref_meta["experiment_id"] or "EXP-023"),
        "mode": "real",
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "provider": str(ref_meta["provider"] or "unknown"),
        "model": str(ref_meta["model"] or "unknown"),
        "effort": str(ref_meta["effort"] or "default"),
        "projects_count": proj_idx,
        "per_project": per_project,
        "summary": merged_summary,
    }
    if loaded[0].get("exoma") is not None:
        merged["exoma"] = loaded[0]["exoma"]
    if by_project:
        merged["by_project"] = by_project
    if checkpoint_path is not None:
        merged["call_accounting"] = summarize_checkpoint(checkpoint_path, arms=arm_order)
    return merged


def build_export_report(report: dict) -> dict:
    """Return a sanitized, path-free, identifier-safe view suitable for `metrics.write_export`."""
    out: dict = {
        "experiment_id": str(report.get("experiment_id") or "EXP-023"),
        "mode": str(report.get("mode") or "synthetic"),
        "timestamp": str(report.get("timestamp") or ""),
        "provider": str(report.get("provider") or "unknown"),
        "model": str(report.get("model") or "unknown"),
        "effort": str(report.get("effort") or "default"),
        "projects_count": int(report.get("projects_count") or 1),
        "summary": report.get("summary") or {},
    }
    if isinstance(report.get("per_project"), dict):
        out["per_project"] = {
            label: proj.get("summary") or {}
            for label, proj in report["per_project"].items()
        }
    if isinstance(report.get("call_accounting"), dict):
        out["call_accounting"] = report["call_accounting"]
    if isinstance(report.get("exoma"), dict):
        out["exoma"] = report["exoma"]
    if isinstance(report.get("by_project"), dict):
        out["by_project"] = report["by_project"]
    return out


# Arms whose memory/knowledge reaches the second agent only through Exoma's sidecar files.
KNOWLEDGE_ARMS = ("memory", "full-knowledge")


def _pair_exclusion(arm: str, row_a: dict, row_b: dict, warm_a: dict | None, warm_b: dict | None) -> str | None:
    """Why a task pair cannot be compared (first reason that applies), or None when it can.

    A codex `shell_fallback` (some commands ran outside the workspace and were refused) is not
    a reason: such a call still returned and, in memory/knowledge arms, read its sidecars. It is
    a covariate instead, reported through the `without_shell_fallback` sensitivity subset.
    """
    if not (row_a.get("ok") and row_b.get("ok")):
        return "failed_call"
    if arm in KNOWLEDGE_ARMS:
        if "unread" in (row_a.get("sidecar_read"), row_b.get("sidecar_read")):
            return "sidecar_unread"
        if not ((warm_a or {}).get("valid") and (warm_b or {}).get("valid")):
            return "warmup_invalid"
    return None


def sign_test_p(wins: int, losses: int) -> float:
    """Two-sided exact sign test over discordant pairs (ties dropped)."""
    n = wins + losses
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(wins, losses) + 1)) / 2**n
    return round(min(1.0, 2 * tail), 4)


def _shell_fallback_pair(row_a: dict, row_b: dict) -> bool:
    return "shell_fallback" in (row_a.get("sandbox_signal"), row_b.get("sandbox_signal"))


def _pair_stats(valid: list[tuple[dict, dict]]) -> dict:
    """Pass counts, discordant pairs, sign test and mean deltas (B - A) over compared pairs."""
    a_only = sum(1 for a, b in valid if a.get("passed") and not b.get("passed"))
    b_only = sum(1 for a, b in valid if b.get("passed") and not a.get("passed"))

    def mean_delta(key: str) -> float:
        if not valid:
            return 0.0
        return round(statistics.mean(float(b.get(key) or 0) - float(a.get(key) or 0) for a, b in valid), 4)

    return {
        "valid_pairs": len(valid),
        "a_passed": sum(1 for a, _ in valid if a.get("passed")),
        "b_passed": sum(1 for _, b in valid if b.get("passed")),
        "a_only_passed": a_only,
        "b_only_passed": b_only,
        "concordant": len(valid) - a_only - b_only,
        "sign_test_p": sign_test_p(b_only, a_only),
        "mean_delta_signal_score": mean_delta("signal_score"),
        "mean_delta_file_coverage": mean_delta("file_coverage"),
        "mean_delta_input_tokens": mean_delta("input_tokens"),
        "mean_delta_duration_seconds": mean_delta("duration_seconds"),
    }


def _summarize_pairs(items: list[tuple[dict, dict, str | None]]) -> dict:
    valid = [(a, b) for a, b, reason in items if reason is None]
    clean = [(a, b) for a, b in valid if not _shell_fallback_pair(a, b)]
    return {
        "pairs": len(items),
        "excluded": dict(sorted(Counter(reason for _, _, reason in items if reason).items())),
        **_pair_stats(valid),
        # Covariate: compared pairs where either side's shell fell back outside the workspace,
        # per side, and the same statistics over the pairs where neither did.
        "shell_fallback_pairs": len(valid) - len(clean),
        "a_shell_fallback": sum(1 for a, _ in valid if a.get("sandbox_signal") == "shell_fallback"),
        "b_shell_fallback": sum(1 for _, b in valid if b.get("sandbox_signal") == "shell_fallback"),
        "without_shell_fallback": _pair_stats(clean),
        # Compared pairs whose sidecar check saw nothing to verify, per side.
        "a_sidecar_empty": sum(1 for a, _ in valid if a.get("sidecar_read") == "empty"),
        "b_sidecar_empty": sum(1 for _, b in valid if b.get("sidecar_read") == "empty"),
    }


def compare_paired_reports(path_a: Path, path_b: Path) -> dict:
    """Pair two real-mode reports task by task: same tasks and sources, different Exoma builds.

    Refuses unless both reports carry the same experiment settings, an Exoma build stamp each
    (different commits), per-project task rows, equal source fingerprints and matching task
    digests. A pair is compared only when both calls returned and, for memory/knowledge arms,
    both read their sidecars after a valid warmup; excluded pairs are counted by reason. Pairs
    where a codex shell fell back outside the workspace stay in, are counted per side, and are
    left out of the `without_shell_fallback` sensitivity figures. Deltas are B minus A.
    """
    rep_a = json.loads(Path(path_a).read_text(encoding="utf-8"))
    rep_b = json.loads(Path(path_b).read_text(encoding="utf-8"))
    for key in ("experiment_id", "mode", "provider", "model", "effort"):
        if rep_a.get(key) != rep_b.get(key):
            raise ValueError(f"--compare: {key} differs: {rep_a.get(key)!r} != {rep_b.get(key)!r}")
    if rep_a.get("mode") != "real":
        raise ValueError("--compare only supports real-mode reports")
    build_a, build_b = rep_a.get("exoma"), rep_b.get("exoma")
    if not (isinstance(build_a, dict) and build_a.get("commit") and isinstance(build_b, dict) and build_b.get("commit")):
        raise ValueError("--compare: both reports need an Exoma build stamp (re-run with this harness)")
    if build_a["commit"] == build_b["commit"]:
        raise ValueError("--compare: both reports come from the same Exoma build")
    proj_a, proj_b = rep_a.get("by_project"), rep_b.get("by_project")
    if not (isinstance(proj_a, dict) and proj_a and isinstance(proj_b, dict) and proj_b):
        raise ValueError("--compare: both reports need per-task rows (by_project)")
    if set(proj_a) != set(proj_b):
        raise ValueError(f"--compare: project labels differ: {sorted(proj_a)} != {sorted(proj_b)}")

    arm_items: dict[str, list] = {}
    per_project: dict[str, dict] = {}
    for label in sorted(proj_a):
        det_a, det_b = proj_a[label], proj_b[label]
        fp = det_a.get("source_fingerprint")
        if not fp or fp != det_b.get("source_fingerprint"):
            raise ValueError(f"--compare: {label} source fingerprint differs or is missing")
        rows_a, rows_b = det_a.get("task_rows") or {}, det_b.get("task_rows") or {}
        if set(rows_a) != set(rows_b):
            raise ValueError(f"--compare: {label} arms differ: {sorted(rows_a)} != {sorted(rows_b)}")
        per_project[label] = {}
        for arm in rows_a:
            list_a, list_b = rows_a[arm], rows_b[arm]
            if len(list_a) != len(list_b):
                raise ValueError(f"--compare: {label}/{arm} task counts differ")
            items = []
            for row_a, row_b in zip(list_a, list_b):
                digest = row_a.get("task_digest")
                if not digest or digest != row_b.get("task_digest"):
                    raise ValueError(f"--compare: {label}/{arm} task #{row_a.get('index')} differs between reports")
                reason = _pair_exclusion(
                    arm, row_a, row_b, (det_a.get("warmup") or {}).get(arm), (det_b.get("warmup") or {}).get(arm)
                )
                items.append((row_a, row_b, reason))
            per_project[label][arm] = _summarize_pairs(items)
            arm_items.setdefault(arm, []).extend(items)

    return {
        "experiment_id": str(rep_a.get("experiment_id") or "EXP-023"),
        "mode": "paired",
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "provider": str(rep_a.get("provider") or "unknown"),
        "model": str(rep_a.get("model") or "unknown"),
        "effort": str(rep_a.get("effort") or "default"),
        "a": build_a,
        "b": build_b,
        "projects_count": len(per_project),
        "by_arm": {arm: _summarize_pairs(items) for arm, items in arm_items.items()},
        "per_project": per_project,
    }


def format_paired_table(report: dict) -> str:
    a, b = report.get("a") or {}, report.get("b") or {}
    header = (
        "| Arm | Valid/Pairs | Excluded | Pass A | Pass B | A only | B only | Sign p | dSignal | dCov | dInTok |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    )

    def row(arm: str, s: dict, pairs: int, excluded: str) -> str:
        return (
            f"| {arm} | {s['valid_pairs']}/{pairs} | {excluded} | {s['a_passed']} | {s['b_passed']} | "
            f"{s['a_only_passed']} | {s['b_only_passed']} | {s['sign_test_p']} | {s['mean_delta_signal_score']:+.3f} | "
            f"{s['mean_delta_file_coverage']:+.3f} | {s['mean_delta_input_tokens']:+.0f} |"
        )

    by_arm = report.get("by_arm") or {}
    lines = [
        f"A = Exoma {a.get('version')} ({a.get('commit')}), B = Exoma {b.get('version')} ({b.get('commit')}); deltas are B - A",
        "",
        "All compared pairs:",
        *header,
    ]
    for arm, s in by_arm.items():
        lines.append(row(arm, s, s["pairs"], ", ".join(f"{k}={v}" for k, v in s["excluded"].items()) or "-"))
    lines += ["", "Sensitivity, pairs without a codex shell fallback on either side:", *header]
    for arm, s in by_arm.items():
        lines.append(
            row(arm, s["without_shell_fallback"], s["valid_pairs"], f"shell_fallback={s['shell_fallback_pairs']} (A {s['a_shell_fallback']}, B {s['b_shell_fallback']})")
        )
    return "\n".join(lines)


def run_dry_check(
    *,
    mode: str = "synthetic",
    provider: str,
    model: str,
    effort: str | None,
    projects_root: Path | None = None,
    projects: list[str] | None = None,
    max_projects: int = 3,
    tasks_per_project: int = 3,
    tasks_file: Path | None = None,
) -> dict:
    """Verify corpus/snapshots, arm isolation, and knowledge retrieval without provider calls."""
    if mode == "real":
        root = projects_root or REPO_ROOT.parent
        discovered = discover_real_projects(
            root,
            names=projects,
            max_projects=max_projects,
            require_knowledge=tasks_file is None,
        )
        per_project: dict[str, dict] = {}
        raw_names: list[str] = []
        with tempfile.TemporaryDirectory(prefix="aw-kexp-real-dry-", dir=workspace_root()) as tmp:
            for label, src_repo in discovered:
                raw_names.append(src_repo.name)
                base_snap = Path(tmp) / label / "_base"
                base_snap.mkdir(parents=True, exist_ok=True)
                base_meta = _create_base_real_snapshot(src_repo, base_snap)
                arm_info: dict[str, dict] = {}
                derived_tasks: list[ExpTask] = []
                for arm in ARMS:
                    arm_dir = Path(tmp) / label / arm
                    arm_dir.mkdir(parents=True, exist_ok=True)
                    snap = snapshot_real_repo(
                        src_repo,
                        arm_dir,
                        arm=arm,
                        provider=provider,
                        model=model,
                        effort=effort,
                        base_snapshot=base_snap,
                        base_meta=base_meta,
                    )
                    if arm == "full-knowledge":
                        if tasks_file:
                            _, derived_tasks = load_custom_tasks(
                                tasks_file, label=label, raw_name=src_repo.name
                            )
                        else:
                            _, derived_tasks = build_tasks_from_knowledge(
                                arm_dir, max_tasks=tasks_per_project
                            )
                        probe = derived_tasks[0].prompt if derived_tasks else "invariants"
                        loaded = knowledge_retrieve.load_relevant(
                            arm_dir, probe, production_ref="main", limit=3
                        )
                        docs_loaded = len(loaded)
                    else:
                        docs_loaded = len(knowledge_store.list_docs(arm_dir))
                    arm_info[arm] = {
                        **snap,
                        "knowledge_docs_loaded": docs_loaded,
                        "facts_exists": workflow_paths(arm_dir)["facts_store"].is_file(),
                    }
                per_project[label] = {
                    "tasks_derived": len(derived_tasks),
                    "arms": arm_info,
                }
        return {
            "dry_run": True,
            "mode": "real",
            "provider": provider,
            "model": model,
            "projects_count": len(per_project),
            "per_project": per_project,
            "_raw_names": raw_names,
        }

    results: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="aw-kexp-dry-", dir=workspace_root()) as tmp:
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
    return {"dry_run": True, "mode": "synthetic", "provider": provider, "model": model, "arms": results}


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
    """Execute selected synthetic arms unattended and return full metrics + summary."""
    bash = osutil.find_bash()
    if not bash:
        raise RuntimeError("Git Bash executable not found via exoma.utils.osutil.find_bash()")

    tmp_ctx = None if keep_workspaces else tempfile.TemporaryDirectory(prefix="aw-kexp-", dir=workspace_root())
    base_dir = Path(tempfile.mkdtemp(prefix="aw-kexp-", dir=workspace_root())) if keep_workspaces else Path(tmp_ctx.name)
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
                for idx, task in enumerate(tasks):
                    # Isolate each eval task session so provider thread continuation does not confound sidecar effects.
                    eval_sid = f"main_exp_{arm}_eval_{idx}"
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
        "mode": "synthetic",
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "provider": provider,
        "model": model,
        "effort": effort or "default",
        "projects_count": 1,
        "workspace_dir": str(base_dir) if keep_workspaces else None,
        "warmup": warmup_meta,
        "runs": arm_runs,
        "summary": summary,
    }


def _reset_facts_after_warmup(src_repo: Path, dest_repo: Path) -> int:
    """Clear warmup-ingested facts and restore sanitized source facts so `known_facts` hashes stay steady."""
    facts_path = workflow_paths(dest_repo)["facts_store"]
    if facts_path.is_file():
        facts_path.unlink()
    return _copy_sanitized_facts(src_repo, dest_repo)


def run_real_experiment(
    *,
    projects_root: Path,
    projects: list[str] | None,
    max_projects: int,
    tasks_per_project: int,
    tasks_file: Path | None,
    arms: list[str],
    provider: str,
    model: str,
    effort: str | None,
    timeout: float,
    keep_workspaces: bool,
    isolate_warmup_facts: bool = True,
) -> tuple[dict, list[str], dict[str, str]]:
    """Run masked 3-arm comparison across real local repositories.

    Returns `(masked_report, raw_project_names, label_to_raw_name)`.
    """
    bash = osutil.find_bash()
    if not bash:
        raise RuntimeError("Git Bash executable not found via exoma.utils.osutil.find_bash()")

    discovered = discover_real_projects(
        projects_root,
        names=projects,
        max_projects=max_projects,
        require_knowledge=tasks_file is None,
    )
    raw_names = [path.name for _, path in discovered]
    label_map = {label: path.name for label, path in discovered}

    tmp_ctx = None if keep_workspaces else tempfile.TemporaryDirectory(prefix="aw-kexp-real-", dir=workspace_root())
    base_dir = Path(tempfile.mkdtemp(prefix="aw-kexp-real-", dir=workspace_root())) if keep_workspaces else Path(tmp_ctx.name)
    pooled_runs: dict[str, list[dict]] = {arm: [] for arm in arms}
    per_project: dict[str, dict] = {}
    by_project: dict[str, dict] = {}

    try:
        for label, src_repo in discovered:
            print(f"[EXP-023] snapshotting {label}...", file=sys.stderr, flush=True)
            # Build sanitized snapshot once per real project, then clone quickly per arm.
            base_snap = base_dir / label / "_base"
            base_snap.mkdir(parents=True, exist_ok=True)
            fingerprint = source_fingerprint(src_repo)
            base_meta = _create_base_real_snapshot(src_repo, base_snap)
            probe_dir = base_dir / label / "_probe"
            probe_dir.mkdir(parents=True, exist_ok=True)
            snapshot_real_repo(
                src_repo,
                probe_dir,
                arm="full-knowledge",
                provider=provider,
                model=model,
                effort=effort,
                base_snapshot=base_snap,
                base_meta=base_meta,
            )
            if tasks_file:
                warmup_task, tasks = load_custom_tasks(
                    tasks_file, label=label, raw_name=src_repo.name
                )
            else:
                warmup_task, tasks = build_tasks_from_knowledge(
                    probe_dir, max_tasks=tasks_per_project
                )

            proj_runs: dict[str, list[dict]] = {arm: [] for arm in arms}
            warmups: dict[str, dict] = {}
            for arm in arms:
                print(f"[EXP-023] {label} arm={arm} ({len(tasks)} tasks)...", file=sys.stderr, flush=True)
                if arm == "baseline":
                    for idx, task in enumerate(tasks):
                        ws = base_dir / label / f"baseline_{idx}"
                        ws.mkdir(parents=True, exist_ok=True)
                        snapshot_real_repo(
                            src_repo,
                            ws,
                            arm=arm,
                            provider=provider,
                            model=model,
                            effort=effort,
                            base_snapshot=base_snap,
                            base_meta=base_meta,
                        )
                        sid = f"main_exp_{label}_baseline_{idx}"
                        payload = run_delegated_task(
                            ws, bash, session_id=sid, command=task.command, prompt=task.prompt, timeout=timeout
                        )
                        grade = grade_response(ws, task, payload)
                        row = _extract_metrics(task, payload, grade)
                        proj_runs[arm].append(row)
                        pooled_runs[arm].append(row)
                else:
                    ws = base_dir / label / arm
                    ws.mkdir(parents=True, exist_ok=True)
                    snapshot_real_repo(
                        src_repo,
                        ws,
                        arm=arm,
                        provider=provider,
                        model=model,
                        effort=effort,
                        base_snapshot=base_snap,
                        base_meta=base_meta,
                    )
                    w_sid = f"main_exp_{label}_{arm}_warm"
                    # Memory/knowledge arms reach the second agent only through sidecar files, so
                    # a call that never read them is repeated (state restored) before it counts.
                    w_payload = run_delegated_task(
                        ws,
                        bash,
                        session_id=w_sid,
                        command=warmup_task[0],
                        prompt=warmup_task[1],
                        timeout=timeout,
                        require_sidecar=True,
                    )
                    warmups[arm] = warmup_record(w_payload)
                    if isolate_warmup_facts:
                        _reset_facts_after_warmup(src_repo, ws)
                    for idx, task in enumerate(tasks):
                        # Isolate each eval task session so provider thread continuation does not confound sidecar effects.
                        eval_sid = f"main_exp_{label}_{arm}_eval_{idx}"
                        payload = run_delegated_task(
                            ws,
                            bash,
                            session_id=eval_sid,
                            command=task.command,
                            prompt=task.prompt,
                            timeout=timeout,
                            require_sidecar=True,
                        )
                        grade = grade_response(ws, task, payload)
                        row = _extract_metrics(task, payload, grade)
                        proj_runs[arm].append(row)
                        pooled_runs[arm].append(row)

            per_project[label] = {
                "runs": proj_runs,
                "summary": summarize_results(proj_runs),
            }
            by_project[label] = {
                "source_fingerprint": fingerprint,
                "task_rows": {arm: task_rows(rows) for arm, rows in proj_runs.items()},
                "warmup": warmups,
            }
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()

    report = {
        "experiment_id": "EXP-023",
        "mode": "real",
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "provider": provider,
        "model": model,
        "effort": effort or "default",
        "exoma": exoma_build(),
        "projects_count": len(discovered),
        "per_project": per_project,
        "by_project": by_project,
        "summary": summarize_results(pooled_runs),
    }
    return report, raw_names, label_map


def main(argv: list[str] | None = None) -> int:
    defaults = resolve_provider_config()
    parser = argparse.ArgumentParser(description="Run 3-arm fact/evidence/project-knowledge experiment (EXP-023)")
    parser.add_argument("--mode", choices=("synthetic", "real"), default=None, help="experiment mode (default: synthetic, or real if --projects/--projects-root set)")
    parser.add_argument("--projects-root", type=Path, default=None, help="directory containing real projects (default: parent of repo)")
    parser.add_argument("--projects", default="", help="comma-separated real project directory names (never persisted in reports)")
    parser.add_argument("--max-projects", type=int, default=3, help="max auto-discovered real projects (default: 3)")
    parser.add_argument("--tasks-per-project", type=int, default=3, help="max auto-derived tasks per real project (default: 3)")
    parser.add_argument("--tasks-file", type=Path, default=None, help="optional local gitignored JSON defining per-project tasks")
    parser.add_argument("--provider", default=defaults["provider"], help=f"provider CLI (default: {defaults['provider']})")
    parser.add_argument("--model", default=defaults["model"], help=f"model id (default: {defaults['model']})")
    parser.add_argument("--effort", default=defaults["effort"], help=f"reasoning effort (default: {defaults['effort']})")
    parser.add_argument("--arms", default=",".join(ARMS), help="comma-separated arms (default: baseline,memory,full-knowledge)")
    parser.add_argument("--tasks", default="", help="optional comma-separated task ids for synthetic mode")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS, help="seconds per delegated call")
    parser.add_argument("--keep-workspaces", action="store_true", help="keep temp workspaces for inspection")
    parser.add_argument(
        "--keep-warmup-facts",
        action="store_true",
        help="retain facts newly ingested during warmup before eval (default: reset facts.jsonl to pre-warmup snapshot)",
    )
    add_budget_args(parser)
    parser.add_argument("--dry-run", action="store_true", help="verify setup/knowledge/grader locally without provider calls")
    parser.add_argument("--merge", nargs="+", type=Path, default=None, help="merge real-mode JSON reports offline without provider calls")
    parser.add_argument(
        "--compare",
        nargs=2,
        type=Path,
        default=None,
        metavar=("A", "B"),
        help="pair two real-mode reports from different Exoma builds task by task, offline (deltas are B - A)",
    )
    parser.add_argument("--forbidden-names", default="", help="comma-separated raw project names refused by write_export during --merge/--compare")
    parser.add_argument("--show-names", action="store_true", help="print local masked-label mapping on stdout (refused with --export)")
    parser.add_argument("--export", type=Path, default=None, help="write sanitized, shareable report checked by metrics.write_export")
    parser.add_argument("--output-json", type=Path, default=None, help="local output report path (still masked for real mode)")
    args = parser.parse_args(argv)
    set_workspace_root(args.workspace_root)

    if args.export and args.show_names:
        parser.error("--export cannot be combined with --show-names")
    if not args.model:
        parser.error("no model configured in .workflow/second_agent.json and --model not supplied")

    chosen_mode = args.mode or ("real" if (args.projects_root or args.projects.strip()) else "synthetic")
    chosen_arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    invalid_arms = [a for a in chosen_arms if a not in ARMS]
    if invalid_arms or not chosen_arms:
        parser.error(f"invalid --arms {invalid_arms}; valid: {', '.join(ARMS)}")

    selected_projects = [p.strip() for p in args.projects.split(",") if p.strip()] or None
    projects_root = args.projects_root or REPO_ROOT.parent

    if args.dry_run:
        report = run_dry_check(
            mode=chosen_mode,
            provider=args.provider,
            model=args.model,
            effort=args.effort,
            projects_root=projects_root,
            projects=selected_projects,
            max_projects=args.max_projects,
            tasks_per_project=args.tasks_per_project,
            tasks_file=args.tasks_file,
        )
        raw_names = report.pop("_raw_names", [])
        if args.show_names and raw_names:
            for idx, raw in enumerate(raw_names):
                print(f"# P{metrics.project_letters(idx)} = {raw}")
        print(json.dumps(report, indent=2))
        return 0

    if args.compare:
        forbidden = [name.strip() for name in args.forbidden_names.split(",") if name.strip()]
        if selected_projects:
            forbidden.extend(p for p in selected_projects if p not in forbidden)
        report = compare_paired_reports(*args.compare)
        out_path = args.output_json or args.export or (
            REPO_ROOT / ".workflow" / "data" / "reports" / f"knowledge-exp-paired-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        metrics.write_export(report, out_path, forbidden=forbidden)
        if args.export and args.export != out_path:
            args.export.parent.mkdir(parents=True, exist_ok=True)
            metrics.write_export(report, args.export, forbidden=forbidden)
        print(format_paired_table(report))
        print(f"\nPaired report written to: {out_path}")
        return 0

    if args.merge:
        forbidden = [
            name.strip()
            for name in (args.forbidden_names.split(",") if args.forbidden_names else [])
            if name.strip()
        ]
        if selected_projects:
            forbidden.extend(p for p in selected_projects if p not in forbidden)
        report = merge_real_reports(args.merge, checkpoint_path=args.checkpoint)
        out_path = args.output_json or args.export or (
            REPO_ROOT / ".workflow" / "data" / "reports" / f"knowledge-exp-merged-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        metrics.write_export(build_export_report(report), out_path, forbidden=forbidden)
        if args.export and args.export != out_path:
            args.export.parent.mkdir(parents=True, exist_ok=True)
            metrics.write_export(build_export_report(report), args.export, forbidden=forbidden)
        print(format_summary_table(report["summary"]))
        if isinstance(report.get("call_accounting"), dict):
            ca = report["call_accounting"]
            print(f"\nCall accounting: {ca['ok_calls']}/{ca['total_calls']} ok ({ca['failed_calls']} failed)")
        print(f"\nMerged report written to: {out_path}")
        return 0

    cli_name = defaults["command"] if args.provider == defaults["provider"] else args.provider
    if not shutil.which(str(cli_name)):
        print(f"ERROR: provider CLI {cli_name!r} not found on PATH", file=sys.stderr)
        return 2

    budget = configure_budget_from_args(args)
    if chosen_mode == "real":
        est_projects = len(selected_projects) if selected_projects else args.max_projects
        tasks_total: int | None = None
        if args.tasks_file is not None and args.tasks_file.is_file():
            try:
                discovered = discover_real_projects(
                    projects_root,
                    names=selected_projects,
                    max_projects=args.max_projects,
                    require_knowledge=False,
                )
                tf_data = json.loads(args.tasks_file.read_text(encoding="utf-8"))
                if isinstance(tf_data, dict):
                    est_projects = len(discovered)
                    tasks_total = sum(
                        len((tf_data.get(path.name) or tf_data.get(label) or {}).get("tasks") or [])
                        for label, path in discovered
                    )
            except (OSError, ValueError):
                tasks_total = None
        est = estimate_real_calls(
            projects=est_projects,
            tasks_per_project=args.tasks_per_project,
            arms=chosen_arms,
            tasks_total=tasks_total,
        )
        print(f"[EXP-023] preflight estimate: ~{est} delegated calls (upper bound; projects={est_projects})", file=sys.stderr, flush=True)
        if args.max_calls is not None and est > args.max_calls:
            print(f"[EXP-023] WARNING: estimate {est} exceeds --max-calls {args.max_calls}; run will stop early", file=sys.stderr, flush=True)

    raw_names: list[str] = []
    label_map: dict[str, str] = {}
    if chosen_mode == "real":
        report, raw_names, label_map = run_real_experiment(
            projects_root=projects_root,
            projects=selected_projects,
            max_projects=args.max_projects,
            tasks_per_project=args.tasks_per_project,
            tasks_file=args.tasks_file,
            arms=chosen_arms,
            provider=args.provider,
            model=args.model,
            effort=args.effort,
            timeout=args.timeout,
            keep_workspaces=args.keep_workspaces,
            isolate_warmup_facts=not args.keep_warmup_facts,
        )
    else:
        chosen_tasks = list(EVAL_TASKS)
        if args.tasks.strip():
            wanted = {t.strip() for t in args.tasks.split(",") if t.strip()}
            chosen_tasks = [t for t in EVAL_TASKS if t.task_id in wanted]
            if not chosen_tasks:
                parser.error(f"no matching tasks in {wanted}")
        report = run_experiment(
            arms=chosen_arms,
            tasks=chosen_tasks,
            provider=args.provider,
            model=args.model,
            effort=args.effort,
            timeout=args.timeout,
            keep_workspaces=args.keep_workspaces,
            isolate_warmup_facts=not args.keep_warmup_facts,
        )

    out_path = args.output_json or (
        REPO_ROOT / ".workflow" / "data" / "reports" / f"knowledge-exp-{chosen_mode}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if chosen_mode == "real":
        # Validate even local real-mode reports with write_export so zero names/paths leak.
        metrics.write_export(build_export_report(report), out_path, forbidden=raw_names)
    else:
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.export:
        args.export.parent.mkdir(parents=True, exist_ok=True)
        metrics.write_export(build_export_report(report), args.export, forbidden=raw_names)

    if args.show_names and label_map:
        print("Local project legend (never exported):")
        for label, raw in label_map.items():
            print(f"  {label}: {raw}")
    print(format_summary_table(report["summary"]))
    if isinstance(report.get("per_project"), dict):
        for label, proj in report["per_project"].items():
            print(f"\n[{label}]")
            print(format_summary_table(proj["summary"]))
    print(f"\nReport written to: {out_path}")
    return 0


def run_guarded(main_fn, argv: list[str] | None = None) -> int:
    """Run a CLI main; turn a budget stop into a clear message and exit code 3."""
    try:
        return main_fn(argv)
    except BudgetExceeded as exc:
        budget = _ACTIVE_BUDGET
        detail = json.dumps(budget.summary()) if budget is not None else ""
        print(f"STOPPED by budget guard: {exc}. {detail}", file=sys.stderr)
        if budget is not None and budget.checkpoint is not None:
            print(f"Completed calls are preserved in {budget.checkpoint}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(run_guarded(main))
