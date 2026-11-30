"""Offline checks for the 3-arm knowledge experiment harness (EXP-023)."""

import json
import re
import subprocess
import tempfile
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
