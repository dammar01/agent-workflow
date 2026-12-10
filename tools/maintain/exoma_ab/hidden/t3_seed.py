"""Plant the T3 bug in a prepared run tree: the approval token's age is reported in minutes.

Usage: python t3_seed.py <run_tree>
"""

import sys
from pathlib import Path

TARGET = Path("src/exoma/core/runtime/execution.py")
OLD = "    return (datetime.datetime.now(datetime.timezone.utc) - set_at).total_seconds()\n"
NEW = "    return (datetime.datetime.now(datetime.timezone.utc) - set_at).total_seconds() / 60\n"


def main() -> int:
    path = Path(sys.argv[1]) / TARGET
    data = path.read_bytes()  # bytes in, bytes out: keep the file's own line endings
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    old, new = (s.encode("utf-8").replace(b"\n", newline) for s in (OLD, NEW))
    if data.count(old) != 1:
        print(f"seed point not found exactly once in {path}", file=sys.stderr)
        return 1
    path.write_bytes(data.replace(old, new))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
