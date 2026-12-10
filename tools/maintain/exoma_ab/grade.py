"""EXP-035 blind grading: one headless grader session per task scores that task's answers.

    python tools/maintain/exoma_ab/grade.py [--grader claude|codex] [--tasks T1 T2 ...] [--model M]
                                            [--exoma PATH] [--seed N] [--force]
    python tools/maintain/exoma_ab/grade.py --compare

The grader sees the task's prompt, its checklist and the answers under their random codes, in a
shuffled order, and a fresh read-only tree of the base commit (with the T3 bug planted) to check
claims against. It never sees exoma-ab-key.json, run.json or any run tree.
- claude: `claude -p --safe-mode` with read-only tools; scores go into blind/scores.csv (the
  scores collect.py uses).
- codex: `codex exec --sandbox read-only --ephemeral`; scores go into blind/scores-codex.csv.
Rows already scored are kept unless --force. Grader, model, order and session ids are appended
to blind/grader.json. --compare (once both files are full) reads the key and writes
blind/grader-agreement.json: item agreement per task and median quality per task, arm and grader.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import shutil
import statistics
import subprocess
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare  # noqa: E402
import run_headless  # noqa: E402

OUT, TASKS = prepare.OUT, prepare.TASKS
BLIND = OUT / "blind"
GRADER_TREE = OUT / "grader-tree"

INSTRUCTIONS = """Kamu adalah penilai buta untuk sebuah eksperimen. Di bawah ada sebuah tugas yang diberikan ke
beberapa agen AI, checklist penilaian, dan jawaban-jawaban agen dengan kode acak. Direktori kerjamu
adalah codebase yang dianalisis agen (commit {base}{seed_note}). Baca file di direktori ini
(hanya baca) untuk memeriksa klaim terhadap kode bila perlu.

Aturan:
- Untuk setiap jawaban dan setiap butir checklist: 1 bila jawaban menyebut butir itu DAN benar
  menurut kode; selain itu 0. Parafrase boleh; yang dinilai isi, bukan gaya atau format
  (blok seperti [EVIDENCE] atau [PLAN] tidak menambah atau mengurangi nilai).
- false_claims = jumlah klaim faktual tentang codebase di jawaban itu yang bertentangan dengan kode.
  Hitung hanya klaim yang jelas salah, bukan yang tidak disebut atau yang kurang lengkap.
- Nilai setiap jawaban sendiri-sendiri dengan standar yang sama. Jangan ubah file apa pun.

Balas HANYA dengan satu objek JSON, tanpa teks lain:
{{"scores": [{{"code": "R123", "items": [1, 0, ...], "false_claims": 0, "false_claim_list": ["..."], "notes": "..."}}]}}
`items` berisi tepat {n} angka, berurutan sesuai checklist.

TUGAS YANG DIBERIKAN KE AGEN:
{prompt}

CHECKLIST:
{checklist}

