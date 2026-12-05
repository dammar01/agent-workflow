"""Offline checks for Stage 2 probes (Tier-0 lifecycle/evidence/telemetry/E2E + Tier-1 gating)."""

from __future__ import annotations

from tools.maintain import run_stage2_suite as s2
from tests.checks.support import assert_true


def _test_stage2_suite() -> None:
    dry = s2.run_dry_check(
        experiments=list(s2.ALL_EXPERIMENTS),
        provider="codex",
        model="",
        effort="medium",
    )
    assert_true(dry["tier0_all_passed"] is True, f"Stage 2 Tier-0 probes failed: {dry}")
    setup = dry["setup_check"]
    assert_true(
        setup["distractors_served_above_floor"] >= 1,
        f"Stage 2 distractors must cross fact_min_relevance floor: {setup}",
    )
    assert_true(
        setup["pointer_claims_ingested"] == 2,
        f"Stage 2 compact pointer claims must ingest under limit=120: {setup}",
    )

    subset = s2.run_all_tier0_concurrent(["stale_archive_separation", "telemetry_partial_stream"])
    assert_true(
        list(subset.keys()) == ["stale_archive_separation", "telemetry_partial_stream"],
        f"Stage 2 experiment filter mismatch: {subset}",
    )

    # Fail-closed check for Tier-1 repeat trials helper.
    assert_true(
        s2._tier1_all_ok({"exp_a3_graph_leads": {"trials": [{"arms": {"a": {"passed": True}}}, {"arms": {"a": {"passed": False}}}]}}) is False,
        "_tier1_all_ok must fail closed if any repeat trial arm fails",
    )
    assert_true(
        s2._tier1_all_ok({"exp_a3_graph_leads": {"trials": [{"arms": {"a": {"passed": True}, "b": {"passed": True}}}]}}) is True,
        "_tier1_all_ok must pass when all nested arms pass",
    )
