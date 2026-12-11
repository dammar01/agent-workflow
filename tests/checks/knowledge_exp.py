"""Offline checks for the 3-arm knowledge experiment harness (EXP-023)."""

import json
import re
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from exoma.core.audit import metrics
from exoma.core.knowledge import retrieve as knowledge_retrieve
from exoma.core.workspace.workspace_paths import workflow_paths
from tests.checks.support import assert_true


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return done.stdout.strip()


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
                    "kind": "near_repeat",
                    "passed": False,
                    "signal_score": 0.5,
                    "file_coverage": 0.5,
                    "duration_seconds": 20.0,
                    "input_tokens": 1000,
                    "cached_input_tokens": 200,
                    "output_tokens": 300,
                    "reasoning_tokens": 50,
                    "facts_injected": 0,
                    "evidence_reused": False,
                    "reuse_outcome": "no_prior",
                    "provider_resumed": False,
                    "certified_citations": 1,
                    "total_citations": 2,
                }
            ],
            "full-knowledge": [
                {
                    "kind": "near_repeat",
                    "passed": True,
                    "signal_score": 1.0,
                    "file_coverage": 1.0,
                    "duration_seconds": 10.0,
                    "input_tokens": 700,
                    "cached_input_tokens": 400,
                    "output_tokens": 250,
                    "reasoning_tokens": 30,
                    "facts_injected": 2,
                    "evidence_reused": True,
                    "reuse_outcome": "hit",
                    "provider_resumed": False,
                    "certified_citations": 2,
                    "total_citations": 2,
                }
            ],
        }
    )
    assert_true(
        summary["baseline"]["pass_rate"] == 0.0
        and summary["full-knowledge"]["pass_rate"] == 1.0
        and summary["full-knowledge"]["mean_file_coverage"] == 1.0
        and summary["full-knowledge"]["certified_citations_total"] == 2
        and summary["full-knowledge"]["provider_resumed_count"] == 0
        and summary["full-knowledge"]["reuse_outcomes"] == {"hit": 1}
        and summary["full-knowledge"]["by_kind"]["near_repeat"]["passed"] == 1,
        f"summary aggregates pass_rate, coverage, citations, reuse outcomes, and by_kind: {summary}",
    )
    table = kexp.format_summary_table(summary)
    assert_true(
        "full-knowledge" in table and "| baseline |" in table and "FileCov" in table and "Resumed" in table,
        "summary table formats all arms and diagnostic columns",
    )

    # Extracted metrics preserve provider_resumed and reuse_outcome for export diagnostics.
    extracted = kexp._extract_metrics(
        kexp.EVAL_TASKS[0],
        {
            "ok": True,
            "meta": {"resumed": False, "duration_seconds": 4.2, "facts": {"injected": 2}},
            "evidence_ref": {"reused": True},
            "usage": {"reuse_outcome": "hit", "provider_resumed": False, "actual_input_tokens": 111},
            "wall_seconds": 4.5,
        },
        {"passed": True, "signal_score": 1.0, "file_coverage": 1.0, "certified_citations": 2, "total_citations": 2},
    )
    assert_true(
        extracted["reuse_outcome"] == "hit" and extracted["provider_resumed"] is False,
        f"_extract_metrics preserves reuse_outcome and provider_resumed: {extracted}",
    )

    # Minimal partial rows fall back cleanly to safe defaults in _aggregate_rows.
    minimal_summary = kexp.summarize_results({"minimal": [{"passed": False}]})
    m_row = minimal_summary["minimal"]
    assert_true(
        m_row["tasks"] == 1
        and m_row["pass_rate"] == 0.0
        and m_row["mean_file_coverage"] == 0.0
        and m_row["provider_resumed_count"] == 0
        and m_row["reuse_outcomes"] == {"unknown": 1}
        and m_row["by_kind"]["unknown"]["tasks"] == 1,
        f"minimal row defaults cleanly in summarize_results: {minimal_summary}",
    )

    # Calibrated identifier variants compile and match camelCase / phrase / snake_case spellings.
    variants = kexp._identifier_variants("verify_token")
    assert_true(
        len(variants) == 2 and any("verify" in v and "token" in v for v in variants),
        f"identifier variants include normalized form: {variants}",
    )
    compiled = [re.compile(v, re.I) for v in variants]
    for sample in ("verify_token", "verifyToken", "verify token"):
        assert_true(
            any(pat.search(sample) for pat in compiled),
            f"compiled identifier variants match {sample!r}: {variants}",
        )
    exp_src = Path(kexp.__file__).read_text(encoding="utf-8")
    assert_true(
        'eval_sid = f"main_exp_{arm}_eval_{idx}"' in exp_src
        and 'eval_sid = f"main_exp_{label}_{arm}_eval_{idx}"' in exp_src,
        "eval session IDs are isolated per task across synthetic and real experiments",
    )

    # Real-project mode offline checks: discovery masking, secret stripping, knowledge isolation,
    # auto-derived tasks, and fail-closed export check.
    with tempfile.TemporaryDirectory(prefix="aw-kexp-real-test-") as tmp:
        projects_root = Path(tmp) / "projects"
        src = projects_root / "private-client-app"
        src.mkdir(parents=True)
        head = kexp.create_subject_repo(src)
        kexp.seed_project_knowledge(src, head)
        _git(src, "add", "docs/project-knowledge")
        # Include a tracked secret-shaped path, CRLF file, and an untracked .env to verify stripping.
        _git(src, "config", "core.autocrlf", "false")
        (src / "id_rsa").write_text("PRIVATE_KEY_MOCK\n", encoding="utf-8")
        (src / "crlf_note.txt").write_bytes(b"line1\r\nline2\r\n")
        _git(src, "add", "id_rsa", "crlf_note.txt")
        _git(src, "commit", "-q", "-m", "add tracked secret and CRLF fixtures")
        (src / ".env").write_text("SECRET_TOKEN=untracked_secret\n", encoding="utf-8")
        (src / "UNCOMMITTED.txt").write_text("dirty\n", encoding="utf-8")

        src_facts = workflow_paths(src)["facts_store"]
        src_facts.parent.mkdir(parents=True, exist_ok=True)
        src_facts.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "file": "auth/tokens.py",
                            "line": 17,
                            "claim": "verify_token checks sk-1234567890abcdef1234567890",
                        }
                    ),
                    json.dumps(
                        {
                            "file": ".env",
                            "line": 1,
                            "claim": "secret env line must be dropped",
                        }
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        discovered = kexp.discover_real_projects(projects_root, max_projects=3)
        assert_true(
            len(discovered) == 1 and discovered[0][0] == "PA" and discovered[0][1] == src.resolve(),
            f"discovered real project is masked as PA: {discovered}",
        )

        base_snap = Path(tmp) / "base_snap"
        base_meta = kexp._create_base_real_snapshot(src, base_snap)
        assert_true(base_meta["skipped_secrets"] >= 1, "tracked id_rsa is stripped from base snapshot")
        assert_true(
            not _git(base_snap, "fsck", "--unreachable", "--no-progress"),
            "base snapshot .git contains no unreachable secret-bearing objects",
        )
        all_objects = subprocess.run(
            ["git", "-C", str(base_snap), "cat-file", "--batch-all-objects", "--batch"],
            capture_output=True,
            check=True,
        ).stdout
        assert_true(b"PRIVATE_KEY_MOCK" not in all_objects, "base .git/objects holds no secret blob payload")
        all_paths = _git(base_snap, "rev-list", "--objects", "--all")
        assert_true("id_rsa" not in all_paths, f"secret path id_rsa absent from git objects: {all_paths}")
        assert_true(
            (base_snap / "crlf_note.txt").read_bytes() == b"line1\r\nline2\r\n",
            "CRLF fixture survives snapshot clone without newline rewrite",
        )

        for arm in kexp.ARMS:
            ws = Path(tmp) / f"arm_{arm}"
            snap = kexp.snapshot_real_repo(
                src,
                ws,
                arm=arm,
                provider="codex",
                model="gpt-6-luna",
                effort="medium",
                base_snapshot=base_snap,
                base_meta=base_meta,
            )
            assert_true(not (ws / ".env").exists(), f"{arm}: untracked .env excluded")
            assert_true(not (ws / "id_rsa").exists(), f"{arm}: tracked id_rsa excluded")
            assert_true(not (ws / "UNCOMMITTED.txt").exists(), f"{arm}: dirty file excluded")

            ws_facts = workflow_paths(ws)["facts_store"]
            if arm == "baseline":
                assert_true(not ws_facts.exists(), "baseline: no facts.jsonl copied")
                assert_true(not (ws / "docs" / "project-knowledge").exists(), "baseline: knowledge stripped")
            elif arm == "memory":
                assert_true(snap["facts_seeded"] == 1 and ws_facts.is_file(), "memory: secret-path fact dropped")
                text = ws_facts.read_text(encoding="utf-8")
                assert_true("sk-1234567890" not in text and "[REDACTED:" in text, "memory: claim secret redacted")
                assert_true(not (ws / "docs" / "project-knowledge").exists(), "memory: knowledge stripped")
            else:
                assert_true((ws / "docs" / "project-knowledge").is_dir(), "full-knowledge: knowledge preserved")
                loaded = knowledge_retrieve.load_relevant(
                    ws, "verify_token SKEW_SECONDS", production_ref="main", limit=3
                )
                assert_true(len(loaded) >= 1, "full-knowledge: retrieves snapshot knowledge docs")

                warmup, derived = kexp.build_tasks_from_knowledge(ws, max_tasks=3)
                assert_true(
                    warmup[0] == "explore" and len(derived) >= 2 and derived[0].kind == "near_repeat",
                    f"auto-derived tasks from project knowledge: {derived}",
                )

        # Verify _read_usage_rows resolves Exoma's usage_stream path cleanly.
        assert_true(kexp._read_usage_rows(ws) == [], "empty usage_stream returns []")
        usage_file = workflow_paths(ws)["usage_stream"]
        usage_file.parent.mkdir(parents=True, exist_ok=True)
        usage_file.write_text('{"actual_input_tokens": 123}\n', encoding="utf-8")
        assert_true(
            len(kexp._read_usage_rows(ws)) == 1 and kexp._read_usage_rows(ws)[0]["actual_input_tokens"] == 123,
            "_read_usage_rows reads Exoma usage_stream jsonl",
        )

        # Verify source repo remains untouched with original dirty file intact.
        assert_true((src / ".env").is_file() and (src / "UNCOMMITTED.txt").is_file(), "source repo untouched")

        # Export sanitizer refuses raw project names and accepts masked PA export.
        sample_report = {
            "experiment_id": "EXP-023",
            "mode": "real",
            "timestamp": "2026-11-30T03:30:00Z",
            "provider": "codex",
            "model": "gpt-6-luna",
            "effort": "medium",
            "projects_count": 1,
            "per_project": {"PA": {"summary": summary}},
            "summary": summary,
        }
        export_path = Path(tmp) / "export.json"
        metrics.write_export(
            kexp.build_export_report(sample_report), export_path, forbidden=["private-client-app"]
        )
        assert_true("private-client-app" not in export_path.read_text(encoding="utf-8"), "export contains no raw name")

        leaked = {**kexp.build_export_report(sample_report), "mode": "private-client-app"}
        try:
            metrics.write_export(leaked, Path(tmp) / "bad.json", forbidden=["private-client-app"])
        except ValueError:
            pass
        else:
            raise AssertionError("write_export must refuse leaked raw project name")
    _test_budget_guard_and_ci(kexp)


def _test_budget_guard_and_ci(kexp) -> None:
    """Budget guard, throttle stop, JSONL checkpoint, call estimate, and Wilson CI (offline, no provider)."""
    assert_true(kexp.wilson_interval(0, 0) == (0.0, 0.0), "wilson interval is empty for n=0")
    lo, hi = kexp.wilson_interval(5, 10)
    assert_true(0.0 < lo < 0.5 < hi < 1.0, f"wilson interval brackets 0.5 for 5/10: {(lo, hi)}")
    lo9, hi9 = kexp.wilson_interval(9, 9)
    assert_true(hi9 == 1.0 and lo9 < 1.0, f"wilson interval stays below 1.0 at the lower bound for 9/9: {(lo9, hi9)}")

    summary = kexp.summarize_results({"a": [{"passed": True}, {"passed": False}]})
    ci = summary["a"]["pass_rate_ci95"]
    assert_true(len(ci) == 2 and ci[0] < 0.5 < ci[1], f"aggregate includes pass_rate_ci95: {ci}")

    assert_true(
        kexp.estimate_real_calls(projects=2, tasks_per_project=3, arms=["baseline", "memory", "full-knowledge"]) == 2 * (9 + 2),
        "estimate = projects x (arms x tasks + warmups for non-baseline arms)",
    )
    assert_true(
        kexp.estimate_real_calls(projects=2, tasks_per_project=3, arms=["baseline", "memory"], tasks_total=10) == 2 * 10 + 2,
        "estimate uses tasks_total when custom tasks file count is provided",
    )

    with tempfile.TemporaryDirectory(prefix="aw-budget-test-") as tmp:
        ckpt = Path(tmp) / "calls.jsonl"
        budget = kexp.CallBudget(max_calls=2, checkpoint=ckpt, run_id="t1")
        ok_payload = {"ok": True, "usage": {"actual_input_tokens": 10, "actual_output_tokens": 5}, "wall_seconds": 1.0}
        for idx in range(2):
            budget.before_call()
            budget.record(session_id=f"s{idx}", command="explore", payload=ok_payload)
        try:
            budget.before_call()
        except kexp.BudgetExceeded as exc:
            assert_true("max_calls=2" in str(exc), f"max_calls stop reason: {exc}")
        else:
            raise AssertionError("budget must stop after max_calls")
        rows = [json.loads(line) for line in ckpt.read_text(encoding="utf-8").splitlines()]
        assert_true(len(rows) == 2 and rows[0]["run_id"] == "t1" and rows[1]["seq"] == 2, f"checkpoint rows: {rows}")
        assert_true(budget.tokens == 30, f"token total tracked: {budget.tokens}")

        throttled = kexp.CallBudget()
        throttled.before_call()
        throttled.record(session_id="s", command="explore", payload={"ok": False, "error": "HTTP 429 rate limit"})
        try:
            throttled.before_call()
        except kexp.BudgetExceeded:
            pass
        else:
            raise AssertionError("throttle-looking failure must stop the run")

        streak = kexp.CallBudget(max_consecutive_failures=2)
        for _ in range(2):
            streak.before_call()
            streak.record(session_id="s", command="explore", payload={"ok": False, "error": "boom"})
        try:
            streak.before_call()
        except kexp.BudgetExceeded:
            pass
        else:
            raise AssertionError("consecutive failures must stop the run")

        token_cap = kexp.CallBudget(max_tokens=15)
        token_cap.before_call()
        token_cap.record(session_id="s", command="explore", payload=ok_payload)
        try:
            token_cap.before_call()
        except kexp.BudgetExceeded:
            pass
        else:
            raise AssertionError("budget must stop once max_tokens is reached")

        # Concurrent reservation prevents --max-workers > 1 from overrunning max_calls or max_tokens.
        orig_raw = kexp._run_delegated_task_raw
        try:
            dispatched = 0
            count_lock = threading.Lock()
            barrier = threading.Barrier(2)

            def _fake_raw(repo, bash, *, session_id, command, prompt, timeout):
                nonlocal dispatched
                with count_lock:
                    dispatched += 1
                try:
                    barrier.wait(timeout=1.0)
                except threading.BrokenBarrierError:
                    pass
                return ok_payload

            kexp._run_delegated_task_raw = _fake_raw
            kexp.set_active_budget(kexp.CallBudget(max_calls=2, checkpoint=ckpt))

            def _invoke(idx: int) -> str:
                try:
                    kexp.run_delegated_task(Path(tmp), "bash", session_id=f"c{idx}", command="explore", prompt="p", timeout=1.0)
                    return "ok"
                except kexp.BudgetExceeded:
                    return "stopped"

            with ThreadPoolExecutor(max_workers=5) as pool:
                outcomes = list(pool.map(_invoke, range(5)))
            assert_true(
                dispatched == 2 and outcomes.count("ok") == 2 and outcomes.count("stopped") == 3,
                f"concurrent max_calls=2 must admit exactly 2 calls: dispatched={dispatched}, outcomes={outcomes}",
            )

            dispatched_tok = 0

            def _fake_tok_raw(repo, bash, *, session_id, command, prompt, timeout):
                nonlocal dispatched_tok
                with count_lock:
                    dispatched_tok += 1
                return ok_payload

            kexp._run_delegated_task_raw = _fake_tok_raw
            kexp.set_active_budget(kexp.CallBudget(max_tokens=15))
            with ThreadPoolExecutor(max_workers=4) as pool:
                tok_outcomes = list(pool.map(_invoke, range(4)))
            assert_true(
                dispatched_tok == 1 and tok_outcomes.count("ok") == 1 and tok_outcomes.count("stopped") == 3,
                f"concurrent max_tokens=15 must serialize and stop after 1 call: dispatched={dispatched_tok}, outcomes={tok_outcomes}",
            )
            assert_true(kexp.run_guarded(lambda _argv: kexp._ACTIVE_BUDGET.before_call()) == 3, "run_guarded returns exit 3 on BudgetExceeded")

            # Non-RuntimeError exceptions must still release the in_flight slot via finally.
            def _fake_os_err(*_a, **_kw):
                raise OSError("boom")

            kexp._run_delegated_task_raw = _fake_os_err
            rel_budget = kexp.CallBudget(max_calls=1)
            kexp.set_active_budget(rel_budget)
            try:
                kexp.run_delegated_task(Path(tmp), "bash", session_id="oserr", command="explore", prompt="p", timeout=1.0)
            except OSError:
                pass
            else:
                raise AssertionError("expected OSError to propagate")
            assert_true(rel_budget.in_flight == 0 and rel_budget.calls == 0, f"release() must clear in_flight on non-RuntimeError: {rel_budget.in_flight}")
        finally:
            kexp._run_delegated_task_raw = orig_raw

    kexp.set_active_budget(None)
    _test_merge_real_reports(kexp)


def _test_merge_real_reports(kexp) -> None:
    """Offline check for merge_real_reports, checkpoint call_accounting, and write_export sanitization."""
    r1 = kexp.summarize_results({
        "baseline": [{"kind": "diagnosis", "passed": True, "signal_score": 1.0, "file_coverage": 1.0, "duration_seconds": 10.0, "input_tokens": 100, "reuse_outcome": "no_prior"}],
        "memory": [{"kind": "diagnosis", "passed": False, "signal_score": 0.5, "file_coverage": 0.5, "duration_seconds": 8.0, "input_tokens": 80, "reuse_outcome": "hit", "evidence_reused": True}],
    })
    r2 = kexp.summarize_results({
        "baseline": [{"kind": "diagnosis", "passed": False, "signal_score": 0.0, "file_coverage": 0.5, "duration_seconds": 20.0, "input_tokens": 200, "reuse_outcome": "no_prior"}],
        "memory": [{"kind": "diagnosis", "passed": True, "signal_score": 1.0, "file_coverage": 1.0, "duration_seconds": 12.0, "input_tokens": 60, "reuse_outcome": "no_prior"}],
    })
    with tempfile.TemporaryDirectory(prefix="aw-merge-test-") as tmp:
        root = Path(tmp)
        p1, p2 = root / "p1.json", root / "p2.json"
        for idx, (path, summ) in enumerate(((p1, r1), (p2, r2))):
            metrics.write_export({
                "experiment_id": "EXP-023",
                "mode": "real",
                "timestamp": f"2026-12-06T00:00:0{idx}Z",
                "provider": "codex",
                "model": "gpt-6-luna",
                "effort": "medium",
                "projects_count": 1,
                "per_project": {"PA": {"summary": summ}},
                "summary": summ,
            }, path)
        ckpt = root / "calls.jsonl"
        ckpt.write_text("\n".join([
            json.dumps({"session_id": "main_exp_PA_baseline_0", "command": "analyze", "ok": True, "wall_seconds": 10.0, "input_tokens": 100, "cached_input_tokens": 80, "output_tokens": 5, "reasoning_tokens": 1}),
            json.dumps({"session_id": "main_exp_PA_memory_warm", "command": "explore", "ok": False, "wall_seconds": 30.0, "input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0}),
        ]) + "\n", encoding="utf-8")

        merged = kexp.merge_real_reports([p1, p2], checkpoint_path=ckpt)
        assert_true(merged["projects_count"] == 2 and list(merged["per_project"].keys()) == ["PA", "PB"], f"re-indexed labels: {list(merged['per_project'].keys())}")
        base = merged["summary"]["baseline"]
        assert_true(base["tasks"] == 2 and base["passed"] == 1 and base["pass_rate"] == 0.5, f"pooled pass_rate: {base}")
        assert_true(base["total_input_tokens"] == 300 and base["mean_duration_seconds"] == 15.0, f"pooled totals/mean_s: {base}")
        assert_true(base["by_kind"]["diagnosis"]["tasks"] == 2, f"pooled by_kind: {base['by_kind']}")
        ca = merged["call_accounting"]
        assert_true(ca["total_calls"] == 2 and ca["ok_calls"] == 1 and ca["failed_calls"] == 1, f"call_accounting: {ca}")
        assert_true(ca["by_arm"]["memory"]["warmup"]["failed"] == 1, f"warmup failure tracked: {ca['by_arm']}")

        out_export = root / "merged.json"
        metrics.write_export(kexp.build_export_report(merged), out_export, forbidden=["secret-repo-one", "secret-repo-two"])
        assert_true("call_accounting" in json.loads(out_export.read_text(encoding="utf-8")), "export retains call_accounting")

        mismatch = root / "bad.json"
        metrics.write_export({
            "experiment_id": "EXP-023",
            "mode": "real",
            "timestamp": "2026-12-06T00:00:02Z",
            "provider": "codex",
            "model": "other-model",
            "effort": "medium",
            "projects_count": 1,
            "per_project": {"PA": {"summary": r1}},
            "summary": r1,
        }, mismatch)
        try:
            kexp.merge_real_reports([p1, mismatch])
        except ValueError:
            pass
        else:
            raise AssertionError("merge_real_reports must refuse mismatched model metadata")
    _test_runner_hardening(kexp)


def _test_runner_hardening(kexp) -> None:
    """Offline checks for active-call splits, checkpoint error sanitization, unique task derivation, and warmup reset."""
    # 1. Active vs hit vs failed call splits in summarize_results, table, and merge pooling.
    p1_rows = {
        "baseline": [
            {"kind": "diagnosis", "ok": True, "passed": True, "signal_score": 1.0, "file_coverage": 1.0, "duration_seconds": 60.0, "input_tokens": 300, "reuse_outcome": "no_prior"},
            {"kind": "near_repeat", "ok": False, "passed": False, "signal_score": 0.0, "file_coverage": 0.0, "duration_seconds": 35.0, "input_tokens": 0, "reuse_outcome": "unknown"},
        ],
        "memory": [
            {"kind": "diagnosis", "ok": True, "passed": False, "signal_score": 0.5, "file_coverage": 1.0, "duration_seconds": 50.0, "input_tokens": 200, "reuse_outcome": "no_prior"},
            {"kind": "diagnosis", "ok": True, "passed": True, "signal_score": 1.0, "file_coverage": 1.0, "duration_seconds": 2.8, "input_tokens": 0, "reuse_outcome": "hit", "evidence_reused": True},
        ],
    }
    s1 = kexp.summarize_results(p1_rows)
    assert_true(
        s1["baseline"]["ok_calls"] == 1
        and s1["baseline"]["failed_calls"] == 1
        and s1["baseline"]["active_llm_calls"] == 1
        and s1["baseline"]["mean_active_input_tokens"] == 300.0
        and s1["baseline"]["mean_active_duration_seconds"] == 60.0,
        f"baseline excludes 0-token failed call from active metrics: {s1['baseline']}",
    )
    assert_true(
        s1["memory"]["ok_calls"] == 2
        and s1["memory"]["reuse_hit_calls"] == 1
        and s1["memory"]["active_llm_calls"] == 1
        and s1["memory"]["mean_active_input_tokens"] == 200.0
        and s1["memory"]["mean_active_duration_seconds"] == 50.0,
        f"memory excludes 0-token reuse hit from active metrics: {s1['memory']}",
    )
    table = kexp.format_summary_table(s1)
    assert_true("ActiveIn/Call" in table and "| baseline | 1/2 | 1/2 |" in table, f"table shows OK & ActiveIn/Call: {table}")

    p2_rows = {
        "baseline": [
            {"kind": "diagnosis", "ok": True, "passed": False, "signal_score": 0.0, "file_coverage": 1.0, "duration_seconds": 40.0, "input_tokens": 100, "reuse_outcome": "no_prior"},
        ],
        "memory": [
            {"kind": "diagnosis", "ok": True, "passed": True, "signal_score": 1.0, "file_coverage": 1.0, "duration_seconds": 30.0, "input_tokens": 100, "reuse_outcome": "no_prior"},
        ],
    }
    s2 = kexp.summarize_results(p2_rows)

    with tempfile.TemporaryDirectory(prefix="aw-kexp-harden-") as tmp:
        root = Path(tmp)
        r1_p, r2_p = root / "r1.json", root / "r2.json"
        for idx, (path, summ) in enumerate(((r1_p, s1), (r2_p, s2))):
            metrics.write_export({
                "experiment_id": "EXP-023",
                "mode": "real",
                "timestamp": f"2026-12-06T00:00:0{idx}Z",
                "provider": "codex",
                "model": "gpt-6-luna",
                "effort": "medium",
                "projects_count": 1,
                "per_project": {"PA": {"summary": summ}},
                "summary": summ,
            }, path)

        # 2. Checkpoint records redacted/truncated errors locally; summarize_checkpoint exposes only safe categories.
        ckpt = root / "calls.jsonl"
        budget = kexp.CallBudget(max_calls=5, max_consecutive_failures=5, checkpoint=ckpt, run_id="h1")
        budget.before_call()
        long_err = "delegated analyze failed (1): timed out waiting for sk-1234567890abcdef1234567890 " + ("x" * 300)
        budget.record(session_id="main_exp_PA_baseline_0", command="analyze", payload={"ok": False, "error": long_err, "wall_seconds": 33.2})
        budget.before_call()
        budget.record(session_id="main_exp_PA_memory_warm", command="explore", payload={"ok": False, "error": "delegated explore failed (1): exit code 1", "wall_seconds": 29.5})
        ckpt_rows = [json.loads(line) for line in ckpt.read_text(encoding="utf-8").splitlines()]
        assert_true(
            ckpt_rows[0]["error_category"] == "timeout"
            and "sk-1234567890" not in ckpt_rows[0]["error"]
            and "[REDACTED:" in ckpt_rows[0]["error"]
            and len(ckpt_rows[0]["error"]) <= kexp._MAX_CHECKPOINT_ERROR_CHARS
            and ckpt_rows[1]["error_category"] == "nonzero_exit",
            f"checkpoint redacts, truncates, and categorizes errors: {ckpt_rows}",
        )

        merged = kexp.merge_real_reports([r1_p, r2_p], checkpoint_path=ckpt)
        m_base = merged["summary"]["baseline"]
        assert_true(
            m_base["active_llm_calls"] == 2
            and m_base["failed_calls"] == 1
            and m_base["mean_active_input_tokens"] == 200.0
            and m_base["mean_active_duration_seconds"] == 50.0,
            f"merged report pools active metrics across projects: {m_base}",
        )
        ca = merged["call_accounting"]
        assert_true(
            ca["failed_by_category"] == {"nonzero_exit": 1, "timeout": 1}
            and "error" not in json.dumps(ca),
            f"summarize_checkpoint aggregates categories without raw error text: {ca}",
        )
        exported = root / "merged_export.json"
        metrics.write_export(kexp.build_export_report(merged), exported, forbidden=["sk-1234567890abcdef1234567890"])
        assert_true("sk-1234567890" not in exported.read_text(encoding="utf-8"), "export contains no secret text")

        # 3. build_tasks_from_knowledge never duplicates diagnosis docs for 1, 2, or 3 valid docs.
        for doc_count in (1, 2, 3):
            repo = root / f"repo_{doc_count}"
            repo.mkdir(parents=True)
            kexp.create_subject_repo(repo)
            kdir = repo / "docs" / "project-knowledge"
            kdir.mkdir(parents=True, exist_ok=True)
            doc_defs = [
                ("doc-a", "Auth Token Guard", "auth/tokens.py", "verify_token checks revoked_subjects before SKEW_SECONDS"),
                ("doc-b", "Billing Ledger", "billing/ledger.py", "compute_charge_cents applies BILLING_ROUNDING_MODE"),
                ("doc-c", "Quota Limits", "config/limits.py", "resolve_grace uses DEFAULT_QUOTA_GRACE"),
            ]
            for doc_id, title, rel_path, stmt in doc_defs[:doc_count]:
                (kdir / f"{doc_id}.json").write_text(
                    json.dumps({
                        "id": doc_id,
                        "title": title,
                        "summary": stmt,
                        "claims": [{"statement": stmt, "sources": [{"type": "code", "path": rel_path}]}],
                    }),
                    encoding="utf-8",
                )
            _, derived = kexp.build_tasks_from_knowledge(repo, max_tasks=3)
            expected_len = 2 if doc_count <= 2 else 3
            diag_files = [t.expected_files for t in derived if t.kind == "diagnosis"]
            assert_true(
                len(derived) == expected_len and len(diag_files) == len(set(diag_files)),
                f"doc_count={doc_count}: no duplicate diagnosis tasks: {derived}",
            )

        # 4. _reset_facts_after_warmup clears warmup-ingested facts and restores sanitized baseline facts.
        src_r, ws_r = root / "src_repo", root / "ws_repo"
        (src_r / ".workflow" / "data").mkdir(parents=True)
        (ws_r / ".workflow" / "data").mkdir(parents=True)
        workflow_paths(src_r)["facts_store"].write_text(
            json.dumps({"file": "auth/tokens.py", "line": 10, "claim": "baseline fact sk-1234567890abcdef1234567890"}) + "\n",
            encoding="utf-8",
        )
        workflow_paths(ws_r)["facts_store"].write_text(
            json.dumps({"file": "auth/tokens.py", "line": 10, "claim": "warmup mutated fact"}) + "\n",
            encoding="utf-8",
        )
        restored = kexp._reset_facts_after_warmup(src_r, ws_r)
        ws_text = workflow_paths(ws_r)["facts_store"].read_text(encoding="utf-8")
        assert_true(
            restored == 1 and "warmup mutated fact" not in ws_text and "baseline fact" in ws_text and "sk-1234567890" not in ws_text,
            f"_reset_facts_after_warmup restores sanitized baseline facts: {ws_text}",
        )

    _test_sandbox_failure_handling(kexp)
    _test_sidecar_read_and_pairing(kexp)
    _test_sidecar_read_audit()


def _write_codex_session(home: Path, cwd: Path, started: str, outputs: list[str]) -> Path:
    """A minimal codex rollout file: session_meta (cwd, start) plus tool outputs."""
    day = home / "sessions" / started[:4] / started[5:7] / started[8:10]
    day.mkdir(parents=True, exist_ok=True)
    path = day / f"rollout-{started[11:19].replace(':', '')}-{len(list(day.iterdir()))}.jsonl"
    lines = [json.dumps({"timestamp": started, "type": "session_meta", "payload": {"cwd": str(cwd), "timestamp": started}})]
    for idx, text in enumerate(outputs):
        lines.append(json.dumps({"timestamp": started, "type": "response_item", "payload": {"type": "function_call_output", "call_id": f"c{idx}", "output": text}}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _test_sandbox_failure_handling(kexp) -> None:
    """Failed calls keep Exoma's error_type, codex sandbox launch failures are detected from the
    codex session log and retried (at most MAX_SANDBOX_RETRIES), and summaries count them
    without raw error text."""
    import os
    import time
    from datetime import datetime, timezone

    with tempfile.TemporaryDirectory(prefix="aw-kexp-sandbox-") as tmp:
        root = Path(tmp)
        ws = root / "ws"
        ws.mkdir()
        other = root / "other"
        other.mkdir()
        home = root / "codex-home"

        # 1. _failure_meta reads error_type/reason from the pointer's result.json; never text.
        result = root / "result.json"
        result.write_text(json.dumps({"ok": False, "meta": {"error_type": "invalid_evidence", "reason": "no grounded anchor here"}}), encoding="utf-8")
        meta = kexp._failure_meta({"ok": False, "output_path": str(result), "meta": {"error_type": "unknown"}})
        assert_true(
            meta == {"exoma_error_type": "invalid_evidence", "exoma_reason": None},
            f"_failure_meta keeps identifier-shaped error_type and drops prose: {meta}",
        )
        assert_true(
            kexp._failure_meta(None) == {"exoma_error_type": None, "exoma_reason": None},
            "_failure_meta tolerates a missing pointer",
        )

        # 2. Sandbox detection from codex session logs, matched by cwd and start time.
        old_home = os.environ.get("CODEX_HOME")
        os.environ["CODEX_HOME"] = str(home)
        try:
            since = time.time()
            assert_true(kexp.codex_sandbox_suspected(ws, since) is None, "no codex log -> None")
            now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            _write_codex_session(home, other, now, ["Failed to create unified exec process: CreateProcessWithLogonW failed: 267"])
            assert_true(kexp.codex_sandbox_suspected(ws, since) is None, "a session in another cwd is ignored")
            _write_codex_session(home, ws, now, ["Script completed", "ok output"])
            assert_true(kexp.codex_sandbox_suspected(ws, since) is False, "clean session in this cwd -> False")
            _write_codex_session(home, ws, now, ["grep hit: docs/acl.md:3: returns Access is denied for guests"])
            assert_true(kexp.codex_sandbox_suspected(ws, since) is False, "a bare 'Access is denied' in ordinary output is not a sign")
            (home / "sessions" / now[:4] / now[5:7] / now[8:10] / "garbage.jsonl").write_text('[1, 2]\n"x"\n', encoding="utf-8")
            assert_true(kexp.codex_sandbox_suspected(ws, since) is False, "non-dict JSON lines are skipped, not raised")
            assert_true(kexp.codex_sandbox_signal(ws, since) == "none", "clean sessions -> tier none")
            _write_codex_session(home, ws, now, ["Failed to create unified exec process: CreateProcessWithLogonW failed: 267", "Script completed"])
            assert_true(
                kexp.codex_sandbox_signal(ws, since) == "launch_failed" and kexp.codex_sandbox_suspected(ws, since) is True,
                "a launch failure the session recovered from -> launch_failed (suspected True)",
            )
            _write_codex_session(home, ws, now, ["rg: ./Windows\\WUModels: Access is denied. (os error 5)"])
            assert_true(kexp.codex_sandbox_signal(ws, since) == "shell_fallback", "rg walking C:\\ -> shell_fallback outranks launch_failed")
            _write_codex_session(home, ws, now, ["Set-Location : Access is denied"])
            assert_true(kexp.codex_sandbox_suspected(ws, since) is True, "access-denied tool output -> True")
            assert_true(kexp.codex_sandbox_suspected(ws, since + 3600) is None, "sessions started before `since` are ignored")
            assert_true(kexp.codex_sandbox_signal(ws, since + 3600) is None, "no matching session -> signal None")
        finally:
            if old_home is None:
                os.environ.pop("CODEX_HOME", None)
            else:
                os.environ["CODEX_HOME"] = old_home

        # 3. Retry: only a failed call with sandbox_suspected=True is repeated, at most twice.
        orig_raw = kexp._run_delegated_task_raw
        try:
            seen: list[str] = []

            def _always_sandbox(repo, bash, *, session_id, command, prompt, timeout):
                seen.append(session_id)
                return {"ok": False, "error": "delegated analyze failed (1): x", "wall_seconds": 40.0,
                        "sandbox_suspected": True, "sandbox_signal": "launch_failed", "exoma_error_type": "invalid_evidence"}

            ckpt = root / "calls.jsonl"
            budget = kexp.CallBudget(max_consecutive_failures=2, checkpoint=ckpt, run_id="sb")
            kexp.set_active_budget(budget)
            kexp._run_delegated_task_raw = _always_sandbox
            out = kexp.run_delegated_task(ws, "bash", session_id="main_exp_PA_memory_eval_1", command="analyze", prompt="p", timeout=1.0)
            assert_true(
                seen == ["main_exp_PA_memory_eval_1", "main_exp_PA_memory_eval_1_r1", "main_exp_PA_memory_eval_1_r2"]
                and out["attempt"] == kexp.MAX_SANDBOX_RETRIES and out["ok"] is False,
                f"sandbox failure retried exactly MAX_SANDBOX_RETRIES times: {seen} {out.get('attempt')}",
            )
            assert_true(budget.stop_reason is None and budget.consecutive_failures == 0 and budget.consecutive_sandbox_failures == 3,
                        f"sandbox failures use their own counter, not the throttle guard: {budget.stop_reason} "
                        f"{budget.consecutive_failures} {budget.consecutive_sandbox_failures}")
            # A second fully failed task reaches the sandbox cap (6): the next call is refused.
            kexp.run_delegated_task(ws, "bash", session_id="main_exp_PA_memory_eval_2", command="analyze", prompt="p", timeout=1.0)
            try:
                kexp.run_delegated_task(ws, "bash", session_id="main_exp_PA_memory_eval_3", command="analyze", prompt="p", timeout=1.0)
            except kexp.BudgetExceeded as exc:
                assert_true("sandbox" in str(exc) and budget.consecutive_sandbox_failures == 6, f"sandbox cap stops the run: {exc}")
            else:
                raise AssertionError("run must stop after max_consecutive_sandbox_failures sandbox failures")
            ckpt_extra = ckpt.read_text(encoding="utf-8").splitlines()[3:]
            ckpt.write_text("\n".join(ckpt.read_text(encoding="utf-8").splitlines()[:3]) + "\n", encoding="utf-8")
            assert_true(len(ckpt_extra) == 3, f"second task checkpointed its 3 attempts before the stop: {len(ckpt_extra)}")
            rows = [json.loads(line) for line in ckpt.read_text(encoding="utf-8").splitlines()]
            assert_true(
                [r["attempt"] for r in rows] == [0, 1, 2]
                and all(r["sandbox_suspected"] is True and r["exoma_error_type"] == "invalid_evidence" for r in rows),
                f"every attempt is checkpointed with attempt, sandbox flag, and error_type: {rows}",
            )

            seen.clear()

            def _plain_failure(repo, bash, *, session_id, command, prompt, timeout):
                seen.append(session_id)
                return {"ok": False, "error": "delegated analyze failed (1): x", "wall_seconds": 5.0, "sandbox_suspected": False}

            kexp._run_delegated_task_raw = _plain_failure
            kexp.set_active_budget(kexp.CallBudget(max_consecutive_failures=5))
            out = kexp.run_delegated_task(ws, "bash", session_id="s_plain", command="analyze", prompt="p", timeout=1.0)
            assert_true(seen == ["s_plain"] and out["attempt"] == 0, f"non-sandbox failure is not retried: {seen}")

            seen.clear()
            calls = {"n": 0}

            def _recovers(repo, bash, *, session_id, command, prompt, timeout):
                calls["n"] += 1
                if calls["n"] == 1:
                    return {"ok": False, "error": "failed (1)", "wall_seconds": 5.0, "sandbox_suspected": True}
                return {"ok": True, "usage": {}, "wall_seconds": 60.0, "sandbox_suspected": False}

            kexp._run_delegated_task_raw = _recovers
            kexp.set_active_budget(None)
            out = kexp.run_delegated_task(ws, "bash", session_id="s_rec", command="analyze", prompt="p", timeout=1.0)
            assert_true(out["ok"] is True and out["attempt"] == 1 and calls["n"] == 2, f"retry stops at first success: {out}")
        finally:
            kexp._run_delegated_task_raw = orig_raw
            kexp.set_active_budget(None)

        # 4. Summaries count sandbox/retry/exoma types and stay free of raw error text.
        ca = kexp.summarize_checkpoint(ckpt)
        assert_true(
            ca["failed_by_exoma_type"] == {"invalid_evidence": 3}
            and ca["sandbox_suspected_calls"] == 3
            and ca["sandbox_signals"] == {"launch_failed": 3}
            and ca["sandbox_degraded_calls"] == 3
            and ca["retried_calls"] == 2
            and "error\"" not in json.dumps(ca)
            and "failed (1)" not in json.dumps(ca),
            f"summarize_checkpoint counts sandbox and exoma types without error text: {ca}",
        )
        agg = kexp._aggregate_rows([
            {"ok": True, "passed": True, "sandbox_suspected": False, "sandbox_signal": "none", "attempt": 0},
            {"ok": True, "passed": False, "sandbox_suspected": True, "sandbox_signal": "launch_failed", "attempt": 1},
            {"ok": False, "passed": False, "sandbox_suspected": True, "sandbox_signal": "launch_failed", "attempt": 2},
            {"ok": True, "passed": True, "sandbox_suspected": True, "sandbox_signal": "shell_fallback", "attempt": 0},
        ])
        assert_true(
            agg["passed"] == 2 and agg["passed_of_ok"] == 2 and agg["pass_rate_of_ok"] == round(2 / 3, 4)
            and agg["sandbox_suspected_tasks"] == 3 and agg["retried_tasks"] == 2
            and agg["sandbox_signals"] == {"launch_failed": 2, "none": 1, "shell_fallback": 1}
            and agg["sandbox_degraded_tasks"] == 2,
            f"aggregate separates pass rate over ok calls and counts sandbox tiers/retried tasks: {agg}",
        )
        # Merged reports pool the same fields (older buckets without them pool as zero).
        pooled = kexp._pool_summary_buckets([agg, {"tasks": 2, "passed": 1, "ok_calls": 2, "failed_calls": 0}])
        assert_true(
            pooled["tasks"] == 6 and pooled["passed_of_ok"] == 3 and pooled["pass_rate_of_ok"] == 0.6
            and pooled["sandbox_suspected_tasks"] == 3 and pooled["sandbox_degraded_tasks"] == 2
            and pooled["retried_tasks"] == 2 and pooled["sandbox_signals"] == agg["sandbox_signals"],
            f"_pool_summary_buckets keeps ok-only pass rate and sandbox counts: {pooled}",
        )

    # 5. Workspace root: unset -> tempfile default; flag/env -> tempfiles land under it.
    import argparse
    import os

    old_env = os.environ.pop("AW_EXP_WORKSPACE_ROOT", None)
    try:
        kexp.set_workspace_root(None)
        assert_true(kexp.workspace_root() is None, "no root configured -> tempfile default")
        with tempfile.TemporaryDirectory(prefix="aw-kexp-root-") as rtmp:
            root = Path(rtmp) / "exp-root"
            parser = argparse.ArgumentParser()
            kexp.add_budget_args(parser)
            args = parser.parse_args(["--workspace-root", str(root)])
            assert_true(kexp.configure_budget_from_args(args) is None, "all-default budget flags still install no budget")
            assert_true(root.is_dir() and kexp.workspace_root() == str(root.resolve()), f"--workspace-root is created and used: {kexp.workspace_root()}")
            with tempfile.TemporaryDirectory(prefix="aw-ws-", dir=kexp.workspace_root()) as ws_tmp:
                assert_true(Path(ws_tmp).parent == root.resolve(), f"tempfile honours the root: {ws_tmp}")
            capped = kexp.configure_budget_from_args(parser.parse_args(["--max-consecutive-sandbox-failures", "4"]))
            assert_true(
                capped is not None and capped.max_consecutive_sandbox_failures == 4,
                "a non-default sandbox cap alone installs a budget",
            )
            kexp.set_active_budget(None)
            kexp.set_workspace_root(None)
            os.environ["AW_EXP_WORKSPACE_ROOT"] = str(root / "from-env")
            assert_true(kexp.workspace_root() == str((root / "from-env").resolve()), "AW_EXP_WORKSPACE_ROOT is honoured")
            kexp.set_workspace_root(None)
    finally:
        os.environ.pop("AW_EXP_WORKSPACE_ROOT", None)
        if old_env is not None:
            os.environ["AW_EXP_WORKSPACE_ROOT"] = old_env
        kexp.set_workspace_root(None)


def _write_codex_calls(home: Path, cwd: Path, started: str, calls: list[tuple[str, str, str]]) -> Path:
    """A codex rollout with tool calls and their outputs: (call type, call input, output text)."""
    day = home / "sessions" / started[:4] / started[5:7] / started[8:10]
    day.mkdir(parents=True, exist_ok=True)
    path = day / f"rollout-calls-{len(list(day.iterdir()))}.jsonl"
    lines = [json.dumps({"timestamp": started, "type": "session_meta", "payload": {"cwd": str(cwd), "timestamp": started}})]
    for idx, (kind, spec, output) in enumerate(calls):
        field = "input" if kind == "custom_tool_call" else "arguments"
        out_kind = "custom_tool_call_output" if kind == "custom_tool_call" else "function_call_output"
        lines.append(json.dumps({"timestamp": started, "type": "response_item", "payload": {"type": kind, "call_id": f"k{idx}", field: spec}}))
        lines.append(json.dumps({"timestamp": started, "type": "response_item", "payload": {"type": out_kind, "call_id": f"k{idx}", "output": [{"type": "input_text", "text": output}]}}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _test_sidecar_read_and_pairing(kexp) -> None:
    """Sidecar reads are detected from codex logs, an unread call in a memory/knowledge arm is
    repeated with the workspace's Exoma state restored, warmups and per-task rows are recorded,
    reports carry the Exoma build, merge refuses mixed builds, and --compare pairs two builds
    task by task with symmetric exclusions."""
    import os
    import time
    from datetime import datetime, timezone

    read_cmd = "const r = await tools.exec_command({cmd:\"Get-Content -LiteralPath '.workflow/data/sessions/s1/runtime/leads.json'\",workdir:\"E:\\\\x\"})"
    launch_fail = "Script failed\nScript error:\nexec_command failed: CreateProcessWithLogonW failed: 267"
    not_found = "Script completed\nOutput:\nGet-Content : Cannot find path 'C:\\x\\runtime\\leads.json' because it does not exist."
    read_ok = "Script completed\nWall time 1.0 seconds\nOutput:\n{\"leads\": []}"

    with tempfile.TemporaryDirectory(prefix="aw-kexp-sidecar-") as tmp:
        root = Path(tmp)
        home = root / "codex-home"
        old_home = os.environ.get("CODEX_HOME")
        os.environ["CODEX_HOME"] = str(home)
        try:
            # 1. Detection: no log -> None; failed or missing reads -> unread; any clean read -> read.
            since = time.time()
            now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            ws_none, ws_fail, ws_recover, ws_func, ws_noread = (root / n for n in ("n", "f", "r", "fc", "nr"))
            for ws in (ws_none, ws_fail, ws_recover, ws_func, ws_noread):
                ws.mkdir()
            assert_true(kexp.codex_sidecar_read(ws_none, since) is None, "no codex log -> sidecar None")
            _write_codex_calls(home, ws_fail, now, [("custom_tool_call", read_cmd, launch_fail), ("custom_tool_call", read_cmd, not_found)])
            assert_true(kexp.codex_sidecar_read(ws_fail, since) == "unread", "launch failure then path-not-found -> unread")
            _write_codex_calls(home, ws_recover, now, [("custom_tool_call", read_cmd, launch_fail), ("custom_tool_call", read_cmd, read_ok)])
            assert_true(kexp.codex_sidecar_read(ws_recover, since) == "read", "a later clean read -> read")
            _write_codex_calls(home, ws_func, now, [("function_call", "{\"command\": \"cat C:\\\\w\\\\runtime\\\\facts.json\"}", "{\"facts\": []}")])
            assert_true(kexp.codex_sidecar_read(ws_func, since) == "read", "function_call with a backslash path -> read")
            _write_codex_calls(home, ws_noread, now, [("custom_tool_call", "rg -n token src", read_ok)])
            assert_true(kexp.codex_sidecar_read(ws_noread, since) == "unread", "a session that never asks for the sidecars -> unread")
            assert_true(kexp.codex_sidecar_read(ws_recover, since + 3600) is None, "sessions before `since` are ignored")
            assert_true(kexp.codex_sandbox_signal(ws_fail, since) == "launch_failed", "sandbox tiers still read after the refactor")

            # Content check (harness path, with session_id): read only when text from every
            # non-empty sidecar of that session appears in a tool output.
            fact = "invoice totals are recomputed by RecalculateInvoiceJob nightly"
            knowledge = {"title": "Billing", "body": "Tenant billing runs through the BillingCycleService pipeline"}

            def _session(ws: Path, sid: str, facts, know) -> None:
                rt = Path(workflow_paths(ws)["sessions_dir"]) / f"{sid}--abc123" / "runtime"
                rt.mkdir(parents=True, exist_ok=True)
                (rt / "leads.json").write_text("null", encoding="utf-8")
                (rt / "facts.json").write_text(json.dumps(facts, indent=2), encoding="utf-8")
                (rt / "knowledge.json").write_text(json.dumps(know, indent=2), encoding="utf-8")

            ws_c1, ws_c2, ws_c3, ws_c4 = (root / n for n in ("c1", "c2", "c3", "c4"))
            for ws in (ws_c1, ws_c2, ws_c3, ws_c4):
                ws.mkdir()
                _session(ws, "s_fk", [fact], [knowledge])
                _session(ws, "s_fk_r1", ["a different retry fact that must not be matched"], [])
            both = "Script completed\nOutput:\n[\n  \"" + fact + "\"\n]\n[{\"title\": \"Billing\", \"body\": \"" + knowledge["body"] + "\"}]"
            _write_codex_calls(home, ws_c1, now, [("custom_tool_call", "$p='E:\\\\w'; Get-Content (Join-Path $p 'x')", "Get-Content : Cannot find path 'y' because it does not exist.\n" + both)])
            assert_true(kexp.codex_sidecar_read(ws_c1, since, "s_fk") == "read", "content from every non-empty sidecar seen -> read, whatever the command or error text around it")
            _write_codex_calls(home, ws_c2, now, [("custom_tool_call", "Get-Content runtime/facts.json", "Script completed\nOutput:\n" + fact)])
            assert_true(kexp.codex_sidecar_read(ws_c2, since, "s_fk") == "unread", "facts read but knowledge.json never seen -> unread")
            _write_codex_calls(home, ws_c3, now, [("custom_tool_call", "Get-Content runtime/leads.json", launch_fail)])
            assert_true(kexp.codex_sidecar_read(ws_c3, since, "s_fk") == "unread", "a failed read shows no sidecar text -> unread")
            _session(ws_c4, "s_empty", [], [])
            _write_codex_calls(home, ws_c4, now, [("custom_tool_call", "rg x", read_ok)])
            assert_true(kexp.codex_sidecar_read(ws_c4, since, "s_empty") == "empty", "sidecars with nothing in them -> empty")
            assert_true(kexp.codex_sidecar_read(ws_c4, since, "s_missing") == "empty", "a session without sidecar files -> empty")
        finally:
            if old_home is None:
                os.environ.pop("CODEX_HOME", None)
            else:
                os.environ["CODEX_HOME"] = old_home

        # 2. Retry on unread sidecars with the workspace's Exoma state restored before each repeat.
        ws = root / "ws"
        data = Path(workflow_paths(ws)["data_dir"])
        (data / "sessions").mkdir(parents=True)
        (data / "facts.jsonl").write_text("seed\n", encoding="utf-8")
        usage = Path(workflow_paths(ws)["usage_stream"])
        usage.write_text("", encoding="utf-8")
        state_root = root / "state-root"
        kexp.set_workspace_root(state_root)
        orig_raw = kexp._run_delegated_task_raw
        try:
            seen: list[str] = []
            plan = {"reads": ["unread", "unread", "read"]}

            def _sidecar_flaky(repo, bash, *, session_id, command, prompt, timeout):
                seen.append(session_id)
                n = len(seen) - 1
                with (data / "evidence.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(f"attempt{n}\n")
                (data / "facts.jsonl").write_text(f"seed\nlearned{n}\n", encoding="utf-8")
                (data / "sessions" / f"s{n}").mkdir(exist_ok=True)
                with usage.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"actual_input_tokens": 10}) + "\n")
                return {"ok": True, "usage": {"actual_input_tokens": 10}, "wall_seconds": 1.0,
                        "sandbox_suspected": True, "sandbox_signal": "launch_failed", "sidecar_read": plan["reads"][n]}

            ckpt = root / "sidecar.jsonl"
            budget = kexp.CallBudget(checkpoint=ckpt, run_id="sc")
            kexp.set_active_budget(budget)
            kexp._run_delegated_task_raw = _sidecar_flaky
            out = kexp.run_delegated_task(ws, "bash", session_id="main_exp_PA_memory_eval_0", command="analyze", prompt="p", timeout=1.0, require_sidecar=True)
            assert_true(
                seen == ["main_exp_PA_memory_eval_0", "main_exp_PA_memory_eval_0_r1", "main_exp_PA_memory_eval_0_r2"]
                and out["attempt"] == 2 and out["sidecar_read"] == "read" and out["sidecar_required"] is True,
                f"unread sidecars are repeated until read: {seen} {out.get('attempt')} {out.get('sidecar_read')}",
            )
            assert_true(
                (data / "evidence.jsonl").read_text(encoding="utf-8") == "attempt2\n"
                and (data / "facts.jsonl").read_text(encoding="utf-8") == "seed\nlearned2\n",
                "state left by the disrupted attempts is rolled back before each repeat",
            )
            assert_true(
                len(usage.read_text(encoding="utf-8").splitlines()) == 3
                and sorted(p.name for p in (data / "sessions").iterdir()) == ["s0", "s1", "s2"],
                "the usage stream and session logs are kept across restores",
            )
            assert_true(not any(state_root.iterdir()), f"saved state is removed afterwards: {list(state_root.iterdir())}")
            rows = [json.loads(line) for line in ckpt.read_text(encoding="utf-8").splitlines()]
            assert_true(
                [r.get("sidecar_read") for r in rows] == ["unread", "unread", "read"]
                and all(r.get("sidecar_required") is True for r in rows)
                and budget.consecutive_sandbox_failures == 0,
                f"checkpoint records sidecar reads; a read resets the sandbox counter: {rows} {budget.consecutive_sandbox_failures}",
            )
            plan["reads"] = ["unread"] * 6
            seen.clear()
            kexp.run_delegated_task(ws, "bash", session_id="s_never", command="analyze", prompt="p", timeout=1.0, require_sidecar=True)
            assert_true(len(seen) == 3 and budget.consecutive_sandbox_failures == 3, f"unread after every retry counts toward the sandbox cap: {budget.consecutive_sandbox_failures}")
            seen.clear()
            kexp.set_active_budget(None)
            out = kexp.run_delegated_task(ws, "bash", session_id="s_baseline", command="analyze", prompt="p", timeout=1.0)
            assert_true(seen == ["s_baseline"] and out["sidecar_required"] is False, "without require_sidecar an unread call is not repeated")
        finally:
            kexp._run_delegated_task_raw = orig_raw
            kexp.set_active_budget(None)
            kexp.set_workspace_root(None)

        ca = kexp.summarize_checkpoint(ckpt)
        assert_true(
            ca["sidecar_read_calls"] == 1 and ca["sidecar_unread_calls"] == 5 and ca["sidecar_unread_required_calls"] == 5,
            f"summarize_checkpoint counts sidecar reads: {ca}",
        )
        agg = kexp._aggregate_rows([
            {"ok": True, "sidecar_read": "read"},
            {"ok": True, "sidecar_read": "unread"},
            {"ok": True, "sidecar_read": "empty"},
            {"ok": True, "sidecar_read": None},
        ])
        pooled = kexp._pool_summary_buckets([agg, {"tasks": 1, "passed": 0}])
        assert_true(
            agg["sidecar_read_tasks"] == 1 and agg["sidecar_unread_tasks"] == 1 and agg["sidecar_empty_tasks"] == 1
            and pooled["sidecar_read_tasks"] == 1 and pooled["sidecar_unread_tasks"] == 1 and pooled["sidecar_empty_tasks"] == 1,
            f"aggregates count sidecar read/unread/empty and pool them: {agg} {pooled}",
        )
        empty_ckpt = root / "empty.jsonl"
        empty_ckpt.write_text(
            json.dumps({"ok": True, "sidecar_read": "empty", "sidecar_required": True, "session_id": "x"}) + "\n"
            + json.dumps({"ok": True, "sidecar_read": "empty", "session_id": "y"}) + "\n",
            encoding="utf-8",
        )
        ca_empty = kexp.summarize_checkpoint(empty_ckpt)
        assert_true(
            ca_empty["sidecar_empty_calls"] == 2 and ca_empty["sidecar_empty_required_calls"] == 1,
            f"summarize_checkpoint counts empty sidecar checks, and those in arms that need them: {ca_empty}",
        )
        assert_true(
            kexp.warmup_record({"ok": True, "sidecar_read": "unread"})["valid"] is False
            and kexp.warmup_record({"ok": True, "sidecar_read": "read", "attempt": 1}) == {"ok": True, "sidecar_read": "read", "sandbox_signal": None, "attempt": 1, "valid": True}
            and kexp.warmup_record(None)["valid"] is False,
            "warmup validity needs ok and no unread sidecars",
        )

        # 3. Task digests, source fingerprints and the Exoma build stamp.
        task = kexp.ExpTask("t1", "analyze", "why", ("a.py",), (("x",),), "diagnosis")
        other = kexp.ExpTask("t1", "analyze", "why not", ("a.py",), (("x",),), "diagnosis")
        assert_true(kexp.task_digest(task) == kexp.task_digest(task) != kexp.task_digest(other), "task digest is stable and prompt-sensitive")
        metrics_row = kexp._extract_metrics(task, {"ok": True, "sidecar_read": "read"}, {"passed": True, "signal_score": 1.0, "file_coverage": 1.0, "certified_citations": 1, "total_citations": 1})
        assert_true(metrics_row["task_digest"] == kexp.task_digest(task) and metrics_row["sidecar_read"] == "read", "rows carry digest and sidecar state")
        src = root / "src"
        src.mkdir()
        _git(src, "init", "-q")
        _git(src, "config", "user.email", "t@example.invalid")
        _git(src, "config", "user.name", "t")
        (src / "a.py").write_text("x = 1\n", encoding="utf-8")
        _git(src, "add", "-A")
        _git(src, "commit", "-qm", "init")
        facts = Path(workflow_paths(src)["facts_store"])
        facts.parent.mkdir(parents=True, exist_ok=True)
        facts.write_text("{\"claim\": \"a\"}\n", encoding="utf-8")
        fp1 = kexp.source_fingerprint(src)
        assert_true(fp1 == kexp.source_fingerprint(src) and re.fullmatch(r"[0-9a-f]{16}", fp1), f"fingerprint is stable: {fp1}")
        facts.write_text("{\"claim\": \"b\"}\n", encoding="utf-8")
        assert_true(kexp.source_fingerprint(src) != fp1, "fingerprint changes with the source facts")
        build = kexp.exoma_build()
        assert_true(build["version"] and build["commit"] and re.fullmatch(r"[0-9a-f]{12}", build["commit"]), f"exoma_build reads version and commit: {build}")

        # 4. Reports, merge and --compare.
        def _row(idx, *, ok=True, passed=True, sidecar="read", signal="none", tokens=100):
            return {"index": idx, "task_digest": f"d{idx:015d}", "kind": "diagnosis", "ok": ok, "passed": passed,
                    "reuse_outcome": "miss", "sandbox_signal": signal, "sidecar_read": sidecar, "signal_score": 1.0 if passed else 0.5,
                    "file_coverage": 1.0, "input_tokens": tokens, "cached_input_tokens": 0, "output_tokens": 10,
                    "duration_seconds": 5.0, "attempt": 0}

        def _report(commit, memory_rows, baseline_rows, *, warm_valid=True, fingerprint="0123456789abcdef"):
            summary = {"baseline": kexp._aggregate_rows(baseline_rows), "memory": kexp._aggregate_rows(memory_rows)}
            return {
                "experiment_id": "EXP-023", "mode": "real", "timestamp": "2026-12-09T00:00:00Z",
                "provider": "codex", "model": "m", "effort": "medium",
                "exoma": {"version": "1.4.0", "commit": commit}, "projects_count": 1,
                "per_project": {"PA": {"summary": summary}}, "summary": summary,
                "by_project": {"PA": {
                    "source_fingerprint": fingerprint,
                    "task_rows": {"baseline": baseline_rows, "memory": memory_rows},
                    "warmup": {"memory": {"ok": True, "sidecar_read": "read", "sandbox_signal": "none", "attempt": 0, "valid": warm_valid}},
                }},
            }

        rep_a = _report("aaaaaaaaaaaa",
                        [_row(0, passed=True), _row(1, passed=True), _row(2, passed=False, tokens=300)],
                        [_row(0, ok=False, passed=False, sidecar=None), _row(1, sidecar=None)])
        rep_b = _report("bbbbbbbbbbbb",
                        [_row(0, passed=False), _row(1, sidecar="unread"), _row(2, passed=True, tokens=100)],
                        [_row(0, sidecar=None), _row(1, sidecar=None, signal="shell_fallback")])
        pa, pb = root / "a.json", root / "b.json"
        metrics.write_export(kexp.build_export_report(rep_a), pa, forbidden=["secret-repo"])
        metrics.write_export(kexp.build_export_report(rep_b), pb, forbidden=["secret-repo"])
        paired = kexp.compare_paired_reports(pa, pb)
        mem, base = paired["by_arm"]["memory"], paired["by_arm"]["baseline"]
        assert_true(
            mem["pairs"] == 3 and mem["valid_pairs"] == 2 and mem["excluded"] == {"sidecar_unread": 1}
            and mem["a_only_passed"] == 1 and mem["b_only_passed"] == 1 and mem["sign_test_p"] == 1.0
            and mem["mean_delta_input_tokens"] == -100.0,
            f"memory pairs: one sidecar exclusion, one win each, token delta B-A: {mem}",
        )
        assert_true(
            mem["shell_fallback_pairs"] == 0 and mem["without_shell_fallback"]["valid_pairs"] == 2
            and mem["without_shell_fallback"]["b_only_passed"] == 1
            and mem["a_sidecar_empty"] == 0 and mem["b_sidecar_empty"] == 0,
            f"without shell fallbacks the sensitivity subset equals the compared pairs: {mem}",
        )
        assert_true(
            base["valid_pairs"] == 1 and base["excluded"] == {"failed_call": 1}
            and base["shell_fallback_pairs"] == 1 and base["a_shell_fallback"] == 0 and base["b_shell_fallback"] == 1
            and base["without_shell_fallback"]["valid_pairs"] == 0,
            f"a failed call is excluded; a shell fallback stays in and is left out only of the sensitivity subset: {base}",
        )
        metrics.write_export(paired, root / "paired.json", forbidden=["secret-repo"])
        table = kexp.format_paired_table(paired)
        assert_true("Sensitivity" in table and "shell_fallback=1 (A 0, B 1)" in table, f"paired table renders both views: {table}")

        rep_b_warm = _report("bbbbbbbbbbbb", [_row(0), _row(1), _row(2)], [_row(0, sidecar=None), _row(1, sidecar=None)], warm_valid=False)
        pbw = root / "bw.json"
        metrics.write_export(kexp.build_export_report(rep_b_warm), pbw)
        mem_w = kexp.compare_paired_reports(pa, pbw)["by_arm"]["memory"]
        assert_true(mem_w["excluded"] == {"warmup_invalid": 3}, f"an invalid warmup excludes the whole arm: {mem_w}")

        def _refused(path_b, what):
            try:
                kexp.compare_paired_reports(pa, path_b)
            except ValueError:
                return
            raise AssertionError(f"--compare must refuse {what}")

        same = root / "same.json"
        metrics.write_export(kexp.build_export_report(_report("aaaaaaaaaaaa", [_row(0), _row(1), _row(2)], [_row(0), _row(1)])), same)
        _refused(same, "two reports of the same Exoma build")
        moved = root / "moved.json"
        metrics.write_export(kexp.build_export_report(_report("cccccccccccc", [_row(0), _row(1), _row(2)], [_row(0), _row(1)], fingerprint="fedcba9876543210")), moved)
        _refused(moved, "a different source fingerprint")
        other_task = _report("cccccccccccc", [_row(0), _row(1), _row(2)], [_row(0), _row(1)])
        other_task["by_project"]["PA"]["task_rows"]["memory"][2]["task_digest"] = "ffffffffffffffff"
        changed = root / "changed.json"
        metrics.write_export(kexp.build_export_report(other_task), changed)
        _refused(changed, "a different task at the same index")
        unstamped = _report("cccccccccccc", [_row(0), _row(1), _row(2)], [_row(0), _row(1)])
        unstamped.pop("exoma")
        legacy = root / "legacy.json"
        metrics.write_export(kexp.build_export_report(unstamped), legacy)
        _refused(legacy, "a report without an Exoma build stamp")

        merged = kexp.merge_real_reports([pa, pa])
        assert_true(
            merged["exoma"] == rep_a["exoma"] and sorted(merged["by_project"]) == ["PA", "PB"]
            and merged["by_project"]["PB"]["source_fingerprint"] == "0123456789abcdef",
            f"merge keeps the build stamp and relabels per-project detail: {sorted(merged.get('by_project') or {})}",
        )
        try:
            kexp.merge_real_reports([pa, pb])
        except ValueError as exc:
            assert_true("Exoma" in str(exc), f"mixed-build refusal names Exoma: {exc}")
        else:
            raise AssertionError("merge_real_reports must refuse reports from different Exoma builds")
        try:
            kexp.merge_real_reports([pa, legacy])
        except ValueError:
            pass
        else:
            raise AssertionError("merge_real_reports must refuse mixing stamped and unstamped reports")


def _audit_rollout(home: Path, cwd: str, started: str, calls: list[tuple[str, str]], tokens: tuple[int, int, int]) -> None:
    """A codex rollout for the sidecar audit: tool calls (input, output) plus a token total."""
    day = home / "sessions" / started[:4] / started[5:7] / started[8:10]
    day.mkdir(parents=True, exist_ok=True)
    path = day / f"rollout-audit-{len(list(day.iterdir()))}.jsonl"
    lines = [json.dumps({"timestamp": started, "type": "session_meta", "payload": {"cwd": cwd, "timestamp": started}})]
    for idx, (spec, output) in enumerate(calls):
        lines.append(json.dumps({"timestamp": started, "type": "response_item", "payload": {"type": "custom_tool_call", "call_id": f"a{idx}", "input": spec}}))
        lines.append(json.dumps({"timestamp": started, "type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": f"a{idx}", "output": [{"type": "input_text", "text": output}]}}))
    usage = {"input_tokens": tokens[0], "cached_input_tokens": tokens[1], "output_tokens": tokens[2]}
    lines.append(json.dumps({"timestamp": started, "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": usage}}}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _test_sidecar_read_audit() -> None:
    """The strict sidecar audit (EXP-040 sensitivity): a read needs a sidecar call that ran and no
    error naming that file; sidecar prose that says "does not exist" is still a read; calls match
    rollouts by token totals and arm; the paired table gains strict exclusions only for
    memory/knowledge arms, warmups included, and keeps the lenient table unchanged."""
    from datetime import datetime, timedelta, timezone

    from tools.maintain import audit_sidecar_reads as audit

    rel = "Get-Content -Raw '.workflow/data/sessions/s/runtime/facts.json'"
    absolute = "Get-Content -Raw 'E:\\\\w\\\\PA\\\\memory\\\\.workflow\\\\data\\\\sessions\\\\s\\\\runtime\\\\facts.json'"
    multi = "Get-Content 'E:\\\\w\\\\runtime\\\\facts.json'; Get-Content 'E:\\\\w\\\\runtime\\\\knowledge.json'"
    launch_fail = "Script failed\nexec_command failed: CreateProcessWithLogonW failed: 267"
    missing = "Get-Content : Cannot find path '.workflow/data/sessions/s/runtime/facts.json' because it does not exist."
    prose = '{"facts": [{"text": "the named route it defines does not exist in the running app"}]}'
    missing_knowledge = "{\"facts\": []}\nGet-Content : Cannot find path 'E:\\w\\runtime\\knowledge.json' because it does not exist."

    def scan(calls):
        lines = [json.dumps({"type": "session_meta", "payload": {"cwd": "x"}})]
        for idx, (spec, output) in enumerate(calls):
            lines.append(json.dumps({"type": "response_item", "payload": {"type": "custom_tool_call", "call_id": f"c{idx}", "input": spec}}))
            lines.append(json.dumps({"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": f"c{idx}", "output": output}}))
        return audit.scan_rollout(lines)

    got = scan([(rel, launch_fail)])
    assert_true(got["attempted"] and not got["read"], f"a launch failure is an attempt, not a read: {got}")
    got = scan([(rel, missing), (absolute, prose)])
    assert_true(
        got["read"] and got["first_try_failed"] and got["recovered"] and got["recovered_by_absolute_path"],
        f"missing relative path, then an absolute read whose text says 'does not exist' -> read: {got}",
    )
    got = scan([(multi, missing_knowledge)])
    assert_true(got["read"] and got["files_read"] == ["facts"], f"a missing knowledge.json leaves facts.json read: {got}")
    got = scan([("rg -n token src", "{}")])
    assert_true(not got["attempted"] and not got["read"], f"no sidecar call -> not attempted: {got}")

    with tempfile.TemporaryDirectory(prefix="aw-sidecar-audit-") as tmp:
        home = Path(tmp) / "codex"
        run_a, run_b = "20261210T050000Z", "20261210T060000Z"
        when = lambda run, minutes: (datetime.strptime(run, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc) + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
        # Build A: warmup read, task read. Build B: warmup read, task never read its sidecar.
        _audit_rollout(home, "E:\\w\\aw-kexp-real-a\\PA\\memory", when(run_a, 1), [(absolute, prose)], (100, 50, 10))
        _audit_rollout(home, "E:\\w\\aw-kexp-real-a\\PA\\memory", when(run_a, 2), [(rel, missing), (absolute, prose)], (200, 50, 20))
        _audit_rollout(home, "E:\\w\\aw-kexp-real-a\\PA\\baseline_0", when(run_a, 3), [], (300, 50, 30))
        _audit_rollout(home, "E:\\w\\aw-kexp-real-b\\PA\\memory", when(run_b, 1), [(absolute, prose)], (110, 50, 11))
        _audit_rollout(home, "E:\\w\\aw-kexp-real-b\\PA\\memory", when(run_b, 2), [(rel, launch_fail)], (210, 50, 21))
        _audit_rollout(home, "E:\\w\\aw-kexp-real-b\\PA\\baseline_0", when(run_b, 3), [], (310, 50, 31))

        def ckpt_row(run, seq, sid, tokens, signal="shell_fallback", sidecar="read"):
            return {"run_id": run, "seq": seq, "session_id": sid, "ok": True, "attempt": 0, "reuse_outcome": "no_prior",
                    "sandbox_signal": signal, "sidecar_read": sidecar,
                    "input_tokens": tokens[0], "cached_input_tokens": tokens[1], "output_tokens": tokens[2]}

        rows_a = [ckpt_row(run_a, 1, "main_exp_PA_memory_warm", (100, 50, 10)), ckpt_row(run_a, 2, "main_exp_PA_memory_eval_0", (200, 50, 20)),
                  ckpt_row(run_a, 3, "main_exp_PA_baseline_0", (300, 50, 30), sidecar="empty")]
        rows_b = [ckpt_row(run_b, 1, "main_exp_PA_memory_warm", (110, 50, 11)), ckpt_row(run_b, 2, "main_exp_PA_memory_eval_0", (210, 50, 21)),
                  ckpt_row(run_b, 3, "main_exp_PA_baseline_0", (310, 50, 31), sidecar="empty"),
                  {"run_id": run_b, "seq": 4, "session_id": "main_exp_PA_memory_eval_1", "ok": True, "attempt": 0, "reuse_outcome": "hit",
                   "sandbox_signal": None, "sidecar_read": None, "input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}]
        rollouts = audit.load_rollouts(home, "aw-kexp-real-", datetime(2026, 12, 10, 4, tzinfo=timezone.utc), datetime(2026, 12, 10, 8, tzinfo=timezone.utc))
        assert_true(len(rollouts) == 6, f"six rollouts load with their arms: {[r['arm'] for r in rollouts]}")
        aud_a, aud_b = audit.audit_checkpoint(rows_a, rollouts), audit.audit_checkpoint(rows_b, rollouts)
        states_b = [r["strict"] for r in aud_b]
        assert_true(states_b == ["read", "attempted_not_read", "not_attempted", "no_session"], f"strict states by token match: {states_b}")
        assert_true(all(r.get("output_tokens_match", True) for r in aud_a + aud_b), "output token totals agree")
        table = audit._call_table(aud_b)
        assert_true(table["lenient_read_but_not_strict"] == 1 and table["unmatched"] == 0, f"call table counts the lenient-only read: {table}")

        def task(tokens, passed):
            return {"index": 0, "task_digest": "d0", "ok": True, "passed": passed, "sidecar_read": "read", "sandbox_signal": "shell_fallback",
                    "input_tokens": tokens[0], "cached_input_tokens": tokens[1], "output_tokens": tokens[2]}

        def report(build, mem, base):
            return {"exoma": {"version": build, "commit": build}, "by_project": {"PA": {
                "source_fingerprint": "f", "warmup": {"memory": {"ok": True, "sidecar_read": "read", "valid": True}},
                "task_rows": {"baseline": [{**base, "sidecar_read": "empty"}], "memory": [mem]}}}}

        rep_a = report("a", task((200, 50, 20), True), task((300, 50, 30), False))
        rep_b = report("b", task((210, 50, 21), False), task((310, 50, 31), True))
        paired = audit.paired_sensitivity(rep_a, rep_b, aud_a, aud_b)
        assert_true(paired["lenient"]["memory"]["valid_pairs"] == 1, f"lenient keeps the pair: {paired['lenient']}")
        assert_true(paired["strict"]["memory"]["excluded"] == {"sidecar_not_strictly_read": 1}, f"strict drops it: {paired['strict']}")
        assert_true(paired["strict"]["baseline"] == paired["lenient"]["baseline"], "baseline is untouched by the strict criterion")
        # A warmup that never read its sidecar excludes every pair it seeded.
        aud_b[0]["strict"] = "attempted_not_read"
        rec = audit._task_record(rep_a["by_project"]["PA"]["task_rows"]["memory"][0], aud_a, "memory")
        reason = audit.strict_reason("memory", None, rec, rec, aud_a[0], aud_b[0])
        assert_true(reason == "warmup_not_strictly_read", f"strict warmup check: {reason}")

    # Each project's warmup comes from its own run, even when its first task row is a
    # zero-token reuse hit: the hit must not borrow another run's zero-token row and with it
    # another project's warmup. Rows matching no call, or several, fail closed.
    def call(run, seq, sid, tokens, strict, lenient="read"):
        return {"run_id": run, "seq": seq, "arm": audit._arm_of_session(sid), "role": "warmup" if sid.endswith("_warm") else "task",
                "strict": strict, "lenient": lenient, "input_tokens": tokens[0], "cached_input_tokens": tokens[1], "output_tokens": tokens[2]}

    hit = {"index": 0, "task_digest": "h", "ok": True, "passed": True, "sidecar_read": None, "reuse_outcome": "hit",
           "input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}

    def fk_task(index, tokens, passed=True):
        return {"index": index, "task_digest": f"d{index}", "ok": True, "passed": passed, "sidecar_read": "read",
                "input_tokens": tokens[0], "cached_input_tokens": tokens[1], "output_tokens": tokens[2]}

    aud_a = [call("r1", 1, "main_exp_PA_full-knowledge_warm", (10, 0, 1), "attempted_not_read"),
             call("r1", 2, "main_exp_PA_full-knowledge_eval_0", (0, 0, 0), "no_session", lenient=None),
             call("r1", 3, "main_exp_PA_full-knowledge_eval_1", (11, 0, 1), "read"),
             call("r2", 1, "main_exp_PA_full-knowledge_warm", (20, 0, 2), "read"),
             call("r2", 2, "main_exp_PA_full-knowledge_eval_1", (21, 0, 2), "read")]
    aud_b = [call("s1", 1, "main_exp_PA_full-knowledge_warm", (30, 0, 3), "attempted_not_read"),
             call("s1", 2, "main_exp_PA_full-knowledge_eval_0", (31, 0, 3), "read"),
             call("s1", 3, "main_exp_PA_full-knowledge_eval_1", (32, 0, 3), "read"),
             call("s2", 1, "main_exp_PA_full-knowledge_warm", (40, 0, 4), "read"),
             call("s2", 2, "main_exp_PA_full-knowledge_eval_0", (41, 0, 4), "read"),
             call("s2", 3, "main_exp_PA_full-knowledge_eval_1", (42, 0, 4), "read")]

    def two_projects(build, rows_p1, rows_p2):
        warm = {"full-knowledge": {"ok": True, "sidecar_read": "read", "valid": True}}
        return {"exoma": {"version": build, "commit": build}, "by_project": {
            "P1": {"source_fingerprint": "f1", "warmup": warm, "task_rows": {"full-knowledge": rows_p1}},
            "P2": {"source_fingerprint": "f2", "warmup": warm, "task_rows": {"full-knowledge": rows_p2}}}}

    # P1 ran as r1 / s1; P2 ran as r2 / s2, and on build A its first row is a reuse hit.
    rep_a = two_projects("a", [fk_task(0, (99, 0, 9)), fk_task(1, (11, 0, 1))], [hit, fk_task(1, (21, 0, 2))])
    rep_a["by_project"]["P1"]["task_rows"]["full-knowledge"][0] = {**hit, "index": 0}
    rep_b = two_projects("b", [fk_task(0, (31, 0, 3)), fk_task(1, (32, 0, 3))], [fk_task(0, (41, 0, 4)), fk_task(1, (42, 0, 4))])
    assert_true(audit._task_record(hit, aud_a, "full-knowledge") is audit.NO_SESSION, "a zero-token row is no_session, not another run's row")
    assert_true(audit._run_of([audit.NO_SESSION, audit._task_record(fk_task(1, (21, 0, 2)), aud_a, "full-knowledge")]) == "r2",
                "a project's run comes from its own calls with a session")
    paired = audit.paired_sensitivity(rep_a, rep_b, aud_a, aud_b)
    got = sorted((e["project"], e["task"], e["reason"]) for e in paired["strict_only_exclusions"])
    assert_true(got == [("P1", 0, "warmup_not_strictly_read"), ("P1", 1, "warmup_not_strictly_read")],
                f"only P1, whose build-B warmup did not read, loses its pairs; P2 keeps its own warmup: {got}")
    assert_true(paired["lenient_only_reads"] == [{"build": "a", "project": "P1", "arm": "full-knowledge", "call": "warmup"},
                                                 {"build": "b", "project": "P1", "arm": "full-knowledge", "call": "warmup"}],
                f"lenient-only reads are attributed to their project: {paired['lenient_only_reads']}")
    twin = [call("r1", 1, "main_exp_PA_memory_eval_0", (5, 0, 1), "read"), call("r2", 1, "main_exp_PA_memory_eval_0", (5, 0, 1), "read")]
    assert_true(audit._task_record(fk_task(0, (5, 0, 1)), twin, "memory") is None, "two calls with the same tokens fail closed")
    assert_true(audit.strict_reason("memory", None, None, twin[0]) == "audit_unmatched", "an unmatched task call is excluded as audit_unmatched")
    # An unknown run never borrows a warmup, even one whose run id is also missing.
    orphan = [call(None, 1, "main_exp_PA_memory_warm", (6, 0, 1), "read")]
    assert_true(audit._warmup_record(orphan, None, "memory") is None, "no run -> no warmup")
    assert_true(audit.strict_reason("memory", None, audit.NO_SESSION, audit.NO_SESSION, None, None) == "audit_unmatched",
                "a knowledge-arm pair with no resolvable warmup fails closed")
