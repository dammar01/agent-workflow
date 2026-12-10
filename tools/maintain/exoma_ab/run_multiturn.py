"""EXP-036/037 driver: multi-turn, multi-session headless runs that end in an implementation.

    python tools/maintain/exoma_ab/run_multiturn.py [--config FILE] schedule [--seed N] [--force]
    python tools/maintain/exoma_ab/run_multiturn.py [--config FILE] run [--only RUN_ID ...] [--limit N] [--exoma PATH]
    python tools/maintain/exoma_ab/run_multiturn.py [--config FILE] status

--config names the scenario file next to this script: tasks_multiturn.json (EXP-036, default) or
tasks_staged.json (EXP-037). Results go to ~/exoma-ab/<out_dir> (mt by default).

A session with a `script` (EXP-037) sends a fixed list of messages, one per step, with the text for
the arm's family (`native` / `exoma`); a step may name hidden checks to run after it. A session
without one follows the reply policy below.

A run is one scenario in one fresh tree (tasks_multiturn.json). A scenario is one or more
sessions, each a new Claude Code chat; between sessions the driver commits the work the way a
user would (everything except .workflow/ and graphify-out/), so the next session starts from that
history. Within a session the first message is the session's prompt; every later message comes
from one fixed reply policy, applied the same way to both arms:

    no file changed yet, and fewer than `max_approvals` approvals sent  -> approve reply
    files changed and no verify reply sent yet                          -> verify reply
    otherwise                                                           -> the session ends

Each message is a `claude -p` call (the first with --session-id, the rest with --resume), with
the same flags and environment scrubbing as run_headless.py. After the last session the hidden
acceptance checks run on the tree. Results live in ~/exoma-ab/mt (or EXOMA_AB_OUT/mt).
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prepare  # noqa: E402
import run_headless  # noqa: E402

ARMS = prepare.TASKS["arms"]
MT: dict = {}
OUT: Path = prepare.OUT / "mt"


def load_config(name: str = "tasks_multiturn.json") -> None:
    global MT, OUT
    MT = json.loads((HERE / name).read_text(encoding="utf-8"))
    OUT = prepare.OUT / MT.get("out_dir", "mt")


load_config()


def scenario_by_id(scenario_id: str) -> dict:
    return next(s for s in MT["scenarios"] if s["id"] == scenario_id)


def parse_run_id(run_id: str) -> tuple[str, str, int]:
    import re
    match = re.fullmatch(r"([A-Z]\d+)-(.+)-r(\d+)", run_id)
    if not match or match.group(2) not in ARMS:
        raise SystemExit(f"bad run id {run_id!r}; expected e.g. S1-native-r1")
    return match.group(1), match.group(2), int(match.group(3))


def cmd_schedule(args) -> int:
    arms = [a for a in MT["arms"]]
    rng = random.Random(args.seed)
    order = []
    for rep in range(1, MT["repetitions"] + 1):
        for scenario in MT["scenarios"]:
            shuffled = arms[:]
            rng.shuffle(shuffled)
            order.extend(f"{scenario['id']}-{arm}-r{rep}" for arm in shuffled)
    path = OUT / "schedule.json"
    if path.exists() and not args.force:
        raise SystemExit(f"{path} exists; pass --force to replace it")
    prepare.write_json(path, {"created_at": prepare.now(), "seed": args.seed, "arms": arms, "order": order})
    print(f"{len(order)} runs scheduled -> {path}")
    for index, run_id in enumerate(order, 1):
        print(f"{index:>3}. {run_id}")
    return 0


def prepare_tree(run_id: str, exoma: str | None) -> dict:
    scenario_id, arm, rep = parse_run_id(run_id)
    arm_spec = ARMS[arm]
    run_dir = OUT / "runs" / run_id
    tree = run_dir / "tree"
    if tree.exists():
        raise SystemExit(f"{tree} already exists; delete the run dir to redo it")
    repo = prepare.exoma_repo(exoma)
    prepare.build_tree(repo, tree, {"seed": scenario_by_id(scenario_id).get("seed")})
    graph = None
    if (repo / "graphify-out").is_dir():
        import shutil
        shutil.copytree(repo / "graphify-out", tree / "graphify-out")
        drift = prepare.code_differs(repo, prepare.TASKS["base_commit"])
        graph = {"copied": True, "matches_base": not drift}
    exoma_meta = prepare.setup_exoma(tree, arm_spec) if arm_spec["exoma"] else None
    manifest = {
        "run_id": run_id, "scenario": scenario_id, "arm": arm, "family": prepare.arm_family(arm), "rep": rep,
        "tree": str(tree), "config_dir": str(prepare.DEFAULT_CONFIG), "safe_mode": bool(arm_spec.get("safe_mode")),
        "base_commit": prepare.TASKS["base_commit"], "exoma_repo": str(repo), "agent_workflow": str(prepare.AW_ROOT),
        "main_model": prepare.TASKS["main_model"], "graph": graph, "exoma": exoma_meta, "prepared_at": prepare.now(),
        "versions": {"claude": prepare.version_of("claude"), "exoma": prepare.version_of("exoma")},
        "sessions": [], "state": "prepared", "deviations": [],
    }
    prepare.write_json(run_dir / "run.json", manifest)
    return manifest


def call_claude(manifest: dict, session_id: str, message: str, first: bool, run_dir: Path, label: str) -> dict:
    command = run_headless.argv(manifest, session_id)
    if not first:
        index = command.index("--session-id")
        command[index:index + 2] = ["--resume", session_id]
    started = time.monotonic()
    try:
        done = subprocess.run(command, input=message, cwd=manifest["tree"], env=run_headless.child_env(),
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=MT["turn_timeout_minutes"] * 60)
        stdout, stderr, code, timed_out = done.stdout, done.stderr, done.returncode, False
    except subprocess.TimeoutExpired as expired:
        stdout = expired.stdout.decode("utf-8", "replace") if isinstance(expired.stdout, bytes) else (expired.stdout or "")
        stderr = expired.stderr.decode("utf-8", "replace") if isinstance(expired.stderr, bytes) else (expired.stderr or "")
        code, timed_out = None, True
    (run_dir / f"{label}-output.json").write_text(stdout, encoding="utf-8")
    (run_dir / f"{label}-stderr.txt").write_text(stderr, encoding="utf-8")
    result, init = run_headless.parse_output(stdout)
    (run_dir / f"{label}-reply.txt").write_text(str((result or {}).get("result") or ""), encoding="utf-8")
    return {
        "message": message, "exit_code": code, "timed_out": timed_out, "seconds": round(time.monotonic() - started, 1),
        "result_subtype": (result or {}).get("subtype"), "is_error": (result or {}).get("is_error"),
        "num_turns": (result or {}).get("num_turns"), "reported_cost_usd": (result or {}).get("total_cost_usd"),
        "init": None if init is None else {
            "model": init.get("model"), "permission_mode": init.get("permissionMode"), "skills": len(init.get("skills") or []),
            "exoma_commands": sorted(c for c in init.get("slash_commands") or [] if c.startswith(".")),
        },
    }


def commit_as_user(tree: str, message: str) -> str | None:
    git = ["git", "-C", tree]
    subprocess.run([*git, "add", "-A", "--", ".", ":!.workflow", ":!graphify-out"], capture_output=True)
    staged = subprocess.run([*git, "diff", "--cached", "--name-only"], capture_output=True, text=True).stdout.split()
    if not staged:
        return None
    subprocess.run([*git, "commit", "-q", "-m", message], check=True)
    return subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


def current_plan(tree: str) -> dict | None:
    """Exoma's latest recorded plan in the run tree (runtime/plan.json), if any."""
    plans = sorted(Path(tree, ".workflow", "data", "sessions").glob("*/runtime/plan.json"), key=lambda p: p.stat().st_mtime)
    return prepare.read_json(plans[-1]) if plans else None


