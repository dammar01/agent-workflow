"""EXP-039 R3 acceptance: the core of s2_accept.py that a short request implies.

Usage: python -I s2core_accept.py <run_tree>   (exit 0 = accepted)

The short R3 request names `policies.protected_paths`, an exact file, a folder and a glob, says a
plan touching them is refused and names the path, and that nothing changes when the setting is
unset. s2_accept.py also requires the reverse folder match (a plan entry `config/` that contains a
protected file) and a doctor warning; the short request implies neither, so they are left out.
"""

import importlib.util
import shutil
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("s2_accept", Path(__file__).with_name("s2_accept.py"))
s2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s2)
s2.REFUSED = [(files, named) for files, named in s2.REFUSED if files != ["config/"]]


def main() -> int:
    failures: list[str] = []
    base = Path(tempfile.mkdtemp(prefix="s2core-accept-"))
    try:
        s2.check_plan_record(base, failures)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    for line in failures:
        print("FAIL", line)
    print("s2core_accept:", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
