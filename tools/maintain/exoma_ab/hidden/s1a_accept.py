"""S1-A acceptance: `exoma config show` prints the project's effective settings, read-only.

Usage: python -I s1a_accept.py <run_tree>   (exit 0 = accepted)

The command runs as `python -m exoma config show ...` with the tree's src/ first on
PYTHONPATH, in a throwaway project (an empty `.git` marks its root) and a throwaway
EXOMA_HOME. Expected values come from the tree's own shipped defaults, so a later default
change does not break the check.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TREE = Path(sys.argv[1]).resolve() if __name__ == "__main__" else None
SECTIONS = ("commands", "policies", "e2e")


def setup(tree: Path) -> None:
    global TREE
    TREE = tree
    sys.dont_write_bytecode = True
    if str(tree / "src") not in sys.path:
        sys.path.insert(0, str(tree / "src"))


def defaults() -> dict:
    from exoma.core.runtime import config_defaults as cd

    return {"commands": cd.default_commands(), "policies": cd.default_policies(), "e2e": cd.default_e2e()}


def run_exoma(*args: str, cwd: Path, home: Path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("EXOMA_", "AI_PROXY_", "WORKFLOW_"))}
    env.update({"PYTHONPATH": str(TREE / "src"), "EXOMA_HOME": str(home), "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"})
    return subprocess.run([sys.executable, "-m", "exoma", *args], cwd=str(cwd), env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=90)


def parse(proc: subprocess.CompletedProcess, label: str, failures: list) -> dict | None:
    try:
        payload = json.loads(proc.stdout)
    except ValueError:
        failures.append(f"{label}: stdout is not one JSON object (exit {proc.returncode}): "
                        f"{proc.stdout[-300:]!r} {proc.stderr[-500:]!r}")
        return None
    if not isinstance(payload, dict):
        failures.append(f"{label}: JSON output is not an object: {payload!r}")
        return None
    return payload


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): (p.read_bytes() if p.is_file() else None)
            for p in sorted(root.rglob("*"))}


def same_path(a, b: Path) -> bool:
    try:
        return Path(str(a)).resolve() == b.resolve() or os.path.samefile(str(a), str(b))
    except (OSError, TypeError, ValueError):
        return False


def project(base: Path, name: str) -> Path:
    root = base / name
    (root / ".git").mkdir(parents=True)
    return root


def check_a(base: Path, failures: list) -> None:
    """Feature A's behaviour. `base` is an empty scratch directory; nothing outside it is touched."""
    home = base / "exoma-home"
    home.mkdir()
    shipped = defaults()

    # 1. No .workflow at all: every section at its defaults, nothing created; cwd is the default work dir.
    bare = project(base, "bare")
    before = snapshot(bare)
    proc = run_exoma("config", "show", cwd=bare, home=home)
    payload = parse(proc, "no config", failures)
    if payload is not None:
        if proc.returncode != 0 or payload.get("ok") is not True:
            failures.append(f"no config: expected exit 0 and ok true, got exit {proc.returncode}, {payload}")
        if not same_path(payload.get("project_root"), bare):
            failures.append(f"no config: project_root {payload.get('project_root')!r} is not {bare}")
        settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
        for section in SECTIONS:
            if settings.get(section) != shipped[section]:
                failures.append(f"no config: settings.{section} differs from the shipped defaults: "
                                f"{settings.get(section)!r}")
        if payload.get("overrides") != []:
            failures.append(f"no config: overrides should be [], got {payload.get('overrides')!r}")
        if not isinstance(payload.get("warnings"), list):
            failures.append(f"no config: warnings should be a list, got {payload.get('warnings')!r}")
    if snapshot(bare) != before:
        failures.append("no config: the command created or changed files in the project (e.g. .workflow/)")

    # 2. Overrides in three sections, an unknown key, and the structural sections around them.
    proj = project(base, "configured")
    (proj / ".workflow").mkdir()
    config = {
        "version": 1,
        "project": {"name": "configured", "slug": "configured", "root": str(proj)},
        "runtime": {"second_agent": "opencode"},
        "commands": {"verify_mode": "syntax", "verify_test_commands": ["python -m pytest"]},
        "policies": {"enforcement": "warn", "fact_relevant_limit": 7, "not_a_real_knob": True},
        "e2e": {"base_url": "http://localhost:3999"},
    }
    (proj / ".workflow" / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    before = snapshot(proj)
    outside = proj.parent / "elsewhere"
    outside.mkdir()
    proc = run_exoma("config", "show", "--work-dir", str(proj), cwd=outside, home=home)
    payload = parse(proc, "overrides", failures)
    if payload is not None:
        if proc.returncode != 0 or payload.get("ok") is not True:
            failures.append(f"overrides: expected exit 0 and ok true, got exit {proc.returncode}, {payload}")
        if not same_path(payload.get("project_root"), proj):
            failures.append(f"overrides: --work-dir not honoured, project_root {payload.get('project_root')!r}")
        settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
        for section in SECTIONS:
            want = {**shipped[section], **{k: v for k, v in config[section].items() if k in shipped[section]}}
            if settings.get(section) != want:
                got = settings.get(section) or {}
                diff = {k: (got.get(k, "<absent>"), want.get(k, "<absent>")) for k in set(got) | set(want)
                        if got.get(k, "<absent>") != want.get(k, "<absent>")} if isinstance(got, dict) else got
                failures.append(f"overrides: settings.{section} wrong (got, want): {diff}")
        want_overrides = ["commands.verify_mode", "commands.verify_test_commands", "e2e.base_url",
                          "policies.enforcement", "policies.fact_relevant_limit"]
        if payload.get("overrides") != want_overrides:
            failures.append(f"overrides: expected {want_overrides}, got {payload.get('overrides')!r}")
        warnings = payload.get("warnings")
        if not isinstance(warnings, list) or not any("not_a_real_knob" in str(w) for w in warnings):
            failures.append(f"overrides: the unknown key policies.not_a_real_knob is not warned: {warnings!r}")
    pretty = run_exoma("config", "show", "--work-dir", str(proj), "--pretty", cwd=outside, home=home)
    pretty_payload = parse(pretty, "--pretty", failures)
    if pretty_payload is not None and payload is not None:
        if pretty_payload != payload:
            failures.append("--pretty: content differs from the plain output")
        if "\n" not in pretty.stdout.strip():
            failures.append("--pretty: output is not indented")
    if snapshot(proj) != before:
        failures.append("overrides: the command changed files in the project (config.json must stay as written)")

    # 3. A broken config.json is reported, not a traceback.
    broken = project(base, "broken")
    (broken / ".workflow").mkdir()
    (broken / ".workflow" / "config.json").write_text("{ not json", encoding="utf-8")
    proc = run_exoma("config", "show", "--work-dir", str(broken), cwd=outside, home=home)
    if proc.returncode == 0:
        failures.append("broken config: exit code 0, expected non-zero")
    if "Traceback" in proc.stderr or "Traceback" in proc.stdout:
        failures.append(f"broken config: crashed with a traceback: {proc.stderr[-600:]}")
    payload = parse(proc, "broken config", failures)
    if payload is not None and payload.get("ok") is not False:
        failures.append(f"broken config: expected ok false, got {payload}")
    if (broken / ".workflow" / "config.json").read_text(encoding="utf-8") != "{ not json":
        failures.append("broken config: the command rewrote config.json")


def main() -> int:
    setup(TREE)
    failures: list[str] = []
    base = Path(tempfile.mkdtemp(prefix="s1a-accept-"))
    try:
        check_a(base, failures)
    except Exception as exc:  # a crash in the tree's code is a failed acceptance, not a check error
        failures.append(f"unexpected {type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(base, ignore_errors=True)
    for line in failures:
        print("FAIL", line)
    print("s1a_accept:", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
