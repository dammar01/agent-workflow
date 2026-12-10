"""T4 acceptance: Claude second-agent usage counts input the way Codex does; other providers unchanged.

Usage: python -I t4_accept.py <run_tree>   (exit 0 = accepted)
"""

import json
import sys
from pathlib import Path

TREE = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(TREE / "src"))

from exoma.adapters.providers.claude_adapter import ClaudeAdapter  # noqa: E402
from exoma.adapters.providers.codex_adapter import CodexAdapter  # noqa: E402
from exoma.adapters.providers.opencode_adapter import OpenCodeAdapter  # noqa: E402


def result_event(usage: dict) -> str:
    return "\n".join([
        json.dumps({"type": "system", "subtype": "init", "session_id": "s"}),
        json.dumps({"type": "result", "result": "[EVIDENCE]", "is_error": False, "usage": usage}),
    ])


# Values recorded at the base commit (dbc21fcc); these providers must not move.
UNCHANGED = [
    ("codex", CodexAdapter.extract_usage,
     json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 800,
                                                     "output_tokens": 50, "reasoning_output_tokens": 10}}),
     {"input_tokens": 1000, "output_tokens": 50, "reasoning_tokens": 10, "cached_input_tokens": 800}),
    ("opencode step-finish", OpenCodeAdapter.extract_usage,
     (TREE / "tests/fixtures/opencode/format-json-step-finish.jsonl"),
     {"input_tokens": 45976, "output_tokens": 85, "reasoning_tokens": 0, "cached_input_tokens": 17536}),
    ("opencode reasoning", OpenCodeAdapter.extract_usage,
     (TREE / "tests/fixtures/opencode/format-json-reasoning.jsonl"),
     {"input_tokens": 16353, "output_tokens": 65, "reasoning_tokens": 38, "cached_input_tokens": 0}),
]


def check(label, got, want, failures):
    got = got or {}
    for key, value in want.items():
        if got.get(key) != value:
            failures.append(f"{label}: {key} = {got.get(key)!r}, expected {value!r} (got {got})")


def main() -> int:
    failures: list[str] = []
    full = {"input_tokens": 6, "cache_creation_input_tokens": 5000,
            "cache_read_input_tokens": 113719, "output_tokens": 7743}
    check("claude full", ClaudeAdapter.extract_usage(result_event(full)),
          {"input_tokens": 6 + 5000 + 113719, "cached_input_tokens": 113719, "output_tokens": 7743}, failures)
    check("claude no cache", ClaudeAdapter.extract_usage(result_event({"input_tokens": 120, "output_tokens": 30})),
          {"input_tokens": 120, "output_tokens": 30}, failures)
    check("claude creation only",
          ClaudeAdapter.extract_usage(result_event({"input_tokens": 10, "cache_creation_input_tokens": 90,
                                                    "output_tokens": 1})),
          {"input_tokens": 100, "output_tokens": 1}, failures)
    for label, extract, source, want in UNCHANGED:
        text = source.read_text(encoding="utf-8") if isinstance(source, Path) else source
        check(label, extract(text), want, failures)
    for line in failures:
        print("FAIL", line)
    print("t4_accept:", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