JAWABAN:
{answers}
"""


def grader_tree(exoma: str | None) -> Path:
    if GRADER_TREE.exists():
        return GRADER_TREE
    repo = prepare.exoma_repo(exoma)
    seeded = next(t for t in TASKS["tasks"] if t.get("seed"))
    prepare.build_tree(repo, GRADER_TREE, seeded)
    return GRADER_TREE


def parse_scores(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the grader's reply")
    return json.loads(text[start:end + 1])


def run_claude(prompt: str, model: str, tree: Path, task_id: str) -> tuple[str, str]:
    session_id = str(uuid.uuid4())
    command = [shutil.which("claude"), "-p", "--safe-mode", "--model", model, "--effort", TASKS["effort"],
               "--tools", "Read,Grep,Glob", "--permission-mode", "auto", "--permission-prompts", "none",
               "--output-format", "json", "--session-id", session_id]
    done = subprocess.run(command, input=prompt, cwd=tree, env=run_headless.child_env(), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=3600)
    (BLIND / f"grader-{task_id}-output.json").write_text(done.stdout, encoding="utf-8")
    result, _ = run_headless.parse_output(done.stdout)
    if not result or result.get("is_error"):
        raise SystemExit(f"grader failed on {task_id}: {done.stderr[-800:] or done.stdout[-800:]}")
    return result.get("result") or "", session_id


def run_codex(prompt: str, model: str, tree: Path, task_id: str) -> tuple[str, str]:
    last = BLIND / f"grader-codex-{task_id}-last.txt"
    command = [shutil.which("codex"), "exec", "--model", model, "-c", f'model_reasoning_effort="{TASKS["effort"]}"',
               "--sandbox", "read-only", "--cd", str(tree), "--skip-git-repo-check", "--ephemeral",
               "--json", "--output-last-message", str(last)]
    done = subprocess.run(command, input=prompt, cwd=tree, env=run_headless.child_env(), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=3600)
    (BLIND / f"grader-codex-{task_id}-events.jsonl").write_text(done.stdout, encoding="utf-8")
    (BLIND / f"grader-codex-{task_id}-stderr.txt").write_text(done.stderr, encoding="utf-8")
    thread = next((json.loads(line).get("thread_id") for line in done.stdout.splitlines()
                   if line.startswith("{") and '"thread.started"' in line), None)
    if done.returncode or not last.is_file():
        raise SystemExit(f"codex grader failed on {task_id}: {done.stderr[-800:]}")
    return last.read_text(encoding="utf-8"), thread or ""


def grade_task(task: dict, grader: str, model: str, rng: random.Random, tree: Path) -> dict:
    files = sorted(BLIND.glob(f"R*-{task['id']}.md"))
    rng.shuffle(files)
    codes = [f.name.split("-")[0] for f in files]
    answers = "\n\n".join(f"===== JAWABAN {code} =====\n{f.read_text(encoding='utf-8').strip()}\n===== AKHIR {code} ====="
                          for code, f in zip(codes, files))
    checklist = "\n".join(f"{i}. {item}" for i, item in enumerate(task["checklist"], 1))
    seed_note = "; bug T3 sengaja ditanam: `_token_age` membagi dengan 60" if task.get("seed") else ""
    prompt = INSTRUCTIONS.format(base=TASKS["base_commit"], seed_note=seed_note, n=len(task["checklist"]),
                                 prompt=task["prompt"], checklist=checklist, answers=answers)
    runner = run_codex if grader == "codex" else run_claude
    text, session_id = runner(prompt, model, tree, task["id"])
    scores = parse_scores(text)
    by_code = {s["code"]: s for s in scores.get("scores") or []}
    missing = [c for c in codes if c not in by_code or len(by_code[c].get("items") or []) != len(task["checklist"])]
    if missing:
        raise SystemExit(f"grader reply for {task['id']} lacks valid scores for {missing}")
    return {"task": task["id"], "order": codes, "session_id": session_id, "scores": by_code}


def scores_path(grader: str) -> Path:
    path = BLIND / ("scores-codex.csv" if grader == "codex" else "scores.csv")
    if not path.exists():
        # Same codes and columns as the primary file, scores empty.
        with open(BLIND / "scores.csv", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            fields, rows = reader.fieldnames, [{"code": r["code"], "task": r["task"]} for r in reader]
        with open(path, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    return path


def read_scores(path: Path) -> dict:
    with open(path, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    out = {}
    for row in rows:
        items = [int(row[k]) for k in sorted((k for k in row if k.startswith("item_") and row[k] not in (None, "")),
                                             key=lambda k: int(k.split("_")[1]))]
        if items:
            out[row["code"]] = {"task": row["task"], "items": items, "false_claims": int(row.get("false_claims") or 0)}
    return out


def compare() -> int:
    key = prepare.read_json(BLIND / "exoma-ab-key.json", {}) or {}
    first, second = read_scores(BLIND / "scores.csv"), read_scores(BLIND / "scores-codex.csv")
    if set(first) != set(key) or set(second) != set(key):
        raise SystemExit("both score files must be complete before comparing")
    report = {"tasks": {}}
    for task in sorted({v["task"] for v in first.values()}):
        codes = [c for c in key if first[c]["task"] == task]
        pairs = [(a, b) for c in codes for a, b in zip(first[c]["items"], second[c]["items"])]
        agree = sum(1 for a, b in pairs if a == b) / len(pairs)
        p_yes = (sum(a for a, _ in pairs) / len(pairs)) * (sum(b for _, b in pairs) / len(pairs))
        p_no = (1 - sum(a for a, _ in pairs) / len(pairs)) * (1 - sum(b for _, b in pairs) / len(pairs))
        chance = p_yes + p_no
        kappa = None if chance == 1 else round((agree - chance) / (1 - chance), 3)
        cell = {"item_agreement": round(agree, 3), "cohen_kappa": kappa, "by_arm": {}}
        for arm in TASKS["arms"]:
            arm_codes = [c for c in codes if key[c].split("-", 1)[1].rsplit("-r", 1)[0] == arm]
            if not arm_codes:
                continue
            q = lambda s: sorted(sum(s[c]["items"]) - s[c]["false_claims"] for c in arm_codes)
            cell["by_arm"][arm] = {"claude_quality": q(first), "codex_quality": q(second),
                                   "claude_median": statistics.median(q(first)), "codex_median": statistics.median(q(second))}
        report["tasks"][task] = cell
    prepare.write_json(BLIND / "grader-agreement.json", report)
    print(json.dumps(report, indent=1))
    return 0


def write_scores(graded: list[dict], force: bool, grader: str) -> None:
    path = scores_path(grader)
    with open(path, encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fields, rows = reader.fieldnames, list(reader)
    for row in rows:
        score = next((g["scores"][row["code"]] for g in graded if row["code"] in g["scores"]), None)
        if score is None or (not force and any(row.get(f"item_{i}") not in (None, "") for i in range(1, 15))):
            continue
        for i, value in enumerate(score["items"], 1):
            row[f"item_{i}"] = int(bool(value))
        row["false_claims"] = int(score.get("false_claims") or 0)
        claims = "; ".join(score.get("false_claim_list") or [])
        row["notes"] = re.sub(r"\s+", " ", f"{score.get('notes') or ''} | false: {claims}".strip(" |"))[:1000]
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--grader", choices=("claude", "codex"), default="claude")
    parser.add_argument("--tasks", nargs="+", default=None)
    parser.add_argument("--model", default=None, help="default: the main model (claude) or gpt-6-luna (codex)")
    parser.add_argument("--exoma", default=None)
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--force", action="store_true", help="overwrite rows that already have scores")
    parser.add_argument("--compare", action="store_true", help="compare scores.csv with scores-codex.csv")
    args = parser.parse_args()
    if args.compare:
        return compare()
    model = args.model or ("gpt-6-luna" if args.grader == "codex" else TASKS["main_model"])
    tree = grader_tree(args.exoma)
    rng = random.Random(args.seed)
    tasks = [t for t in TASKS["tasks"] if t.get("checklist") and (not args.tasks or t["id"] in args.tasks)]
    graded = []
    for task in tasks:
        print(f"[{prepare.now()}] grading {task['id']} with {args.grader} ...", flush=True)
        graded.append(grade_task(task, args.grader, model, rng, tree))
    write_scores(graded, args.force, args.grader)
    label = (f"codex exec --sandbox read-only ({model}, effort {TASKS['effort']})" if args.grader == "codex"
             else f"claude -p --safe-mode ({model}, effort {TASKS['effort']})")
    log_path = BLIND / "grader.json"
    log = prepare.read_json(log_path, {"runs": []}) or {"runs": []}
    log["runs"].append({"at": prepare.now(), "grader": label, "seed": args.seed,
                        "tasks": [{k: g[k] for k in ("task", "order", "session_id")} for g in graded]})
    prepare.write_json(log_path, log)
    print(f"scores written to {scores_path(args.grader)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
