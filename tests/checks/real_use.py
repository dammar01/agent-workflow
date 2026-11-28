"""The real-use harness: verify tests split into run and reused, older rows kept unknown."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from tests.checks.support import assert_true


def _row(**fields) -> dict:
    return {"command": "verify", **fields}


def _test_real_use_verify_tests() -> None:
    from exoma.core.audit.transcript import project_slug
    from tools.maintain import measure_real_use as real_use

    rows = [
        _row(tests_requested=True, tests_run=4, tests_reused=1, tests_failed=1, tests_seconds=12.5),
        _row(tests_requested=True, tests_run=2, tests_reused=2, tests_failed=0, tests_seconds=0.0),
        _row(tests_requested=True, tests_run=3, tests_reused=0, tests_failed=0, tests_seconds=7.5),
        _row(tests_requested=True, tests_run=0, tests_reused=0, tests_failed=0, tests_seconds=0.0),
        # Before the field existed, and a row that recorded null for it.
        _row(tests_requested=True, tests_run=5, tests_failed=2, tests_seconds=30.0),
        _row(tests_requested=True, tests_run=1, tests_reused=None, tests_failed=0),
        # Recorded nothing at all; then pairs that cannot be read.
        _row(),
        _row(tests_requested=False, tests_run=1, tests_reused=2),
        _row(tests_requested="yes", tests_run=True, tests_reused=0, tests_seconds=-1),
        # Not /.verify: its test values must not count. A browser review is recorded as
        # `verify` with e2e_stage `run`, its draft as `verify-browser` with `draft`.
        {"command": "verify", "e2e_stage": "run", "tests_requested": True, "tests_run": 9,
         "tests_reused": 9, "tests_failed": 9, "tests_seconds": 99},
        {"command": "verify-browser", "e2e_stage": "draft", "tests_run": 9, "tests_reused": 9, "tests_seconds": 99},
        {"command": "explore", "tests_run": 9, "tests_reused": 0},
    ]
    report = real_use.verify_tests(rows)
    split = report["run_vs_reused"]
    assert_true(report["rows"] == 9, f"only /.verify rows are read, not a browser review: {report['rows']}")
    assert_true(
        split["rows_known"] == 4 and split["rows_unknown"] == 5
        and split["executed"] == 6 and split["reused"] == 3 and split["reused_share"] == 0.333,
        f"run = tests_run - tests_reused per valid row; older, null and invalid rows stay out: {split}",
    )
    assert_true(
        report["commands_run"] == {"total": 16, "rows_known": 7, "rows_unknown": 2},
        f"tests_run sums the rows that recorded it, a bool is not a count: {report['commands_run']}",
    )
    assert_true(
        report["commands_failed"] == {"total": 3, "rows_known": 6, "rows_unknown": 3}
        and report["seconds"] == {"total": 50.0, "rows_known": 5, "rows_unknown": 4},
        f"failures and seconds keep their own coverage; a negative time is unknown: {report}",
    )
    assert_true(
        report["requested"] == {"yes": 6, "no": 1, "unknown": 2},
        f"a request flag is yes, no or unknown, not a count: {report['requested']}",
    )

    legacy = real_use.verify_tests([_row(tests_requested=True, tests_run=5, tests_seconds=0.0), _row()])
    assert_true(
        legacy["run_vs_reused"] == {"rows_known": 0, "rows_unknown": 2, "executed": None,
                                    "reused": None, "reused_share": None},
        f"rows without tests_reused give no split, not zero reuse, even at 0 s: {legacy['run_vs_reused']}",
    )
    zero = real_use.verify_tests([_row(tests_run=0, tests_reused=0)])["run_vs_reused"]
    assert_true(
        zero["executed"] == 0 and zero["reused"] == 0 and zero["reused_share"] is None,
        f"a recorded zero is a known zero: {zero}",
    )
    empty = real_use.verify_tests([])
    assert_true(
        empty["commands_run"]["total"] is None and empty["run_vs_reused"]["executed"] is None,
        f"no verify rows gives null totals: {empty}",
    )

    # Through main: only rows bound to a transcript of the requested version count, and the
    # block reaches both stdout and the export.
    root = Path(tempfile.mkdtemp(prefix="aw-real-use-"))
    try:
        projects, transcripts = root / "projects", root / "transcripts"
        project = projects / "shop"
        (project / ".workflow" / "data").mkdir(parents=True)
        tdir = transcripts / project_slug(os.path.abspath(project))
        tdir.mkdir(parents=True)
        bound, other = "main_shop_1", "main_shop_2"
        (tdir / "t.jsonl").write_text(
            json.dumps({"type": "system", "content": f"Workflow Main Agent — v9.9.9 MAIN_SESSION_ID={bound}"},
                       ensure_ascii=False) + "\n"
            + json.dumps({"type": "user", "timestamp": "2026-11-01T10:00:00Z",
                          "message": {"role": "user", "content": "check it"}}) + "\n",
            encoding="utf-8",
        )
        (project / ".workflow" / "data" / "usage.jsonl").write_text(
            json.dumps(_row(session_id=bound, ok=True, tests_requested=True, tests_run=3, tests_reused=1)) + "\n"
            + json.dumps(_row(session_id=other, ok=True, tests_requested=True, tests_run=8, tests_reused=8)) + "\n",
            encoding="utf-8",
        )
        export = root / "real-use.json"
        argv, out = sys.argv, io.StringIO()
        sys.argv = ["measure_real_use.py", "--projects-root", str(projects), "--transcripts", str(transcripts),
                    "--version", "9.9.9", "--export", str(export)]
        try:
            with contextlib.redirect_stdout(out):
                code = real_use.main()
        finally:
            sys.argv = argv
        printed = json.loads(out.getvalue())["delegated_runtime"]["verify_tests"]
        exported = json.loads(export.read_text(encoding="utf-8"))["delegated_runtime"]["verify_tests"]
        assert_true(code == 0, f"main succeeds on one bound session: {code}")
        assert_true(
            printed["rows"] == 1 and printed["run_vs_reused"]["executed"] == 2
            and printed["run_vs_reused"]["reused"] == 1,
            f"an unbound session's row does not count: {printed}",
        )
        assert_true(exported == printed, "the export carries the same block the report prints")
    finally:
        shutil.rmtree(root, ignore_errors=True)
    _test_task_outcomes_size_weighting()
    _test_task_outcomes_turns_wait()


def _edit_pair(tool_id: str, file_path: str, new_lines: list[str], timestamp: str) -> list[str]:
    return [
        json.dumps({
            "type": "assistant",
            "timestamp": timestamp,
            "message": {
                "role": "assistant",
                "id": f"msg_{tool_id}",
                "content": [{"type": "tool_use", "id": tool_id, "name": "Write", "input": {"file_path": file_path}}],
                "usage": {"input_tokens": 100, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 20},
            },
        }),
        json.dumps({
            "type": "user",
            "timestamp": timestamp,
            "toolUseResult": {"type": "create", "filePath": file_path, "content": "\n".join(new_lines) + "\n"},
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_id, "is_error": False}]},
        }),
    ]


def _test_task_outcomes_size_weighting() -> None:
    import subprocess
    from exoma.core.audit.transcript import project_slug
    from tools.maintain import measure_task_outcomes as outcomes

    root = Path(tempfile.mkdtemp(prefix="aw-outcomes-weight-"))
    try:
        projects, transcripts = root / "projects", root / "transcripts"
        project = projects / "alpha"
        (project / ".workflow" / "data").mkdir(parents=True)
        subprocess.run(["git", "init", "-b", "main", "-q", str(project)], check=True)
        subprocess.run(["git", "-C", str(project), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(project), "config", "user.name", "Tester"], check=True)
        (project / "base.py").write_text("base_line = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(project), "add", "base.py"], check=True)
        subprocess.run(["git", "-C", str(project), "commit", "-m", "init", "--date=2026-11-01T00:00:00Z", "-q"], check=True)

        # Landed medium feature (6 files? no: 2 files, 160 substantive lines -> M tier)
        big_lines = [f"feature_var_{i} = {i}" for i in range(160)]
        (project / "feat.py").write_text("\n".join(big_lines) + "\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(project), "add", "feat.py"], check=True)
        subprocess.run(
            ["git", "-C", str(project), "commit", "-m", "feat", "--date=2026-11-02T02:00:00Z", "-q"],
            check=True,
            env={**os.environ, "GIT_COMMITTER_DATE": "2026-11-02T02:00:00Z"},
        )

        tdir = transcripts / project_slug(os.path.abspath(project))
        tdir.mkdir(parents=True)
        # Task 1 (M tier, solved_clean): 160 lines in feat.py + .workflow edit (must be excluded)
        t1_records = [
            json.dumps({"type": "system", "content": "Workflow Main Agent — v1.2.3 MAIN_SESSION_ID=main_a_1"}, ensure_ascii=False),
            json.dumps({"type": "user", "timestamp": "2026-11-02T01:00:00Z", "message": {"role": "user", "content": "build feat"}}),
            *_edit_pair("t1_feat", str(project / "feat.py"), big_lines, "2026-11-02T01:05:00Z"),
            *_edit_pair("t1_wf", str(project / ".workflow" / "state.json"), ['{"ignored_workflow_edit": true}'], "2026-11-02T01:06:00Z"),
        ]
        (tdir / "s1.jsonl").write_text("\n".join(t1_records) + "\n", encoding="utf-8")

        # Task 2 (S tier, not_in_main): 10 unlanded lines in helper.py
        small_lines = [f"unlanded_line_{i} = {i}" for i in range(10)]
        t2_records = [
            json.dumps({"type": "system", "content": "Workflow Main Agent — v1.2.3 MAIN_SESSION_ID=main_a_2"}, ensure_ascii=False),
            json.dumps({"type": "user", "timestamp": "2026-11-02T03:00:00Z", "message": {"role": "user", "content": "small tweak"}}),
            *_edit_pair("t2_small", str(project / "helper.py"), small_lines, "2026-11-02T03:05:00Z"),
        ]
        (tdir / "s2.jsonl").write_text("\n".join(t2_records) + "\n", encoding="utf-8")

        labels = root / "labels.json"
        labels.write_text(json.dumps({"s1.jsonl": "feature", "s2.jsonl": "bug"}), encoding="utf-8")
        export = root / "outcomes.json"
        argv, out = sys.argv, io.StringIO()
        sys.argv = [
            "measure_task_outcomes.py", "--projects-root", str(projects),
            "--transcripts", str(transcripts), "--labels", str(labels),
            "--version", "1.2.3", "--export", str(export),
        ]
        try:
            with contextlib.redirect_stdout(out):
                code = outcomes.main()
        finally:
            sys.argv = argv
        assert_true(code == 0, f"measure_task_outcomes succeeds and passes export allowlist: {code}")
        printed = json.loads(out.getvalue())
        exported = json.loads(export.read_text(encoding="utf-8"))
        all_block = printed["all"]
        assert_true(all_block["tasks"] == 2 and all_block["solved"] == 1 and all_block["solved_rate"] == 0.5,
                    f"unweighted solved rate is 0.5: {all_block}")
        assert_true(all_block["code_change_totals"] == {"files": 2, "added": 170, "removed": 0, "changed": 170, "substantive": 171},
                    f".workflow edit excluded from diff totals and sums 170 changed / 171 substantive: {all_block['code_change_totals']}")
        assert_true(all_block["weighted_solved_rate"]["by_added_lines"] == round(160 / 170, 3),
                    f"size-weighted solved rate reflects 160/170 lines: {all_block['weighted_solved_rate']}")
        assert_true(printed["by_tier"]["M"]["tasks"] == 1 and printed["by_tier"]["M"]["solved"] == 1
                    and printed["by_tier"]["S"]["tasks"] == 1 and printed["by_tier"]["S"]["solved"] == 0
                    and printed["by_tier"]["L"]["tasks"] == 0,
                    f"S/M/L tiers classify tasks cleanly: {printed['by_tier']}")
        assert_true(exported["by_tier"] == printed["by_tier"]
                    and exported["all"]["weighted_solved_rate"] == all_block["weighted_solved_rate"],
                    "export preserves weighted_solved_rate and by_tier")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _test_task_outcomes_turns_wait() -> None:
    import subprocess
    from exoma.core.audit.transcript import project_slug
    from tools.maintain import measure_task_outcomes as outcomes

    root = Path(tempfile.mkdtemp(prefix="aw-outcomes-turns-"))
    try:
        projects, transcripts = root / "projects", root / "transcripts"
        project = projects / "beta"
        (project / ".workflow" / "data").mkdir(parents=True)
        subprocess.run(["git", "init", "-b", "main", "-q", str(project)], check=True)
        subprocess.run(["git", "-C", str(project), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(project), "config", "user.name", "Tester"], check=True)
        (project / "app.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(project), "add", "app.py"], check=True)
        subprocess.run(["git", "-C", str(project), "commit", "-m", "init", "-q"], check=True)

        tdir = transcripts / project_slug(os.path.abspath(project))
        tdir.mkdir(parents=True)
        records = [
            json.dumps({"type": "system", "content": "Workflow Main Agent — v1.2.3 MAIN_SESSION_ID=main_b_1"}, ensure_ascii=False),
            # Turn 1: prompt 00:00 -> streamed msg_1 at 00:10 & 00:20 -> sidechain (ignored) -> msg_1 counts once, active=20s
            json.dumps({"type": "user", "timestamp": "2026-11-02T00:00:00Z", "message": {"role": "user", "content": "step 1"}}),
            json.dumps({"type": "assistant", "timestamp": "2026-11-02T00:00:10Z", "message": {"role": "assistant", "id": "msg_stream_1", "content": [{"type": "thinking", "thinking": "t"}]}}),
            json.dumps({"type": "assistant", "timestamp": "2026-11-02T00:00:20Z", "message": {"role": "assistant", "id": "msg_stream_1", "content": [{"type": "text", "text": "done 1"}]}}),
            json.dumps({"type": "assistant", "isSidechain": True, "timestamp": "2026-11-02T00:05:00Z", "message": {"role": "assistant", "id": "msg_sidechain", "content": [{"type": "text", "text": "side"}]}}),
            # Turn 2: prompt 01:00 -> asst 01:01 (60s) -> tool_result 01:21 (1200s > 900s cutoff) -> final asst 01:21:30 (30s) => active=90s, raw=1290s, long_pause_turns=1
            json.dumps({"type": "user", "timestamp": "2026-11-02T01:00:00Z", "message": {"role": "user", "content": "step 2"}}),
            *_edit_pair("t_turn2", str(project / "app.py"), ["x = 2"], "2026-11-02T01:01:00Z"),
            json.dumps({"type": "user", "timestamp": "2026-11-02T01:21:00Z", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "none", "is_error": False}]}}),
            json.dumps({"type": "assistant", "timestamp": "2026-11-02T01:21:30Z", "message": {"role": "assistant", "id": "msg_2_final", "content": [{"type": "text", "text": "done 2"}]}}),
            # Turn 3: unanswered trailing prompt -> counted in human_turns_total (3), excluded from measured_turns (2)
            json.dumps({"type": "user", "timestamp": "2026-11-02T02:00:00Z", "message": {"role": "user", "content": "trailing prompt"}}),
        ]
        (tdir / "turns.jsonl").write_text("\n".join(records) + "\n", encoding="utf-8")
        labels = root / "labels.json"
        labels.write_text(json.dumps({"turns.jsonl": "feature"}), encoding="utf-8")
        export = root / "outcomes_turns.json"
        argv, out = sys.argv, io.StringIO()
        sys.argv = [
            "measure_task_outcomes.py", "--projects-root", str(projects),
            "--transcripts", str(transcripts), "--labels", str(labels),
            "--version", "1.2.3", "--export", str(export),
        ]
        try:
            with contextlib.redirect_stdout(out):
                code = outcomes.main()
        finally:
            sys.argv = argv
        assert_true(code == 0, f"turn/wait export run succeeds: {code}")
        all_block = json.loads(out.getvalue())["all"]
        exported = json.loads(export.read_text(encoding="utf-8"))["all"]
        assert_true(all_block["human_turns_total"] == 3 and all_block["measured_turns_total"] == 2,
                    f"counts 3 human turns and 2 complete timed turns: {all_block}")
        assert_true(all_block["assistant_messages_total"] == 3,
                    f"deduplicates streamed msg_id and ignores sidechain: {all_block['assistant_messages_total']}")
        assert_true(all_block["long_pause_turns"] == 1
                    and all_block["wait_per_turn_active_sec"]["mean"] == 55.0
                    and all_block["wait_per_turn_raw_sec"]["mean"] == 655.0,
                    f"active excludes >15m gap while raw keeps it: {all_block}")
        assert_true(exported["wait_per_turn_active_sec"] == all_block["wait_per_turn_active_sec"]
                    and exported["human_turns_total"] == 3,
                    "export preserves turn and wait_per_turn metrics")
    finally:
        shutil.rmtree(root, ignore_errors=True)
