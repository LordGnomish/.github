"""A trial that never comes into main: both guards of the whole repository, on a machine of GitHub."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class Guard(unittest.TestCase):
    def test_guard(self):
        with tempfile.TemporaryDirectory() as place:
            tree = Path(place, "tree")
            shutil.copytree(HERE, tree, ignore=shutil.ignore_patterns("test_guard.py", "tests-yml.txt", "plant.yml", "__pycache__"))
            (tree / ".github/workflows").mkdir(exist_ok=True)
            shutil.copy(HERE / "tests-yml.txt", tree / ".github/workflows/tests.yml")
            for file in ("test_tests.py", "tests.py"):
                done = subprocess.run([sys.executable, "-I", "-B", file], cwd=tree, capture_output=True, text=True)
                with open(f"/proc/{os.getppid()}/fd/1", "w", encoding="utf-8") as log:
                    for line in (done.stdout + done.stderr).splitlines()[-12:]:
                        print(f"PLANT guard {file} {sys.version.split()[0]} | {line[:200]}", file=log, flush=True)
                self.assertEqual(done.returncode, 0)