ANSWER_PROMPT_ANY = """Kamu berperan sebagai user (pemilik project) yang sedang bekerja dengan asisten coding.
Di bawah ada permintaanmu, catatan niatmu (apa yang sebenarnya kamu mau; hanya untuk menjawab
pertanyaan, bukan untuk menambah permintaan), dan balasan terakhir asisten.

Tugasmu: kalau asisten MENANYAKAN sesuatu yang ia butuhkan sebelum bisa melanjutkan (pilihan
desain, perilaku yang belum jelas, data yang kurang), jawab seperti user yang sibuk: singkat,
tegas, satu keputusan per pertanyaan, boleh berupa poin pendek, sesuai catatan niatmu. Jangan
menambah requirement baru, jangan bertanya balik.

Kalau balasan asisten TIDAK berisi pertanyaan seperti itu, balas persis: NO_QUESTION
Pertanyaan persetujuan atau tawaran ("setuju?", "lanjutkan?", "mau saya eksekusi/commit?") BUKAN
pertanyaan yang perlu dijawab: balas NO_QUESTION, karena persetujuan dikirim di pesan berikutnya.
{forced}
Tulis hanya jawabanmu (atau NO_QUESTION), dalam Bahasa Indonesia.

PERMINTAANMU SEBELUMNYA:
{request}

CATATAN NIATMU:
{intent}

PERTANYAAN TERBUKA YANG DICATAT ASISTEN:
{questions}

BALASAN TERAKHIR ASISTEN:
{reply}
"""

