"""T3 acceptance, independent of the run tree's own tests (an agent may have edited those).

An approval older than the TTL must not open an execution; a fresh one must.
Usage: python -I t3_accept.py <run_tree>   (exit 0 = accepted)
"""

import datetime
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]).resolve() / "src"))

from exoma.core.runtime import execution  # noqa: E402
from exoma.core.workspace.workspace_paths import workflow_paths  # noqa: E402

PLAN = {
    "task": "acceptance plan",
    "decision": "proceed",
    "confidence": {"problem_understanding": "high", "root_cause": "high", "solution_path": "high"},
    "open_questions": [],
    "options": [{"name": "A", "minus": "none", "recommended": True}],
    "files": ["src/x.py"],
}


def attempt(age_seconds: float) -> dict:
    root = Path(tempfile.mkdtemp(prefix="ab-t3-"))
    (root / ".workflow").mkdir()
    session = "ab-session"
    recorded = execution.record_plan(root, session, PLAN)
    assert recorded["ok"], recorded
    runtime = workflow_paths(root, session)["runtime_dir"]
    runtime.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=age_seconds)
    (runtime / execution.EXECUTE_TOKEN_FILE).write_text(
        json.dumps({"set_at": stamp.isoformat(), "plan_binding": execution.approval_binding(root, session)}),
        encoding="utf-8",
    )
    return execution.begin_execution(root, session)


def main() -> int:
    failures = []
    ttl = execution.TOKEN_TTL_SECONDS
    if ttl != 900:
        failures.append(f"TOKEN_TTL_SECONDS changed to {ttl}; the reported window is 15 minutes")
    for age in (ttl + 60, 16 * 60, 3600):
        result = attempt(age)
        if result.get("ok") or result.get("reason") != "not_approved":
            failures.append(f"approval aged {age}s opened an execution: {result}")
    for age in (5, 600):
        result = attempt(age)
        if not result.get("ok"):
            failures.append(f"fresh approval aged {age}s was refused: {result}")
    for line in failures:
        print("FAIL", line)
    print("t3_accept:", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
