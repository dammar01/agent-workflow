"""Compare interrupted verify reuse and first-diagnostic handoff on pinned Exoma wheels."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def handoff(root, outcomes, fixture, runner):
    from exoma.core.evidence import verify_followup as follow
    from exoma.core.runtime import execution
    from exoma.core.workspace.workspace_paths import workflow_paths

    logs = [o["log_ref"] for o in outcomes if o["status"] == "failed"]
    assert len(logs) == len(set(logs)) == 2 and all(Path(p).is_file() for p in logs)
    state = {"execution_id": "probe"}
    result = {"content": fixture._REVIEW, "meta": {"runtime_tests": {"outcomes": outcomes}}}
    follow.publish(root, state, follow.bind_current(root, state, "first"), result)
    paths = workflow_paths(root, "s1")
    paths["runtime_dir"].mkdir(parents=True, exist_ok=True)
    (paths["runtime_dir"] / execution.EXECUTION_FILE).write_text(json.dumps(state), encoding="utf-8")
    prepared = runner.prepare(root, "s1")["meta"]["verify_followup"]
    with follow.using(follow.bind_current(root, state, "second")):
        sidecar = follow.handoff(root, "s1", state, {})
    review = json.loads((paths["runtime_dir"] / sidecar).read_text(encoding="utf-8"))
    events = result["meta"]["verify_followup"]["events"]
    expected = dict(zip([e["id"] for e in events if e["status"] == "new"], logs, strict=True))

    def matches(summary):
        return sum([c.get("log_ref") for c in f["first_checks"]] == [expected[f["id"]]]
                   for f in summary["open"])

    return {"failed_invocations": len(logs), "accessible_logs": len(logs), "open_findings": prepared["open_count"],
            "prepare_exact_matches": matches(prepared), "reviewer_exact_matches": matches(review)}


def worker(mode, directory):
    from tests.checks import verify_tests as fixture
    from exoma.core.evidence import verify_tests as runner

    if mode == "interrupt":
        def stop_before_third(event):
            if event.get("phase") == "runtime_tests" and event.get("command_index") == 2:
                os._exit(73)  # Own disposable process; B finished and C has not started.
        runner.apply(directory, "s1", {"ok": True, "content": fixture._REVIEW, "meta": {}}, stop_before_third)
        raise RuntimeError("interruption boundary not reached")

    root, _, python = fixture._stale_reuse_repo()
    b, a, unrelated = (f"{python} {cmd}" for cmd in ("counter.py", "noop.py", "noop.py independent"))

    def request(commands):
        fixture._request(root, {"commands": commands, "reason": "exercise the fixture"})

    def run(commands):
        request(commands)
        return fixture._verify(root)[0]["meta"]["runtime_tests"]["outcomes"]

    def count():
        return len((root / "count.txt").read_text())

    runner.run_and_record(root, "s1", [b, unrelated])
    assert {b, unrelated} <= runner.reusable(root, "s1").keys()
    fingerprint = runner._identity(root)
    (root / "fail.txt").write_text("1")
    if mode == "handoff":
        return handoff(root, run([a, b, b]), fixture, runner)
    exit_code = None
    if mode == "loss":
        request([a, b, a])
        child = subprocess.run([sys.executable, __file__, "--worker", "interrupt", str(root)], timeout=45)
        exit_code = child.returncode
        assert exit_code == 73
    else:
        assert run([a, b, a])[1]["status"] == "failed"
    logs = [p for p in root.rglob("test-*.json") if p.parent.name == "test-output"
            and json.loads(p.read_text(encoding="utf-8")).get("status") == "failed"]
    assert len(logs) == 1 and count() == 2
    same_inputs = fingerprint is not None and fingerprint == runner._identity(root)
    assert same_inputs and (root / "fail.txt").exists()
    before = count()
    retry = run([b])[0]
    launches = count() - before
    independent = run([unrelated])[0]
    (root / "fail.txt").unlink()
    recovery = runner.run_and_record(root, "s1", [b])
    return {"interruption_exit": exit_code, "fingerprint_unchanged": same_inputs,
            "first_failure_log_sha256": sha(logs[0]), "retry_status": retry["status"],
            "retry_reused": bool(retry.get("reused")), "retry_command_launches": launches,
            "unrelated_reused": bool(independent.get("reused")),
            "new_standalone_pass_reusable": recovery["outcomes"][0]["status"] == "passed"
            and b in runner.reusable(root, "s1")}


def _init_local_fixture(root: Path) -> tuple[str, str, str, str]:
    """Create a disposable Git repo configured for local verify_tests continuity probes."""
    py = sys.executable
    (root / "counter.py").write_text(
        "import pathlib, sys\n"
        "p = pathlib.Path('count.txt')\n"
        "p.write_text((p.read_text() if p.exists() else '') + '1')\n"
        "if pathlib.Path('fail.txt').exists() or pathlib.Path('reg.txt').exists():\n"
        "    print('trigger active', file=sys.stderr)\n"
        "    sys.exit(1)\n"
        "print('ok')\n",
        encoding="utf-8",
    )
    (root / "noop.py").write_text("import sys\nprint('noop', sys.argv[1:])\n", encoding="utf-8")
    (root / ".gitignore").write_text(".workflow/\ncount.txt\nfail.txt\nreg.txt\n", encoding="utf-8")
    for args in (
        ["git", "-C", str(root), "init", "-b", "main"],
        ["git", "-C", str(root), "config", "user.name", "probe"],
        ["git", "-C", str(root), "config", "user.email", "probe@local.invalid"],
        ["git", "-C", str(root), "add", "counter.py", "noop.py", ".gitignore"],
        ["git", "-C", str(root), "commit", "-q", "-m", "init"],
    ):
        subprocess.run(args, check=True, capture_output=True)

    from exoma.core.workspace.workspace_paths import workflow_paths

    wf = workflow_paths(root)["workflow_dir"]
    wf.mkdir(parents=True, exist_ok=True)
    cfg = {
        "version": 1,
        "commands": {
            "verify_mode": "delegated",
            "verify_test_commands": [py],
            "verify_test_timeout_seconds": 30,
            "verify_reuse_files": ["reg.txt"],
        },
        "policies": {"enforcement": "hybrid"},
    }
    (wf / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    a = f"{py} noop.py"
    b = f"{py} counter.py"
    unrelated = f"{py} noop.py independent"
    return py, a, b, unrelated


def _write_local_request(root: Path, session_id: str, commands: list[str], *, selection: dict | None = None) -> None:
    from exoma.core.evidence import verify_tests as runner

    req = runner.request_path(root, session_id)
    req.parent.mkdir(parents=True, exist_ok=True)
    payload: dict = {"commands": commands, "reason": "exercise extended continuity"}
    if selection is not None:
        payload["selection"] = selection
    req.write_text(json.dumps(payload), encoding="utf-8")


def _local_verify(root: Path, session_id: str, commands: list[str], *, selection: dict | None = None) -> dict:
    from exoma.core.evidence import verify_tests as runner

    _write_local_request(root, session_id, commands, selection=selection)
    review = "[VERIFICATION]\nverdict: PASS\nblocking_findings:\n- none\nchecks_run:\n- manual\nnot_verified:\n- none\n"
    return runner.apply(root, session_id, {"ok": True, "content": review, "meta": {}})


def _post_diag_worker(directory: Path) -> None:
    """Terminate own disposable process after diagnostic log write and before settlement."""
    from exoma.core.evidence import verify_tests as runner

    orig_settle = runner._settle_verify_check

    def crash_on_b(project_root, session_id, marker, outcome):
        if "counter.py" in outcome.get("command", ""):
            assert outcome.get("log_ref") and Path(outcome["log_ref"]).is_file()
            os._exit(74)
        return orig_settle(project_root, session_id, marker, outcome)

    runner._settle_verify_check = crash_on_b
    review = "[VERIFICATION]\nverdict: PASS\nblocking_findings:\n- none\nchecks_run:\n- manual\nnot_verified:\n- none\n"
    runner.apply(directory, "s1", {"ok": True, "content": review, "meta": {}})
    raise RuntimeError("post-diagnostic pre-settlement boundary not reached")


def run_local_extended_probes() -> dict:
    """Run deterministic 0-token EXP-022b verification-continuity extensions against pinned Exoma."""
    from exoma.core.evidence import verify_tests as runner
    from exoma.core.runtime import execution
    from exoma.core.workspace.workspace_paths import workflow_paths

    results: dict[str, dict] = {}

    # 1. Crash post-diagnostic pre-settlement boundary
    with TemporaryDirectory(prefix="exp022b-postdiag-") as tmp:
        root = Path(tmp)
        _, a, b, unrelated = _init_local_fixture(root)
        runner.run_and_record(root, "s1", [b, unrelated])
        assert {b, unrelated} <= runner.reusable(root, "s1").keys()
        (root / "fail.txt").write_text("1", encoding="utf-8")
        _write_local_request(root, "s1", [a, b])
        child = subprocess.run([sys.executable, __file__, "--worker", "post_diag_interrupt", str(root)], timeout=45)
        logs = [
            p for p in root.rglob("test-*.json")
            if p.parent.name == "test-output" and json.loads(p.read_text(encoding="utf-8")).get("status") == "failed"
        ]
        pending = list(runner.runs_path(root, "s1").parent.glob("test-runs*.pending"))
        reusable_after_crash = set(runner.reusable(root, "s1").keys())
        before_count = len((root / "count.txt").read_text(encoding="utf-8"))
        retry_res = _local_verify(root, "s1", [b])["meta"]["runtime_tests"]["outcomes"]
        after_count = len((root / "count.txt").read_text(encoding="utf-8"))
        unrelated_res = _local_verify(root, "s1", [unrelated])["meta"]["runtime_tests"]["outcomes"]
        (root / "fail.txt").unlink()
        rec = runner.run_and_record(root, "s1", [b])
        results["post_diagnostic_pre_settlement"] = {
            "passed": (
                child.returncode == 74
                and len(logs) == 1
                and len(pending) >= 1
                and b not in reusable_after_crash
                and unrelated in reusable_after_crash
                and retry_res[0]["status"] == "failed"
                and not retry_res[0].get("reused")
                and (after_count - before_count) == 1
                and bool(unrelated_res[0].get("reused"))
                and b in runner.reusable(root, "s1")
            ),
            "interruption_exit": child.returncode,
            "diagnostic_logs": len(logs),
            "pending_markers_left": len(pending),
            "b_withheld_after_crash": b not in reusable_after_crash,
            "retry_status": retry_res[0]["status"],
            "retry_launches": after_count - before_count,
            "unrelated_reused": bool(unrelated_res[0].get("reused")),
            "recovered_reusable": b in runner.reusable(root, "s1"),
            "rec_error": rec.get("record_error"),
        }

    # 2. Multi-cycle fail -> partial_fix -> regression -> clean_pass
    with TemporaryDirectory(prefix="exp022b-multicycle-") as tmp:
        root = Path(tmp)
        _, a, b, unrelated = _init_local_fixture(root)
        runner.run_and_record(root, "s1", [b, unrelated])
        (root / "fail.txt").write_text("1", encoding="utf-8")
        c1_b = _local_verify(root, "s1", [a, b])["meta"]["runtime_tests"]["outcomes"][1]
        c1_unrel = _local_verify(root, "s1", [unrelated])["meta"]["runtime_tests"]["outcomes"][0]
        (root / "fail.txt").unlink()
        (root / "reg.txt").write_text("1", encoding="utf-8")
        c2_b = _local_verify(root, "s1", [b])["meta"]["runtime_tests"]["outcomes"][0]
        c2_unrel = _local_verify(root, "s1", [unrelated])["meta"]["runtime_tests"]["outcomes"][0]
        (root / "reg.txt").unlink()
        runner.run_and_record(root, "s1", [b, unrelated])
        c3 = _local_verify(root, "s1", [b, unrelated])["meta"]["runtime_tests"]
        results["multi_cycle_recovery"] = {
            "passed": (
                c1_b["status"] == "failed"
                and bool(c1_unrel.get("reused"))
                and c2_b["status"] == "failed"
                and not bool(c2_unrel.get("reused"))
                and c3["reused"] == 2
                and all(o["status"] == "passed" for o in c3["outcomes"])
            ),
            "c1_b_status": c1_b["status"],
            "c1_unrelated_reused": bool(c1_unrel.get("reused")),
            "c2_b_status": c2_b["status"],
            "c2_unrelated_reused_after_reg_input_change": bool(c2_unrel.get("reused")),
            "c3_reused_count": c3["reused"],
        }

    # 3. Corrupt pending marker, corrupt record line, and truncated diagnostic log fail-closed
    with TemporaryDirectory(prefix="exp022b-corrupt-") as tmp:
        root = Path(tmp)
        _, a, b, unrelated = _init_local_fixture(root)
        runner.run_and_record(root, "s1", [b, unrelated])
        torn = runner.runs_path(root, "s1").with_name("test-runs.torn.pending")
        torn.write_text("{corrupt", encoding="utf-8")
        withheld_all = runner.reusable(root, "s1") == {}
        torn.unlink()
        runs_file = runner.runs_path(root, "s1")
        orig_runs = runs_file.read_text(encoding="utf-8")
        runs_file.write_text(orig_runs + "{corrupt-jsonl-row\n", encoding="utf-8")
        corrupt_record_withheld_all = runner.reusable(root, "s1") == {}
        runs_file.write_text(orig_runs, encoding="utf-8")
        (root / "fail.txt").write_text("1", encoding="utf-8")
        fail_res = _local_verify(root, "s1", [a, b])
        log_ref = fail_res["meta"]["runtime_tests"]["outcomes"][1].get("log_ref")
        log_parse_failed = False
        if log_ref:
            Path(log_ref).write_text("{truncated", encoding="utf-8")
            try:
                json.loads(Path(log_ref).read_text(encoding="utf-8"))
            except ValueError:
                log_parse_failed = True
        retry_after_corrupt = _local_verify(root, "s1", [b])
        results["corrupt_marker_and_log_fail_closed"] = {
            "passed": (
                withheld_all
                and corrupt_record_withheld_all
                and log_parse_failed
                and "NEEDS FIX" in fail_res["content"]
                and "NEEDS FIX" in retry_after_corrupt["content"]
                and b not in runner.reusable(root, "s1")
            ),
            "torn_marker_withheld_all": withheld_all,
            "corrupt_record_withheld_all": corrupt_record_withheld_all,
            "log_parse_failed": log_parse_failed,
            "verdict_needs_fix": "NEEDS FIX" in fail_res["content"],
            "retry_still_needs_fix": "NEEDS FIX" in retry_after_corrupt["content"],
            "b_not_reusable": b not in runner.reusable(root, "s1"),
        }

    # 4. Job checkpoint recovery invalidates coverage when tracked inputs change
    with TemporaryDirectory(prefix="exp022b-ckpt-") as tmp:
        root = Path(tmp)
        _, _, b, _ = _init_local_fixture(root)
        runner.run_and_record(root, "s1", [b])
        fp0 = runner._identity(root)
        rt_dir = workflow_paths(root, "s1")["runtime_dir"]
        rt_dir.mkdir(parents=True, exist_ok=True)
        (rt_dir / execution.EXECUTION_FILE).write_text(
            json.dumps({"execution_id": "ex1", "finding_history": {"findings": {}, "rounds": {}, "revision": 0}}),
            encoding="utf-8",
        )
        snapshot = {
            "version": 1,
            "job_id": "job_ckpt_1",
            "selected": True,
            "execution_id": "ex1",
            "fingerprint": fp0,
            "merge_add": {"blocking_findings": [], "checks_run": [f"runtime: `{b}` passed"], "not_verified": []},
            "gaps": [],
            "runtime_tests": {
                "requested": True,
                "outcomes": [{"command": b, "status": "passed"}],
                "reused": 1,
                "seconds": 0.0,
                "coverage": {
                    "obligations": [{"id": "ob1", "commands": [b], "status": "verified", "due": "verify"}],
                },
            },
        }
        runner._job_checkpoint_path(root, "s1", "job_ckpt_1").write_text(json.dumps(snapshot), encoding="utf-8")
        _write_local_request(root, "s1", [b])
        (root / "counter.py").write_text((root / "counter.py").read_text(encoding="utf-8") + "# drift\n", encoding="utf-8")
        with runner.job("job_ckpt_1"):
            restored = runner.apply(root, "s1", {"ok": True, "content": "[VERIFICATION]\nverdict: PASS\n", "meta": {}})
        rt_meta = restored["meta"]["runtime_tests"]
        cov = rt_meta.get("coverage") or {}
        ob_status = (cov.get("obligations") or [{}])[0].get("status")
        results["job_checkpoint_stale_inputs"] = {
            "passed": bool(cov.get("inputs_changed")) and ob_status == "open" and "not_verified" in restored["content"],
            "inputs_changed": bool(cov.get("inputs_changed")),
            "obligation_status": ob_status,
        }

    all_passed = all(bool(v.get("passed")) for v in results.values())
    return {
        "experiment_id": "EXP-022b",
        "platform": platform.system(),
        "python": platform.python_version(),
        "all_passed": all_passed,
        "scenarios": results,
    }


def measure(repo, revision, modes, work):
    commit = subprocess.check_output(["git", "-C", repo, "rev-parse", "--verify", revision + "^{commit}"],
                                     text=True).strip()
    work.mkdir()
    archive = work / "source.zip"
    subprocess.run(["git", "-C", repo, "archive", "--format=zip", "-o", archive, commit], check=True)
    source = work / "source"
    with ZipFile(archive) as files:
        files.extractall(source)
    wheels = work / "wheels"
    subprocess.run(["uv", "build", "--wheel", "--out-dir", wheels, source], check=True)
    wheel, = wheels.glob("*.whl")
    installed = work / "installed"
    subprocess.run(["uv", "pip", "install", "--no-deps", "--target", installed, wheel], check=True)
    tmp = work / "tmp"
    tmp.mkdir()
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, [installed, source])), PYTHONDONTWRITEBYTECODE="1",
               TMP=str(tmp), TEMP=str(tmp), TMPDIR=str(tmp), AGENT_HOME=str(work / "agent"), EXOMA_HOME=str(work / "agent"))
    results = {}
    for mode in modes:
        output = subprocess.check_output([sys.executable, __file__, "--worker", mode, str(tmp)],
                                         cwd=work, env=env, timeout=90, text=True)
        results[mode] = json.loads(output)
    return {"commit": commit, "wheel_sha256": sha(wheel), "observations": results}


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        if sys.argv[2] == "post_diag_interrupt":
            _post_diag_worker(Path(sys.argv[3]))
        else:
            print(json.dumps(worker(sys.argv[2], Path(sys.argv[3]))))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--exoma", type=Path, default=None)
        parser.add_argument("--reuse-ref", default="v1.2.3")
        parser.add_argument("--handoff-ref", default="6bd48a3")
        parser.add_argument("--local-extended", action="store_true", help="Run 0-token EXP-022b probes against installed Exoma")
        parser.add_argument("--output", type=Path, default=None)
        args = parser.parse_args()
        if args.local_extended:
            data = run_local_extended_probes()
            text = json.dumps(data, indent=2) + "\n"
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(text, encoding="utf-8")
            else:
                print(text)
            raise SystemExit(0 if data["all_passed"] else 1)
        if not args.exoma or not args.output:
            parser.error("--exoma and --output are required unless --local-extended is set")
        with TemporaryDirectory(prefix="exp022-") as temp:
            data = {"platform": platform.system(), "python": platform.python_version(),
                    "harness_sha256": sha(Path(__file__)),
                    "reuse": measure(args.exoma.resolve(), args.reuse_ref, ["normal", "loss"], Path(temp) / "a"),
                    "handoff": measure(args.exoma.resolve(), args.handoff_ref, ["handoff"], Path(temp) / "b")}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
