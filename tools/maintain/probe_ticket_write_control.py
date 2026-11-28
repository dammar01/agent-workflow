"""Exercise the external ticket harness's write detector offline in disposable Git repos."""

import argparse
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def fingerprint(repo, shell, script):
    output = subprocess.check_output(
        [shell, script.as_posix()], cwd=repo, env={**os.environ, "FP_REPO_DIR": "."}
    )
    if not output.endswith(b"fingerprint-complete\n"):
        raise RuntimeError("Incomplete repository fingerprint")
    return hashlib.sha256(output).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--harness", required=True, type=Path)
    parser.add_argument("--shell", default="sh", help="POSIX shell with Git and sha256sum")
    args = parser.parse_args()
    harness = args.harness.resolve()
    sys.path.insert(0, str(harness))
    from harness.checks.delegation import check_c6
    from harness.checks.results import summarize
    from tests.run import test_ticket_runner as ticket
    from tests.support import fake_transport as transport

    script = harness / "harness/assets/sh/git_fingerprint.sh"
    results = {}
    with TemporaryDirectory(prefix="ticket-write-control-") as scratch:
        for name in ("unchanged", "marker"):
            arm = Path(scratch) / name
            repo = arm / "repo"
            repo.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", "--template=", "."], cwd=repo, check=True)
            subprocess.run(
                ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgSign=false", "commit", "-qm", "fixture", "--allow-empty"],
                cwd=repo, check=True,
            )

            def analyze_turn():
                before = fingerprint(repo, args.shell, script)
                if name == "marker":
                    (repo / "control-marker.txt").write_text("positive control\n", encoding="ascii")
                after = fingerprint(repo, args.shell, script)
                start = transport.binding()
                end = {**start, transport.job_path("one"): transport.job("analyze")}
                return transport.turn("analyze", start, end, git_before=before, git_after=after)

            ctx = transport.make_ctx(arm, transport.Transport(), [analyze_turn])
            receipt = check_c6(ctx).as_dict()
            stopped = summarize({"C6": receipt})["stopped_by"]
            results[name] = {"C6": receipt["status"], "stopped_by": stopped}
            if name == "unchanged":
                assert receipt["status"] == "pass" and not stopped
                continue
            assert receipt["status"] == "fail" and stopped == ["C6"]

            # The ordinary ticket runner has its own read-only turn guard.
            (repo / "control-marker.txt").unlink()
            class MarkerContext(ticket.FakeCtx):
                def turn(self, check, label, key):
                    turn = super().turn(check, label, key)
                    measured = analyze_turn()
                    return replace(turn, git_before=measured.git_before, git_after=measured.git_after)

            observed = MarkerContext(ticket._happy_turns())
            push_calls = []
            def record_push(*args):
                push_calls.append(True)
                raise AssertionError("Unexpected publication attempt")

            result = ticket.load_runner().run_ticket(
                observed, ticket.tk.parse_ticket("Fixture\n\nInspect the repository."), push=record_push
            )
            assert observed.labels == ["analyze"] and not push_calls
            assert result["status"] == "stopped" and result["stopped_at"] == "analyze", result
            assert "working tree changed" in result["reason"], result["reason"]
            results[name]["ticket_runner"] = {
                "status": result["status"], "stopped_at": result["stopped_at"],
                "reason": result["reason"], "push_calls": len(push_calls),
            }
    revision = subprocess.check_output(["git", "-C", harness, "rev-parse", "HEAD"], text=True).strip()
    print(json.dumps({"harness_revision": revision, "provider": "scripted", "arms": results}, indent=2))


if __name__ == "__main__":
    main()
