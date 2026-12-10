"""EXP-035 (native Claude Code vs Exoma): schedule and one isolated tree per run.

    python tools/maintain/exoma_ab/prepare.py schedule [--include-optional] [--seed N]
    python tools/maintain/exoma_ab/prepare.py prepare <run_id> [--exoma PATH] [--no-graph]
    python tools/maintain/exoma_ab/prepare.py note <run_id> "<deviation>"
    python tools/maintain/exoma_ab/prepare.py status

The run trees are exported from a local Exoma clone (--exoma or EXOMA_REPO) at the commit
pinned in pyproject.toml. Results live outside both repositories (default ~/exoma-ab, or
EXOMA_AB_OUT). Runs are single headless turns started by run_headless.py: the native arm with
`claude -p --safe-mode`, the Exoma arms with `claude -p` on the installed ~/.claude.
"""

from __future__ import annotations

import argparse
import datetime
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
AW_ROOT = HERE.parents[2]
OUT =Path(os.environ.get("EXOMA_AB_OUT") or Path.home() / "exoma-ab")
TASKS = json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))
DEFAULT_CONFIG = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def version_of(command: str) -> str | None:
    exe = shutil.which(command)
    if not exe:
        return None
    try:
        done = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (done.stdout or done.stderr).strip().splitlines()[0] if (done.stdout or done.stderr) else None


def arm_family(arm: str) -> str:
    return "exoma" if TASKS["arms"][arm]["exoma"] else "native"


def task_by_id(task_id: str) -> dict:
    return next(t for t in TASKS["tasks"] if t["id"] == task_id)


def parse_run_id(run_id: str) -> tuple[str, str, int]:
    match = re.fullmatch(r"(T\d+)-(.+)-r(\d+)", run_id)
    if not match or match.group(2) not in TASKS["arms"]:
        raise SystemExit(f"bad run id {run_id!r}; expected e.g. T1-native-r1")
    return match.group(1), match.group(2), int(match.group(3))


def cmd_schedule(args) -> int:
    arms = [a for a, spec in TASKS["arms"].items() if args.include_optional or not spec.get("optional")]
    rng = random.Random(args.seed)
    order = []
    for rep in range(1, TASKS["repetitions"] + 1):
        block = []
        for task in TASKS["tasks"]:
            shuffled = arms[:]
            rng.shuffle(shuffled)
            block.extend(f"{task['id']}-{arm}-r{rep}" for arm in shuffled)
        order.extend(block)
    path = OUT / "schedule.json"
    if path.exists() and not args.force:
        raise SystemExit(f"{path} exists; pass --force to replace it")
    write_json(path, {"created_at": now(), "seed": args.seed, "arms": arms, "order": order})
    print(f"{len(order)} runs scheduled -> {path}")
    for index, run_id in enumerate(order, 1):
        print(f"{index:>3}. {run_id}")
    return 0


def exoma_repo(explicit: str | None) -> Path:
    raw = explicit or os.environ.get("EXOMA_REPO")
    if not raw:
        raise SystemExit("name the local Exoma clone: --exoma PATH or EXOMA_REPO")
    repo = Path(raw).resolve()
    found = subprocess.run(["git", "-C", str(repo), "cat-file", "-t", TASKS["base_commit"]],
                           capture_output=True, text=True)
    if found.stdout.strip() != "commit":
        raise SystemExit(f"{repo} has no commit {TASKS['base_commit']}; fetch it first")
    return repo


