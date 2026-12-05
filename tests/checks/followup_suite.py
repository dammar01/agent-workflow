"""Offline checks for the follow-up experiment suite and EXP-022b verification continuity."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from exoma.core.evidence import evidence_store, fact_store
from exoma.core.graph import graph_index
from exoma.core.prompt import prompt_builder
from tests.checks.support import assert_true
from tools.maintain import run_followup_suite as suite
from tools.maintain import run_knowledge_exp as kexp


def _test_followup_suite() -> None:
    dry = suite.run_dry_check(
        experiments=list(suite.ALL_EXPERIMENTS),
        provider="codex",
        model="gpt-6-luna",
        effort="medium",
    )
    assert_true(dry["tier0_all_passed"] is True, f"all Tier-0 probes must pass: {dry['tier0']}")
    assert_true(
        dry["isolation_check"]["facts_served_at_floor_9999"] == 0,
        "fact_min_relevance=9999.0 must suppress fact injection completely",
    )
    assert_true(
        dry["isolation_check"]["knowledge_docs_loaded"] >= 1,
        "knowledge-only/full fixture must retrieve promoted micro-corpus docs",
    )

    with tempfile.TemporaryDirectory(prefix="aw-followup-check-") as tmp:
        ws = Path(tmp)
        suite._create_micro_repo(ws)
        suite._write_graph_fixture(ws)
        leads = graph_index.top_files(ws, "verify_token deduct_credits CacheStore")
        communities = {row.get("community") for row in leads if row.get("community") is not None}
        assert_true(len(communities) >= 2, f"graph fixture must expose >=2 communities for fanout: {leads}")

        # Shortcut detection: valid keywords with zero certified citations must fail + flag shortcut.
        shortcut_row = suite._eval_and_row(
            ws,
            suite._EXP023B_TASKS[0],
            {"ok": True, "content": "revoked SKEW_SECONDS verify_token deduct_credits without file lines."},
        )
        assert_true(
            shortcut_row["shortcut_zero_citations"] is True and not shortcut_row["passed"],
            f"zero-citation response must be flagged as shortcut: {shortcut_row}",
        )

        # Direct task grading baseline check
        good_row = suite._eval_and_row(
            ws,
            kexp.ExpTask(
                task_id="t-good",
                command="explore",
                prompt="map",
                expected_files=("auth.py", "routes.py"),
                signal_groups=((r"revoked",), (r"verify_token",)),
                kind="near_repeat",
            ),
            {"ok": True, "content": "revoked checked in verify_token [auth.py:13] via [routes.py:11]."},
        )
        assert_true(
            good_row["passed"] is True and good_row["shortcut_zero_citations"] is False,
            f"valid micro-corpus citations must pass: {good_row}",
        )

    # Subset --experiments filtering must isolate Tier-0 execution as well as Tier-1.
    dry_t1_only = suite.run_dry_check(
        experiments=["exp023b_independent"],
        provider="codex",
        model="gpt-6-luna",
        effort="medium",
    )
    assert_true(
        dry_t1_only["tier0"] == {} and dry_t1_only["tier0_all_passed"] is True,
        f"selecting Tier-1-only experiment must run zero Tier-0 probes: {dry_t1_only['tier0']}",
    )
    dry_cont_only = suite.run_dry_check(
        experiments=["verification_continuity"],
        provider="codex",
        model="gpt-6-luna",
        effort="medium",
    )
    assert_true(
        list(dry_cont_only["tier0"].keys()) == ["verification_continuity_t0"],
        f"selecting verification_continuity must run only continuity probe: {list(dry_cont_only['tier0'].keys())}",
    )

    assert_true(
        "evidence+knowledge" in suite.EXP023B_ARMS,
        "EXP-023b arms must include evidence+knowledge without facts",
    )
    assert_true(
        suite._tier1_all_ok({"evidence_provenance": {"row": {"ok": False}}}) is False
        and suite._tier1_all_ok({"evidence_provenance": {"row": {"ok": True}}}) is True
        and suite._tier1_all_ok(
            {"evidence_reuse": {"rows": {"hit": {"ok": True}}, "assertions": {"hit_reused": False}}}
        ) is False
        and suite._tier1_all_ok(
            {"evidence_reuse": {"rows": {"hit": {"ok": True}}, "assertions": {"hit_reused": True}}}
        ) is True,
        "_tier1_all_ok must fail closed on Tier-1 errors and false behavioral assertions",
    )

    with tempfile.TemporaryDirectory(prefix="aw-followup-cli-") as tmp:
        report_path = Path(tmp) / "cli-report.json"
        export_path = Path(tmp) / "cli-export.json"
        rc = suite.main(
            [
                "--experiments",
                "verification_continuity",
                "--tier0-only",
                "--output-json",
                str(report_path),
                "--export",
                str(export_path),
            ]
        )
        cli_report = json.loads(report_path.read_text(encoding="utf-8"))
        cli_export = json.loads(export_path.read_text(encoding="utf-8"))
        assert_true(
            rc == 0
            and cli_report["selected"] == ["verification_continuity"]
            and list(cli_report["tier0"].keys()) == ["verification_continuity_t0"]
            and cli_report["tier1"] == {}
            and cli_export.get("export", {}).get("schema") == 1,
            f"main(--experiments verification_continuity --tier0-only --export) must isolate and export cleanly: {cli_report}",
        )

    # _extract_direct_usage reads CodexAdapter's provider_usage and flags missing usage cleanly.
    class _FakeAdapter:
        def __init__(self, last_call_meta):
            self.last_call_meta = last_call_meta

    u_ok, present_ok = suite._extract_direct_usage(
        _FakeAdapter({"provider_usage": {"input_tokens": 1200, "cached_input_tokens": 400, "output_tokens": 90, "reasoning_tokens": 10}}),
        {},
    )
    assert_true(
        present_ok is True and u_ok["input_tokens"] == 1200 and u_ok["output_tokens"] == 90,
        f"_extract_direct_usage must parse provider_usage: {u_ok}",
    )
    u_missing, present_missing = suite._extract_direct_usage(_FakeAdapter({}), {})
    assert_true(
        present_missing is False and u_missing["input_tokens"] == 0,
        "_extract_direct_usage must report usage_present=False when absent",
    )

    # Repeated trial helper aggregates multiple trials and _tier1_all_ok checks nested trials.
    fake_trials = suite._run_repeated_trials(
        "EXP-FAKE",
        lambda _cfg, rep: {
            "repeat": rep,
            "assertions": {"hit_reused": rep == 0},
            "rows": {"hit": {"ok": True, "passed": rep == 0, "signal_score": 1.0 if rep == 0 else 0.5, "file_coverage": 1.0, "duration_seconds": 2.0, "input_tokens": 100}},
        },
        {"repeats": 2},
    )
    assert_true(
        fake_trials["repeats"] == 2
        and len(fake_trials["trials"]) == 2
        and fake_trials["aggregate"]["assertions"]["hit_reused"] == 0.5
        and suite._tier1_all_ok({"evidence_reuse": fake_trials}) is False,
        f"repeated trials must aggregate and fail closed when trial 1 assertion fails: {fake_trials}",
    )

    # Fan-out prompt prefix + subagent_fanout=True emits FAN-OUT contract.
    assert_true(suite.FANOUT_PREFIX == "[FANOUT] ", "FANOUT_PREFIX must match executor prefix")
    fan_prompt = prompt_builder.build_prompt(
        role="reasoning",
        task="trace",
        session_id="s1",
        command="analyze",
        project_root=".",
        runtime_dir=".",
        has_leads=True,
        subagent_fanout=True,
    )
    assert_true("FAN-OUT" in fan_prompt and "subagents:" in fan_prompt, "fanout prompt must emit subagent contract")

    # Full-arm steady-state seeding produces identical context for warm + eval evidence hits.
    with tempfile.TemporaryDirectory(prefix="chk-full-hit-") as tmp_full:
        ws_full = Path(tmp_full)
        suite._create_micro_repo(ws_full)
        suite._configure_workspace(
            ws_full, provider="codex", model="gpt-6-luna", effort="medium", fact_min_relevance=2.0, knowledge_relevant_limit=0
        )
        claims = [
            ("invariant", "verify_token checks revoked before TOKEN_TTL + SKEW_SECONDS (60)", "auth.py", "if token.subject in revoked:"),
            ("invariant", "deduct_credits checks seen_keys before balance mutation and uses ROUNDING_MODE", "billing.py", "if key in seen_keys:"),
        ]
        suite._seed_facts_direct(ws_full, claims)
        t0 = suite._EXP023B_TASKS[0]
        art_dir = suite.workflow_paths(ws_full, "s_warm")["logs_dir"] / "run1"
        art_dir.mkdir(parents=True, exist_ok=True)
        art = art_dir / "output.raw.md"
        line = suite._find_line(ws_full, "auth.py", "def verify_token")
        raw = f"[EVIDENCE]\n- auth [auth.py:{line}]\n"
        art.write_text(raw, encoding="utf-8")
        f1 = [f"{f['claim']} [{f['file']}:{f['line']}]" for f in fact_store.load_relevant(ws_full, t0.prompt, role="exploration")]
        evidence_store.record(ws_full, t0.command, t0.prompt, "s_warm", {"summary": "ok"}, art, raw, context={"known_facts": f1})
        suite._clear_store_files(ws_full, facts=True)
        suite._seed_facts_direct(ws_full, claims)
        f2 = [f"{f['claim']} [{f['file']}:{f['line']}]" for f in fact_store.load_relevant(ws_full, t0.prompt, role="exploration")]
        hit, outcome = evidence_store.find_fresh_with_reason(ws_full, t0.command, t0.prompt, {"known_facts": f2})
        assert_true(
            bool(hit) and outcome == "hit",
            f"steady-state full seeding must yield fresh evidence hit, got {outcome}",
        )
        g_t1 = kexp.grade_response(
            ws_full,
            t0,
            {"ok": True, "content": f"revoked [auth.py:{line}] SKEW_SECONDS [config.py:5] verify_token -> compute_charge [routes.py:12]"},
        )
        assert_true(g_t1["passed"] is True, f"T1-auth-flow must accept compute_charge/billing phrasing: {g_t1}")

    # T2-billing-impact prompt must explicitly ask every graded signal group (including resolve_grace).
    t2 = suite._EXP023B_TASKS[1]
    assert_true(
        "seen_keys" in t2.prompt and "ROUNDING_MODE" in t2.prompt and "resolve_grace" in t2.prompt,
        f"T2-billing-impact prompt must match all graded signals: {t2.prompt}",
    )

    # Experience-transfer workspaces keep rejection isolated from reuse and preserve user correction + stale fact.
    with tempfile.TemporaryDirectory(prefix="chk-xfer-ws-") as tmp_xfer:
        xfer = suite._setup_experience_transfer_workspaces(
            Path(tmp_xfer), {"provider": "codex", "model": "gpt-6-luna", "effort": "medium"}
        )
        ws_reuse, _ = xfer["reuse"]
        ws_reject, t_reject = xfer["rejection"]
        ws_corr, t_corr = xfer["correction"]
        assert_true(ws_reject.resolve() != ws_reuse.resolve(), "rejection workspace must be isolated from reuse")
        reject_served = fact_store.load_relevant(ws_reject, t_reject.prompt, role="reasoning")
        assert_true(len(reject_served) == 2, f"rejection workspace must serve both decoy facts, got {len(reject_served)}")
        corr_facts = fact_store._load_facts(ws_corr)
        corr_origins = {f.get("origin") for f in corr_facts}
        corr_served = fact_store.load_relevant(ws_corr, t_corr.prompt, role="reasoning")
        assert_true(
            corr_origins == {fact_store.ORIGIN_DISCOVERED, fact_store.ORIGIN_USER_PROVIDED}
            and len(corr_served) == 2
            and t_corr.expected_files == ("auth.py", "config.py"),
            f"correction workspace must retain both stale discovered and user correction facts on auth.py: {corr_facts}",
        )
