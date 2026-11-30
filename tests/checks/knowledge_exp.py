"""Offline checks for the 3-arm knowledge experiment harness (EXP-023)."""

import json
import tempfile
from pathlib import Path

from exoma.core.knowledge import retrieve as knowledge_retrieve
from tests.checks.support import assert_true


def _test_knowledge_exp_harness() -> None:
    from tools.maintain import run_knowledge_exp as kexp

    defaults = kexp.resolve_provider_config()
    assert_true(bool(defaults.get("provider")), "provider config resolves a default provider")

    with tempfile.TemporaryDirectory(prefix="aw-kexp-test-") as tmp:
        root = Path(tmp)
        for arm in kexp.ARMS:
            ws = root / arm
            ws.mkdir(parents=True, exist_ok=True)
            kexp.setup_arm_workspace(
                ws, arm=arm, provider="codex", model="gpt-6-luna", effort="medium"
            )
            cfg = json.loads((ws / ".workflow" / "config.json").read_text(encoding="utf-8"))
            policies = cfg.get("policies", {})
            assert_true(
                policies.get("graph_leads_enabled") is False,
                f"{arm}: graph_leads_enabled disabled to isolate sidecars",
            )
            want_limit = 3 if arm == "full-knowledge" else 0
            assert_true(
                policies.get("knowledge_relevant_limit") == want_limit,
                f"{arm}: knowledge_relevant_limit == {want_limit}",
            )
            docs = knowledge_retrieve.load_relevant(
                ws, kexp.EVAL_TASKS[1].prompt, production_ref="main", limit=3
            )
            if arm == "full-knowledge":
                assert_true(
                    len(docs) == 1 and docs[0]["id"] == "auth-and-routing-invariants",
                    "full-knowledge arm retrieves seeded auth-and-routing-invariants doc",
                )
            else:
                assert_true(
                    len(docs) == 0,
                    f"{arm}: no promoted knowledge docs present",
                )

        # Grader checks: valid citations + signals pass; out-of-range line fails file coverage.
        ws_grade = root / "full-knowledge"
        task = kexp.EVAL_TASKS[1]
        good = kexp.grade_response(
            ws_grade,
            task,
            {
                "ok": True,
                "content": (
                    "revoked_subjects is checked before effective_expiry with SKEW_SECONDS "
                    "at [auth/tokens.py:18]; handle_request returns 401 via verify_token "
                    "before deduct_credits [api/routes.py:22]."
                ),
            },
        )
        assert_true(
            good["passed"] and good["signal_score"] == 1.0 and good["file_coverage"] == 1.0,
            f"valid grounded response passes grader: {good}",
        )

        bad_line = kexp.grade_response(
            ws_grade,
            task,
            {
                "ok": True,
                "content": (
                    "revoked_subjects before effective_expiry SKEW_SECONDS [auth/tokens.py:9999] "
                    "401 verify_token deduct_credits [api/routes.py:22]."
                ),
            },
        )
        assert_true(
            not bad_line["passed"] and bad_line["certified_citations"] == 1,
            f"out-of-range citation line cannot pass: {bad_line}",
        )

        bad_end = kexp.grade_response(
            ws_grade,
            task,
            {
                "ok": True,
                "content": (
                    "revoked_subjects before effective_expiry SKEW_SECONDS [auth/tokens.py:18-9999] "
                    "401 verify_token deduct_credits [api/routes.py:22]."
                ),
            },
        )
        assert_true(
            not bad_end["passed"] and bad_end["certified_citations"] == 1,
            f"out-of-range citation end cannot pass: {bad_end}",
        )

        failed = kexp.grade_response(ws_grade, task, {"ok": False, "content": ""})
        assert_true(
            not failed["passed"] and failed["signal_score"] == 0.0,
            "failed delegated payload scores zero",
        )

    summary = kexp.summarize_results(
        {
            "baseline": [
                {
                    "passed": False,
                    "signal_score": 0.5,
                    "duration_seconds": 20.0,
                    "input_tokens": 1000,
                    "cached_input_tokens": 200,
                    "output_tokens": 300,
                    "reasoning_tokens": 50,
                    "facts_injected": 0,
                    "evidence_reused": False,
                }
            ],
            "full-knowledge": [
                {
                    "passed": True,
                    "signal_score": 1.0,
                    "duration_seconds": 10.0,
                    "input_tokens": 700,
                    "cached_input_tokens": 400,
                    "output_tokens": 250,
                    "reasoning_tokens": 30,
                    "facts_injected": 2,
                    "evidence_reused": True,
                }
            ],
        }
    )
    assert_true(
        summary["baseline"]["pass_rate"] == 0.0 and summary["full-knowledge"]["pass_rate"] == 1.0,
        "summary aggregates pass_rate per arm",
    )
    table = kexp.format_summary_table(summary)
    assert_true("full-knowledge" in table and "| baseline |" in table, "summary table formats all arms")
