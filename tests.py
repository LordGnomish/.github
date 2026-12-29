#!/usr/bin/env python3
"""Runs the tests of every shared check, and is red if a check has none.

One folder is one check: action.yml, a script in Python without any package, and test_*.py next to it.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIXED = re.compile(r"^\s*(?:- )?uses:\s*(?:\./\S*|[\w.-]+/[\w./-]+@[0-9a-f]{40})\s*(?:#.*)?$")


def problems(folder):
    """What is wrong with one check, in words."""
    found = []
    action = folder / "action.yml"
    if not action.is_file():
        found.append("it has no action.yml")
    elif bad := [line.strip() for line in action.read_text().splitlines() if "uses:" in line and not FIXED.match(line)]:
        found.append(f"an action without a full commit: {bad}")
    if not list(folder.glob("test_*.py")):
        return [*found, "it has no tests"]
    done = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-v", "-p", "test_*.py"], cwd=folder, capture_output=True, text=True, check=False)
    print(done.stderr)
    count = re.search(r"^Ran (\d+) tests?", done.stderr, re.MULTILINE)
    if done.returncode or not count or count[1] == "0":
        found.append("its tests do not pass, or there are none")
    if "skipped" in done.stderr:
        found.append("a test was left out")
    return found


def main():
    folders = sorted(one for one in ROOT.iterdir() if one.is_dir() and not one.name.startswith((".", "__")))
    wrong = {folder.name: found for folder in folders if (found := problems(folder))}
    for name, found in wrong.items():
        print(f"{name}: {'; '.join(found)}", file=sys.stderr)
    print(f"{len(folders)} checks, {len(wrong)} with a problem")
    return bool(wrong)


if __name__ == "__main__":
    sys.exit(main())
