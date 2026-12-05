"""Offline checks for Stage 0 knowledge lifecycle & attribution audit (EXP-A4 / EXP-B1)."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from exoma.core.audit import metrics
from exoma.core.evidence import fact_store
from exoma.core.workspace.workspace_paths import workflow_paths
from tests.checks.support import assert_true


def _write_call(
    root: Path,
    session: str,
    prompt_id: str,
    role: str,
    task: str,
    answer: str,
    recorded_at: str,
    served: list[dict],
) -> Path:
    folder = workflow_paths(root, session)["logs_dir"] / prompt_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "prompt.md").write_text(
        f"[WORKFLOW_AGENT]\nrole: {role}\n\n[TASK]\n{task}\n\n[OUTPUT_FORMAT]\nx\n",
        encoding="utf-8",
    )
    raw = folder / "output.raw.md"
    raw.write_text(answer, encoding="utf-8")
    (folder / "call.meta.json").write_text(
        json.dumps({"role": role, "recorded_at": recorded_at, "served_facts": served}),
        encoding="utf-8",
    )
    return raw


def _test_lifecycle_audit() -> None:
    from tools.maintain import audit_knowledge_lifecycle as audit

    root = Path(tempfile.mkdtemp(prefix="aw-lifecycle-"))
    try:
        (root / "store.py").write_text(
            "RETRY_LIMIT = 3\nDECOY_FLAG = 1\nOTHER = 9\n",
            encoding="utf-8",
        )
        fact_store.ingest(root, "durable_facts:\n- [config] `RETRY_LIMIT` retry cap is three [store.py:1]\n", "s0")
        fact_store.ingest(root, "durable_facts:\n- [config] `DECOY_FLAG` retry cap is bogus [store.py:2]\n", "s0")

        facts_path = fact_store._facts_path(root)
        rows = [json.loads(line) for line in facts_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        for row in rows:
            row["captured_at"] = "2026-01-01T00:00:00+00:00"
        facts_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        facts_bytes = facts_path.read_bytes()

        served_both = [
            {"file": "store.py", "line": 1, "claim": "`RETRY_LIMIT` retry cap is three"},
            {"file": "store.py", "line": 2, "claim": "`DECOY_FLAG` retry cap is bogus"},
        ]
        raw_p1 = _write_call(
            root, "s1", "p1", "reasoning",
            "`RETRY_LIMIT` `DECOY_FLAG` retry cap",
            "Retry uses `RETRY_LIMIT` [store.py:1].",
            "2026-01-02T00:00:00+00:00",
            served_both,
        )
        raw_p2 = _write_call(
            root, "s1", "p2", "reasoning",
            "`RETRY_LIMIT` `DECOY_FLAG` retry cap",
            "No citation here.",
            "2026-01-03T00:00:00+00:00",
            served_both,
        )
        _write_call(
            root, "s1", "p3", "reasoning",
            "`RETRY_LIMIT` `DECOY_FLAG` retry cap",
            "Confirmed `RETRY_LIMIT` [store.py:1].",
            "2026-01-25T00:00:00+00:00",
            served_both,
        )
        _write_call(
            root, "s1", "p4", "reasoning",
            "`RETRY_LIMIT` `DECOY_FLAG` retry cap",
            "Confirmed `RETRY_LIMIT` [store.py:1] past 30d.",
            "2026-02-15T00:00:00+00:00",
            served_both,
        )

        data_dir = root / ".workflow" / "data"
        usage_rows = [
            {"session_id": "s1", "prompt_id": "p1", "ok": True, "verdict": "pass"},
            {"session_id": "s1", "prompt_id": "p2", "ok": True, "verdict": "incomplete"},
            {"session_id": "s1", "prompt_id": "p3", "ok": True, "verdict": "pass"},
            {"session_id": "s1", "prompt_id": "p4", "ok": True, "verdict": "pass"},
        ]
        (data_dir / "usage.jsonl").write_text(
            "\n".join(json.dumps(u) for u in usage_rows) + "\n",
            encoding="utf-8",
        )

        ev_rows = [
            {"anchors_complete": True, "artifact_path": str(raw_p1)},
            {"anchors_complete": True, "artifact_path": str(raw_p2)},
            {"anchors_complete": False, "artifact_path": str(raw_p1)},
        ]
        ev_path = data_dir / "evidence.jsonl"
        ev_path.write_text("\n".join(json.dumps(e) for e in ev_rows) + "\n", encoding="utf-8")
        ev_bytes = ev_path.read_bytes()

        report, names = audit.run_audit(projects=[root], stale_days=14, archive_days=30, fail_thresholds=(2,))
        assert_true(report["projects"] == 1, f"one project audited: {report['projects']}")

        attr = report["aggregate"]["exp_a4_attribution"]
        assert_true(
            attr["recorded_served"] == 8 and attr["recorded_cited"] == 3 and attr["recorded_ignored"] == 5,
            f"EXP-A4 recorded attribution mismatch: {attr}",
        )
        assert_true(
            attr["served_on_failed_or_incomplete"] == 2,
            f"EXP-A4 failure co-occurrence mismatch: {attr}",
        )

        cache = report["aggregate"]["exp_a4_evidence_cache"]
        assert_true(
            cache["anchors_complete_true"] == 2 and cache["bad_cache_candidates"] == 1,
            f"EXP-A4 bad-cache detection mismatch: {cache}",
        )

        b1 = report["aggregate"]["exp_b1_curator_replay"]
        assert_true(
            b1["time_decay"]["false_evictions"] >= 1
            and b1["time_decay"]["stale_skipped"] >= 1
            and b1["time_decay"]["archived_skipped"] >= 1
            and b1["time_decay"]["stale_or_archived_skipped"]
            == b1["time_decay"]["stale_skipped"] + b1["time_decay"]["archived_skipped"],
            f"EXP-B1 time_decay must separate stale (14..29d) and archive (>=30d): {b1['time_decay']}",
        )
        assert_true(
            b1["outcome_anchor_k2"]["false_evictions"] == 0
            and b1["outcome_anchor_k2"]["quarantined_skipped"] >= 1
            and b1["outcome_anchor_k2"]["uncited_distractors"] < b1["anchor_only"]["uncited_distractors"],
            f"EXP-B1 outcome_anchor_k2 should quarantine decoy without false eviction: {b1}",
        )
        assert_true(
            "soft_demotion" in b1
            and b1["soft_demotion"]["cited"] >= b1["time_decay"]["cited"]
            and b1["soft_demotion"]["false_evictions"] == 0,
            f"EXP-B1 soft_demotion should preserve cited facts cleanly: {b1.get('soft_demotion')}",
        )

        export_dest = root / "export.json"
        metrics.write_export(report, export_dest, forbidden=names)
        assert_true(export_dest.is_file(), "sanitized export must be written cleanly")
        assert_true(
            facts_path.read_bytes() == facts_bytes and ev_path.read_bytes() == ev_bytes,
            "audit must never mutate facts.jsonl or evidence.jsonl",
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)