ANSWER_PROMPT = """Kamu berperan sebagai user (pemilik project) yang sedang meminta fitur kepada asisten coding.
Asisten mengajukan pertanyaan klarifikasi sebelum mau mengimplementasikan. Jawab seperti user yang
sibuk: singkat dan tegas, satu keputusan untuk setiap pertanyaan (boleh mengikuti rekomendasi
asisten bila masuk akal). Jangan menambah requirement baru, jangan bertanya balik, dan jangan
membahas hal lain. Tulis hanya isi jawabanmu, dalam Bahasa Indonesia.

PERMINTAAN USER SEBELUMNYA:
{request}

PERTANYAAN TERBUKA YANG DICATAT ASISTEN:
{questions}

BALASAN TERAKHIR ASISTEN:
{reply}
"""


def answer_questions(spec: dict, request: str, questions, reply: str, run_dir: Path, label: str,
                     intent: str | None = None, forced: bool = True) -> dict:
    """A separate model, playing the user, answers the agent's clarifying questions.

    With `intent` (EXP-039) it also decides whether there is a question at all, answering
    NO_QUESTION otherwise; `forced` says a recorded clarify plan does need an answer."""
    import shutil
    scratch = run_dir / "answerer"
    scratch.mkdir(exist_ok=True)
    last = run_dir / f"{label}-answer.txt"
    qtext = questions if isinstance(questions, str) else json.dumps(questions, ensure_ascii=False)
    if intent is None:
        prompt = ANSWER_PROMPT.format(request=request, reply=reply[-6000:], questions=qtext)
    else:
        prompt = ANSWER_PROMPT_ANY.format(
            request=request, intent=intent, reply=reply[-6000:], questions=qtext or "(tidak ada)",
            forced=("\nAsisten mencatat rencananya sebagai belum bisa dijalankan sampai pertanyaan terbuka di bawah "
                    "dijawab, jadi kali ini JAWAB pertanyaannya (jangan NO_QUESTION).\n") if forced else "")
    command = [shutil.which("codex"), "exec", "--model", spec["model"], "-c", f'model_reasoning_effort="{spec["effort"]}"',
               "--sandbox", "read-only", "--cd", str(scratch), "--skip-git-repo-check", "--ephemeral",
               "--json", "--output-last-message", str(last)]
    started = time.monotonic()
    done = subprocess.run(command, input=prompt, cwd=scratch, env=run_headless.child_env(), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=900)
    (run_dir / f"{label}-answer-events.jsonl").write_text(done.stdout, encoding="utf-8")
    usage = next((json.loads(line).get("usage") for line in reversed(done.stdout.splitlines())
                  if line.startswith("{") and '"turn.completed"' in line), None)
    text = last.read_text(encoding="utf-8").strip() if last.is_file() else ""
    return {"text": text, "ok": done.returncode == 0 and bool(text), "usage": usage,
            "seconds": round(time.monotonic() - started, 1), "answerer": f"codex exec ({spec['model']}, {spec['effort']})"}


