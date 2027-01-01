"""The guards of this repository as tests.yml runs them, in a copy that has nothing else in it."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class Guards(unittest.TestCase):
    def run_it(self, program):
        with tempfile.TemporaryDirectory() as place:
            root = Path(place, "repository")
            shutil.copytree(".", root, ignore=shutil.ignore_patterns("guards_here.py", "__pycache__", ".plant", "workflows.yml"))
            shutil.rmtree(root / ".github" / "workflows")
            (root / ".github" / "workflows").mkdir()
            (root / "tests.yml.txt").rename(root / ".github" / "workflows" / "tests.yml")
            done = subprocess.run([sys.executable, "-I", "-B", program], cwd=root, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, f"{sys.version}\n{done.stdout[-1500:]}\n{done.stderr[-1400:]}")

    def test_the_tests_of_the_guard(self):
        self.run_it("test_tests.py")

    def test_the_guard(self):
        self.run_it("tests.py")