def pinned_commit() -> str | None:
    match = re.search(r"Exoma\.git@([0-9a-f]{7,40})", (AW_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return match.group(1) if match else None


def code_differs(repo: Path, base: str) -> list[str]:
    """Non-Markdown paths that differ between the base commit and the clone's working tree."""
    names = subprocess.run(["git", "-C", str(repo), "diff", "--name-only", base],
                           capture_output=True, text=True).stdout.split()
    return [n for n in names if not n.endswith(".md")]


def build_tree(repo: Path, tree: Path, task: dict) -> None:
    archive = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", TASKS["base_commit"]],
                             capture_output=True, check=True)
    tree.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(tree, filter="data")
    if task.get("seed"):
        seeded = subprocess.run([sys.executable, "-I", str(HERE / task["seed"]), str(tree)])
        if seeded.returncode:
            raise SystemExit("seeding failed")
    git = ["git", "-C", str(tree)]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "config", "user.name", "exoma-ab"], check=True)
    subprocess.run([*git, "config", "user.email", "exoma-ab@localhost"], check=True)
    subprocess.run([*git, "config", "core.autocrlf", "false"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)


def setup_exoma(tree: Path, arm_spec: dict) -> dict:
    done = subprocess.run(["exoma", "--command", "init", "--work-dir", str(tree)], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"exoma init failed: {done.stderr or done.stdout}")
    provider_path = tree / ".workflow" / "second_agent.json"
    provider = read_json(provider_path, {}) or {}
    provider.update(arm_spec["second_agent"])
    write_json(provider_path, provider)
    config_path = tree / ".workflow" / "config.json"
    config = read_json(config_path, {}) or {}
    config.setdefault("commands", {})["verify_test_commands"] = ["python tests/run.py", "python3 tests/run.py"]
    write_json(config_path, config)
    return {"second_agent": provider.get("provider"), "second_agent_model": provider.get("default_model")}


def prepare_run(run_id: str, exoma: str | None = None, no_graph: bool = False) -> dict:
    """Build the run's tree and manifest; returns the manifest."""
    task_id, arm, rep = parse_run_id(run_id)
    task, arm_spec = task_by_id(task_id), TASKS["arms"][arm]
    run_dir = OUT / "runs" / run_id
    tree = run_dir / "tree"
    if tree.exists():
        raise SystemExit(f"{tree} already exists; a run is prepared once (delete the run dir to redo it)")
    repo = exoma_repo(exoma)
    pin = pinned_commit()
    if pin and not pin.startswith(TASKS["base_commit"]) and not TASKS["base_commit"].startswith(pin):
        print(f"WARNING: tasks.json base_commit {TASKS['base_commit']} is not the pinned Exoma commit {pin}")
    build_tree(repo, tree, task)
    graph = None
    if not no_graph and (repo / "graphify-out").is_dir():
        shutil.copytree(repo / "graphify-out", tree / "graphify-out")
        drift = code_differs(repo, TASKS["base_commit"])
        graph = {"copied": True, "matches_base": not drift, "code_drift": drift[:20]}
    exoma_meta = setup_exoma(tree, arm_spec) if arm_spec["exoma"] else None
    manifest = {
        "run_id": run_id, "task": task_id, "arm": arm, "family": arm_family(arm), "rep": rep,
        "tree": str(tree), "config_dir": str(DEFAULT_CONFIG), "safe_mode": bool(arm_spec.get("safe_mode")),
        "base_commit": TASKS["base_commit"], "exoma_repo": str(repo), "agent_workflow": str(AW_ROOT),
        "main_model": TASKS["main_model"], "graph": graph, "exoma": exoma_meta, "prepared_at": now(),
        "versions": {"claude": version_of("claude"), "exoma": version_of("exoma"), "codex": version_of("codex")},
        "deviations": [],
    }
    write_json(run_dir / "run.json", manifest)
    if graph and not graph["matches_base"]:
        print(f"WARNING: the Exoma clone's code differs from {TASKS['base_commit']} "
              f"({', '.join(graph['code_drift'][:5])}); its graphify-out may not describe the run tree")
    return manifest


def cmd_prepare(args) -> int:
    manifest = prepare_run(args.run_id, args.exoma, args.no_graph)
    print(f"Run {args.run_id} ready: {manifest['tree']}")
    print("Start it with: python tools/maintain/exoma_ab/run_headless.py --only " + args.run_id)
    return 0


def cmd_note(args) -> int:
    path = OUT / "runs" / args.run_id / "run.json"
    manifest = read_json(path)
    if manifest is None:
        raise SystemExit(f"no prepared run {args.run_id}")
    manifest["deviations"].append({"at": now(), "text": args.text})
    write_json(path, manifest)
    print(f"noted ({len(manifest['deviations'])} deviation(s))")
    return 0


def cmd_status(args) -> int:
    schedule = read_json(OUT / "schedule.json", {}) or {}
    for index, run_id in enumerate(schedule.get("order", []), 1):
        run_dir = OUT / "runs" / run_id
        state = ("collected" if (run_dir / "collected.json").exists()
                 else (read_json(run_dir / "run.json", {}) or {}).get("headless", {}).get("state", "prepared")
                 if (run_dir / "run.json").exists() else "todo")
        print(f"{index:>3}. {run_id:<24} {state}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("schedule")
    s.add_argument("--include-optional", action="store_true")
    s.add_argument("--seed", type=int, default=20261209)
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_schedule)
    p = sub.add_parser("prepare")
    p.add_argument("run_id")
    p.add_argument("--exoma", default=None, help="local Exoma clone (default: EXOMA_REPO)")
    p.add_argument("--no-graph", action="store_true")
    p.set_defaults(func=cmd_prepare)
    n = sub.add_parser("note")
    n.add_argument("run_id")
    n.add_argument("text")
    n.set_defaults(func=cmd_note)
    sub.add_parser("status").set_defaults(func=cmd_status)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