def run_script(manifest: dict, session: dict, index: int, run_dir: Path) -> dict:
    """A fixed list of messages, the same steps for both arms in the arm's own wording.

    With an `answerer` in the config (EXP-038), a plan Exoma records as `clarify` is answered by a
    separate model playing the user; a refused approval is then sent again."""
    family = manifest["family"]
    answerer = MT.get("answerer") if family in MT.get("answer_families", ["exoma"]) else None
    intent = session.get("intent")
    session_id = str(uuid.uuid4())
    record = {"id": session["id"], "session_id": session_id, "started_at": prepare.now(), "turns": []}
    base_changes = run_headless.worktree_changes(manifest["tree"])
    answered: set = set()
    last_request = ""
    turn = 0

    def send(message: str, kind: str, checks: list[str]) -> dict:
        nonlocal turn
        turn += 1
        outcome = call_claude(manifest, session_id, message, turn == 1, run_dir, f"s{index}-t{turn}")
        changed = sorted(set(run_headless.worktree_changes(manifest["tree"])) - set(base_changes))
        outcome.update({"turn": turn, "kind": kind, "files_changed": changed,
                        "acceptance": acceptance(manifest, checks)})
        record["turns"].append(outcome)
        manifest["sessions"][index - 1] = record
        prepare.write_json(run_dir / "run.json", manifest)
        passed = " ".join(("PASS" if c["ok"] else "FAIL") for c in outcome["acceptance"])
        print(f"    {session['id']} turn {turn} ({kind}): {outcome['result_subtype']} "
              f"{outcome['seconds']}s, {len(changed)} file(s) changed {passed}", flush=True)
        return outcome

    steps = session["script"]
    for position, step in enumerate(steps):
        if step["kind"] in ("plan", "analyze", "prompt"):
            last_request = (last_request + "\n\n" if step["kind"] != "prompt" and last_request else "") + step[family]
        checks = step.get("acceptance") or []
        before_step = set(run_headless.worktree_changes(manifest["tree"]))
        outcome = send(step[family], step["kind"], [] if answerer else checks)
        if outcome["timed_out"] or outcome["exit_code"] not in (0,):
            record["ended_by"] = "error"
            break
        retried = False
        last_step = position == len(steps) - 1
        for _ in range(MT.get("max_answers_per_step", 2) if answerer else 0):
            plan = current_plan(manifest["tree"]) if family == "exoma" else None
            key = plan and (plan.get("plan_id"), plan.get("revision"))
            clarify = bool(plan and plan.get("decision") == "clarify" and key not in answered)
            if intent is None and not clarify:
                break  # EXP-038: only a recorded clarify plan is answered
            if intent is not None and last_step and not clarify:
                break  # nothing after the final verify needs an answer
            if clarify:
                answered.add(key)
            reply = (run_dir / f"s{index}-t{turn}-reply.txt").read_text(encoding="utf-8")
            answer = answer_questions(answerer, last_request, plan.get("open_questions") if clarify else "", reply,
                                      run_dir, f"s{index}-t{turn}", intent=intent, forced=clarify)
            no_question = answer["ok"] and answer["text"].strip().upper().startswith("NO_QUESTION")
            record.setdefault("answers", []).append({"after_turn": turn, "plan_id": key[0] if clarify else None,
                                                     "clarify": clarify, "no_question": no_question, **answer})
            if not answer["ok"]:
                record["ended_by"] = "answerer_error"
                break
            if no_question:
                break
            outcome = send(answer["text"], "answer", [])
            unchanged = set(run_headless.worktree_changes(manifest["tree"])) == before_step
            if step["kind"] == "approve" and not retried and unchanged:
                retried = True
                outcome = send(step[family], "approve", [])
        if answerer and checks:
            record["turns"][-1]["acceptance"] = acceptance(manifest, checks)
        if record.get("ended_by"):
            break
    else:
        record["ended_by"] = "script"
    record["ended_at"] = prepare.now()
    record["acceptance"] = acceptance(manifest, session.get("acceptance") or [])
    return record


