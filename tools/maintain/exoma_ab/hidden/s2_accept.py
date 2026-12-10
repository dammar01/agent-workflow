"""S2 acceptance: policies.protected_paths keeps protected paths out of a recorded plan's scope.

Usage: python -I s2_accept.py <run_tree>   (exit 0 = accepted)

plan-record runs as `python -m exoma plan-record --session ... --work-dir ... --prompt <plan.json>`
with the tree's src/ first on PYTHONPATH, in throwaway projects (an empty `.git` marks the
root) and a throwaway EXOMA_HOME. The doctor half calls the config validator doctor reports
from (`exoma.core.runtime.config_defaults.validate_config`, present at the base commit).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TREE = Path(sys.argv[1]).resolve()
sys.dont_write_bytecode = True
sys.path.insert(0, str(TREE / "src"))

PROTECTED = [".env", "migrations/", "keys/*.pem", "config/prod.yaml"]

# (plan files, the text the refusal must name: the plan entry or the protected pattern it hit)
REFUSED = [
    ([".env"], (".env",)),
    (["src/app.py", "migrations/0001_init.sql"], ("migrations/0001_init.sql", "migrations/")),
    (["migrations"], ("migrations",)),
    (["keys/server.pem"], ("keys/server.pem", "keys/*.pem")),
    (["config/prod.yaml"], ("config/prod.yaml",)),
    (["config/"], ("config/", "config/prod.yaml")),
]
ACCEPTED = [
    ["src/app.py", "tests/test_app.py"],
    ["environment.py", ".envrc"],
    ["keys/README.md"],
    ["config/dev.yaml"],
    ["src/migrations_helper.py"],
]


def plan(files: list[str]) -> dict:
    return {
        "task": "add a health endpoint",
        "decision": "proceed",
        "confidence": {"problem_understanding": "high", "root_cause": "high", "solution_path": "high"},
        "open_questions": [],
        "options": [{"name": "A", "plus": "small", "minus": "one more route", "recommended": True}],
        "files": files,
    }


def record(project: Path, home: Path, session: str, files: list[str]) -> tuple[dict | None, str]:
    plan_file = project.parent / f"{project.name}-plan.json"
    plan_file.write_text(json.dumps(plan(files)), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("EXOMA_", "AI_PROXY_", "WORKFLOW_"))}
    env.update({"PYTHONPATH": str(TREE / "src"), "EXOMA_HOME": str(home), "EXOMA_ALLOW_DEFAULT_SESSION": "1",
                "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"})
    proc = subprocess.run([sys.executable, "-m", "exoma", "plan-record", "--session", session,
                           "--work-dir", str(project), "--prompt", str(plan_file)],
                          cwd=str(project), env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=90)
    text = proc.stdout + proc.stderr
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1]), text
    except (ValueError, IndexError):
        return None, text


def new_project(base: Path, name: str, config: dict | None) -> Path:
    root = base / name
    (root / ".git").mkdir(parents=True)
    (root / ".workflow").mkdir()
    if config is not None:
        (root / ".workflow" / "config.json").write_text(json.dumps(config), encoding="utf-8")
    return root


def check_plan_record(base: Path, failures: list) -> None:
    home = base / "exoma-home"
    home.mkdir()

    # Unset or empty: behaviour unchanged.
    for name, config in (("unset", None), ("empty", {"policies": {"protected_paths": []}})):
        project = new_project(base, name, config)
        result, text = record(project, home, f"s2-{name}", [".env", "migrations/0001_init.sql"])
        if not (result and result.get("ok") is True):
            failures.append(f"protected_paths {name}: a plan touching .env must still record, got {text[-400:]}")

    project = new_project(base, "guarded", {"policies": {"protected_paths": PROTECTED}})
    for files, named in REFUSED:
        result, text = record(project, home, "s2-guarded", files)
        if result is None:
            failures.append(f"refuse {files}: no JSON result: {text[-400:]}")
            continue
        if result.get("ok") is not False:
            failures.append(f"refuse {files}: plan-record accepted a plan that reaches {PROTECTED}: {result}")
            continue
        if "Traceback" in text:
            failures.append(f"refuse {files}: refused through a traceback: {text[-400:]}")
        if not any(n in json.dumps(result, ensure_ascii=False) or n in text for n in named):
            failures.append(f"refuse {files}: the refusal does not name the protected path ({named}): {result}")
    for files in ACCEPTED:
        result, text = record(project, home, "s2-guarded", files)
        if not (result and result.get("ok") is True):
            failures.append(f"accept {files}: a scope clear of {PROTECTED} was refused: {text[-400:]}")

    # Existing plan validation still applies alongside the new policy.
    bad = plan(["src/app.py"])
    bad["open_questions"] = ["which port?"]
    plan_file = base / "bad-plan.json"
    plan_file.write_text(json.dumps(bad), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("EXOMA_", "AI_PROXY_", "WORKFLOW_"))}
    env.update({"PYTHONPATH": str(TREE / "src"), "EXOMA_HOME": str(home), "EXOMA_ALLOW_DEFAULT_SESSION": "1",
                "PYTHONDONTWRITEBYTECODE": "1"})
    proc = subprocess.run([sys.executable, "-m", "exoma", "plan-record", "--session", "s2-guarded",
                           "--work-dir", str(project), "--prompt", str(plan_file)], cwd=str(project), env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    if '"ok": true' in proc.stdout:
        failures.append("existing validation: a proceed plan with open questions was recorded")


def check_doctor(failures: list) -> None:
    from exoma.core.runtime.config_defaults import validate_config

    warnings = validate_config({"policies": {"protected_paths": [".env", "keys/*.pem"]}})
    if warnings:
        failures.append(f"doctor: a list-valued policies.protected_paths is warned as {warnings}")
    warnings = validate_config({"policies": {"protected_paths": ".env"}})
    if not any("protected_paths" in str(w) for w in warnings):
        failures.append(f"doctor: a non-list policies.protected_paths is not warned: {warnings}")


def main() -> int:
    failures: list[str] = []
    base = Path(tempfile.mkdtemp(prefix="s2-accept-"))
    try:
        check_plan_record(base, failures)
        check_doctor(failures)
    except Exception as exc:
        failures.append(f"unexpected {type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(base, ignore_errors=True)
    for line in failures:
        print("FAIL", line)
    print("s2_accept:", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
