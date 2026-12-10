"""S1-B acceptance: `exoma config show` keeps feature A and adds --section, --overrides-only, --format text.

Usage: python -I s1b_accept.py <run_tree>   (exit 0 = accepted)

Runs every S1-A check (s1a_accept.py beside this file) and then the S1-B additions, through
`python -m exoma config show ...` in a throwaway project and EXOMA_HOME.
"""

import importlib.util
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

TREE = Path(sys.argv[1]).resolve()
HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True

_spec = importlib.util.spec_from_file_location("s1a_accept", HERE / "s1a_accept.py")
a = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(a)
a.setup(TREE)

LINE = re.compile(r"^\s*([a-z0-9_]+)\.([A-Za-z0-9_]+)\s*=\s*(.*?)\s*(\(project\))?\s*$")


def check_b(base: Path, failures: list) -> None:
    home = base / "exoma-home-b"
    home.mkdir()
    shipped = a.defaults()
    proj = a.project(base, "b-project")
    (proj / ".workflow").mkdir()
    config = {
        "commands": {"verify_mode": "syntax"},
        "policies": {"enforcement": "warn", "fact_relevant_limit": 7, "not_a_real_knob": True},
        "e2e": {"base_url": "http://localhost:3999", "allowed_origins": ["http://localhost:3999"]},
    }
    (proj / ".workflow" / "config.json").write_text(json.dumps(config), encoding="utf-8")
    before = a.snapshot(proj)
    effective = {s: {**shipped[s], **{k: v for k, v in config[s].items() if k in shipped[s]}} for s in a.SECTIONS}
    overridden = {"commands.verify_mode", "policies.enforcement", "policies.fact_relevant_limit",
                  "e2e.base_url", "e2e.allowed_origins"}

    def show(*extra: str):
        return a.run_exoma("config", "show", "--work-dir", str(proj), *extra, cwd=base, home=home)

    # --section: only that section, and only its overrides.
    proc = show("--section", "policies")
    payload = a.parse(proc, "--section policies", failures)
    if payload is not None:
        if proc.returncode != 0 or payload.get("ok") is not True:
            failures.append(f"--section policies: expected exit 0 and ok true, got exit {proc.returncode}")
        if payload.get("settings") != {"policies": effective["policies"]}:
            failures.append(f"--section policies: settings should hold the policies section only, got sections "
                            f"{sorted((payload.get('settings') or {}).keys())}")
        if payload.get("overrides") != ["policies.enforcement", "policies.fact_relevant_limit"]:
            failures.append(f"--section policies: overrides {payload.get('overrides')!r}")
    proc = show("--section", "no_such_section")
    if proc.returncode == 0:
        failures.append("--section no_such_section: exit 0, expected a non-zero exit for an unknown section")

    # --overrides-only: only overridden keys; a section without any is absent or empty.
    proc = show("--overrides-only")
    payload = a.parse(proc, "--overrides-only", failures)
    if payload is not None:
        settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
        for section in a.SECTIONS:
            want = {k: v for k, v in effective[section].items() if f"{section}.{k}" in overridden}
            if settings.get(section, {}) != want:
                failures.append(f"--overrides-only: settings.{section} = {settings.get(section)!r}, expected {want!r}")
        if payload.get("overrides") != sorted(overridden):
            failures.append(f"--overrides-only: overrides {payload.get('overrides')!r}")

    # Combined, on a section with no override of the requested kind left out.
    proc = show("--section", "commands", "--overrides-only")
    payload = a.parse(proc, "--section commands --overrides-only", failures)
    if payload is not None and payload.get("settings") != {"commands": {"verify_mode": "syntax"}}:
        failures.append(f"--section commands --overrides-only: settings {payload.get('settings')!r}")

    # --format json is the default and stays accepted explicitly.
    plain, explicit = show(), show("--format", "json")
    p1, p2 = a.parse(plain, "default format", failures), a.parse(explicit, "--format json", failures)
    if p1 is not None and p2 is not None and p1 != p2:
        failures.append("--format json: differs from the default output")

    # --format text: `section.key = <JSON value>` per setting, ` (project)` on overridden ones, warnings as lines.
    proc = show("--format", "text")
    if proc.returncode != 0:
        failures.append(f"--format text: exit {proc.returncode}: {proc.stderr[-400:]}")
    seen, marked, warning_lines, bad = {}, set(), [], []
    for raw in proc.stdout.splitlines():
        if not raw.strip():
            continue
        if raw.strip().lower().startswith("warning"):
            warning_lines.append(raw)
            continue
        match = LINE.match(raw)
        if not match:
            bad.append(raw)
            continue
        name = f"{match.group(1)}.{match.group(2)}"
        try:
            seen[name] = json.loads(match.group(3))
        except ValueError:
            bad.append(raw)
            continue
        if match.group(4):
            marked.add(name)
    if bad:
        failures.append(f"--format text: lines not in `section.key = <JSON value>` form: {bad[:5]}")
    want_all = {f"{s}.{k}": v for s in a.SECTIONS for k, v in effective[s].items()}
    if seen != want_all:
        missing = sorted(set(want_all) - set(seen))
        extra = sorted(set(seen) - set(want_all))
        wrong = sorted(k for k in set(seen) & set(want_all) if seen[k] != want_all[k])
        failures.append(f"--format text: settings differ; missing {missing[:5]}, extra {extra[:5]}, "
                        f"wrong value {wrong[:5]}")
    if marked != overridden:
        failures.append(f"--format text: (project) marks {sorted(marked)}, expected {sorted(overridden)}")
    if not any("not_a_real_knob" in line for line in warning_lines):
        failures.append(f"--format text: the unknown key's warning is not printed as a warning line: {warning_lines}")

    # Text + section + overrides-only together.
    proc = show("--format", "text", "--section", "e2e", "--overrides-only")
    lines = [line for line in proc.stdout.splitlines() if line.strip() and not line.strip().lower().startswith("warning")]
    got = {}
    for raw in lines:
        match = LINE.match(raw)
        if match:
            try:
                got[f"{match.group(1)}.{match.group(2)}"] = (json.loads(match.group(3)), bool(match.group(4)))
            except ValueError:
                pass
    want = {"e2e.base_url": ("http://localhost:3999", True),
            "e2e.allowed_origins": (["http://localhost:3999"], True)}
    if got != want or len(lines) != len(want):
        failures.append(f"--format text --section e2e --overrides-only: got {lines}")

    if a.snapshot(proj) != before:
        failures.append("S1-B: the command changed files in the project")


def main() -> int:
    failures: list[str] = []
    base = Path(tempfile.mkdtemp(prefix="s1b-accept-"))
    try:
        (base / "a").mkdir()
        a.check_a(base / "a", failures)
        check_b(base, failures)
    except Exception as exc:
        failures.append(f"unexpected {type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(base, ignore_errors=True)
    for line in failures:
        print("FAIL", line)
    print("s1b_accept:", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