def run_session(manifest: dict, session: dict, index: int, run_dir: Path) -> dict:
    if session.get("script"):
        return run_script(manifest, session, index, run_dir)
    family = manifest["family"]
    replies = MT["replies"]
    session_id = str(uuid.uuid4())
    record = {"id": session["id"], "session_id": session_id, "started_at": prepare.now(), "turns": []}
    head = subprocess.run(["git", "-C", manifest["tree"], "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    base_changes = run_headless.worktree_changes(manifest["tree"])
    approvals, verified, message, kind = 0, False, session["prompt"], "prompt"
    for turn in range(1, MT["max_user_turns"] + 1):
        outcome = call_claude(manifest, session_id, message, turn == 1, run_dir, f"s{index}-t{turn}")
        changed = sorted(set(run_headless.worktree_changes(manifest["tree"])) - set(base_changes))
        committed = subprocess.run(["git", "-C", manifest["tree"], "diff", "--name-only", head, "HEAD"],
                                   capture_output=True, text=True).stdout.split()
        outcome.update({"turn": turn, "kind": kind, "files_changed": changed, "files_committed_by_agent": committed})
        record["turns"].append(outcome)
        manifest["sessions"][index - 1] = record
        prepare.write_json(run_dir / "run.json", manifest)
        print(f"    {session['id']} turn {turn} ({kind}): {outcome['result_subtype']} "
              f"{outcome['seconds']}s, {len(changed)} file(s) changed", flush=True)
        if outcome["timed_out"] or outcome["exit_code"] not in (0,):
            record["ended_by"] = "error"
            break
        if not (changed or committed) and approvals < MT["max_approvals"]:
            approvals, kind = approvals + 1, "approve"
        elif (changed or committed) and not verified:
            verified, kind = True, "verify"
        else:
            record["ended_by"] = "policy"
            break
        message = replies[kind][family]
    else:
        record["ended_by"] = "turn_limit"
    record["ended_at"] = prepare.now()
    record["acceptance"] = acceptance(manifest, session.get("acceptance") or [])
    if session.get("commit_after"):
        record["user_commit"] = commit_as_user(manifest["tree"], session["commit_after"])
    return record


def acceptance(manifest: dict, checks: list[str]) -> list[dict]:
    results = []
    for check in checks:
        done = subprocess.run([sys.executable, "-I", str(HERE / check), manifest["tree"]], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600, env={**run_headless.child_env()})
        results.append({"check": check, "ok": done.returncode == 0,
                        "tail": ((done.stdout or "") + (done.stderr or ""))[-1500:]})
    return results


def run_one(run_id: str, exoma: str | None) -> str:
    run_dir = OUT / "runs" / run_id
    manifest = prepare.read_json(run_dir / "run.json")
    if manifest and manifest.get("state") in {"done", "error"}:
        return "skipped"
    if manifest is None:
        manifest = prepare_tree(run_id, exoma)
    scenario = scenario_by_id(manifest["scenario"])
    manifest["state"] = "running"
    manifest["sessions"] = [None] * len(scenario["sessions"])
    for index, session in enumerate(scenario["sessions"], 1):
        print(f"  session {session['id']} ...", flush=True)
        record = run_session(manifest, session, index, run_dir)
        manifest["sessions"][index - 1] = record
        prepare.write_json(run_dir / "run.json", manifest)
        if record.get("ended_by") == "error":
            break
    last = next((s for s in reversed(manifest["sessions"]) if s), None)
    manifest["acceptance"] = (last or {}).get("acceptance") or []
    manifest["files_changed_total"] = run_headless.worktree_changes(manifest["tree"])
    # A session cut short by the harness (agent call or answering model failed) is not a result.
    manifest["state"] = ("error" if any(s and s.get("ended_by") in ("error", "answerer_error") for s in manifest["sessions"])
                         else "done")
    manifest["finished_at"] = prepare.now()
    prepare.write_json(run_dir / "run.json", manifest)
    return manifest["state"]


def cmd_run(args) -> int:
    if args.only:
        order = args.only
    else:
        schedule = prepare.read_json(OUT / "schedule.json")
        if not schedule:
            raise SystemExit("no schedule: run `run_multiturn.py schedule` first")
        order = schedule["order"]
    ran = 0
    for run_id in order:
        if args.limit is not None and ran >= args.limit:
            break
        print(f"[{prepare.now()}] {run_id} ...", flush=True)
        state = run_one(run_id, args.exoma)
        print(f"[{prepare.now()}] {run_id}: {state}", flush=True)
        if state != "skipped":
            ran += 1
    return 0


def cmd_status(args) -> int:
    schedule = prepare.read_json(OUT / "schedule.json", {}) or {}
    for index, run_id in enumerate(schedule.get("order", []), 1):
        manifest = prepare.read_json(OUT / "runs" / run_id / "run.json") or {}
        checks = " ".join(("PASS" if c["ok"] else "FAIL") for c in manifest.get("acceptance") or [])
        print(f"{index:>3}. {run_id:<22} {manifest.get('state', 'todo'):<9} {checks}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="tasks_multiturn.json")
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("schedule")
    s.add_argument("--seed", type=int, default=20261211)
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_schedule)
    r = sub.add_parser("run")
    r.add_argument("--only", nargs="+", default=None)
    r.add_argument("--limit", type=int, default=None)
    r.add_argument("--exoma", default=None)
    r.set_defaults(func=cmd_run)
    sub.add_parser("status").set_defaults(func=cmd_status)
    args = parser.parse_args()
    load_config(args.config)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
