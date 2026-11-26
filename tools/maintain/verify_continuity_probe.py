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
        print(json.dumps(worker(sys.argv[2], Path(sys.argv[3]))))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--exoma", required=True, type=Path)
        parser.add_argument("--reuse-ref", default="v1.2.3")
        parser.add_argument("--handoff-ref", default="6bd48a3")
        parser.add_argument("--output", required=True, type=Path)
        args = parser.parse_args()
        with TemporaryDirectory(prefix="exp022-") as temp:
            data = {"platform": platform.system(), "python": platform.python_version(),
                    "harness_sha256": sha(Path(__file__)),
                    "reuse": measure(args.exoma.resolve(), args.reuse_ref, ["normal", "loss"], Path(temp) / "a"),
                    "handoff": measure(args.exoma.resolve(), args.handoff_ref, ["handoff"], Path(temp) / "b")}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
