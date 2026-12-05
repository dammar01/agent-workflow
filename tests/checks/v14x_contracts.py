"""Stage 3 (`v1.4.x`) architecture & staging acceptance contracts against pinned Exoma."""

from __future__ import annotations

import inspect
import json
import shutil
import tempfile
from pathlib import Path

from exoma.core.audit import task_telemetry
from exoma.core.evidence import evidence_store, fact_store
from exoma.core.prompt import prompt_builder
from exoma.core.runtime import config_defaults
from exoma.core.workspace.workspace_paths import workflow_paths
from tests.checks.support import assert_true
from tools.maintain import run_stage2_suite as s2


def _test_v14x_contracts() -> None:
    """Verify Stage 3 target contracts across fact_store, evidence_store, prompt_builder, and telemetry."""
    # Pillar 1: Policy surface & soft-demotion oracle contract
    defaults = config_defaults.default_policies()
    for key in (
        "fact_relevant_limit",
        "fact_relevant_limits",
        "fact_min_relevance",
        "fact_recurrence_threshold",
        "fact_max_claim_chars",
        "fact_max_facts",
        "graph_leads_enabled",
        "knowledge_relevant_limit",
        "subagent_fanout_enabled",
    ):
        assert_true(key in defaults, f"missing expected Exoma policy key: {key}")

    assert_true(
        defaults["fact_relevant_limits"] == {"exploration": 3, "reasoning": 4}
        and float(defaults["fact_min_relevance"]) == 2.0
        and int(defaults["fact_max_claim_chars"]) == 400,
        f"unexpected baseline fact policy defaults: {defaults}",
    )

    t0_soft = s2.run_tier0_stale_archive_separation()
    assert_true(t0_soft["passed"] is True, f"Stage 3 soft-demotion oracle failed: {t0_soft}")

    # Pillar 2: Evidence cache gate boundary (anchor check passes; semantic quality check deferred to v1.4.x)
    sig_record = inspect.signature(evidence_store.record)
    for param in ("project_root", "command", "task", "session_id", "digest", "artifact_path", "content", "context"):
        assert_true(param in sig_record.parameters, f"evidence_store.record missing {param}")
    t0_ev = s2.run_tier0_evidence_incomplete_anchor_gate()
    assert_true(t0_ev["passed"] is True, f"evidence incomplete-anchor gate failed: {t0_ev}")

    # Pillar 3: Prompt builder sidecar flags & progressive pointer disclosure
    sig_prompt = inspect.signature(prompt_builder.build_prompt)
    for kw in ("has_facts", "has_leads", "has_knowledge", "subagent_fanout", "e2e_evidence", "has_e2e_knowledge"):
        assert_true(kw in sig_prompt.parameters, f"prompt_builder.build_prompt missing sidecar flag: {kw}")

    root = Path(tempfile.mkdtemp(prefix="aw-v14x-contract-"))
    try:
        (root / "mod.py").write_text("TOKEN = 1\n", encoding="utf-8")
        rendered = prompt_builder.build_prompt(
            role="exploration",
            task="Trace TOKEN usage",
            session_id="s-contract",
            command="explore",
            project_root=str(root),
            has_facts=True,
            has_leads=True,
            has_knowledge=True,
        )
        assert_true("[WORKFLOW_AGENT]" in rendered and "Trace TOKEN usage" in rendered, "build_prompt header/task missing")

        cfg_path = workflow_paths(root)["config"]
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps({"policies": {"fact_max_claim_chars": 120}}), encoding="utf-8")
        ok_ingest = fact_store.ingest(
            root,
            "durable_facts:\n- [invariant] pointer `TOKEN` check [mod.py:1]\n",
            "s-contract",
        )
        long_ingest = fact_store.ingest(
            root,
            f"durable_facts:\n- [invariant] {'x' * 150} [mod.py:1]\n",
            "s-contract",
        )
        assert_true(ok_ingest == 1 and long_ingest == 0, f"pointer cap 120 contract mismatch: {ok_ingest}, {long_ingest}")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    # Pillar 4: Telemetry partial stream + E2E knowledge symmetry
    t0_tel = s2.run_tier0_telemetry_partial_stream()
    assert_true(t0_tel["passed"] is True, f"telemetry partial stream contract failed: {t0_tel}")
    t0_e2e = s2.run_tier0_e2e_knowledge_lifecycle()
    assert_true(t0_e2e["passed"] is True, f"e2e knowledge lifecycle contract failed: {t0_e2e}")
