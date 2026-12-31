"""A trial that never comes into main: the shared check for the two crates of evcc-rattle, without the nine new tests."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
RATTLE = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
BEGAN = time.time()
BUILD = '''load("@rattle//bazel:rules.bzl", "rattle_library", "rattle_test")

rattle_library(name = "energy_policy", srcs = ["src/lib.rt"], root = "src/lib.rt")

rattle_test(name = "energy_policy_test", size = "small", crate = ":energy_policy")

rattle_library(name = "adapter_contracts", srcs = ["src/adapters.rt"], root = "src/adapters.rt")

rattle_test(name = "adapter_contracts_test", size = "small", crate = ":adapter_contracts")
'''


def note(*words):
    with open(f"/proc/{os.getppid()}/fd/1", "w", encoding="utf-8") as log:
        for line in " ".join(map(str, words)).splitlines():
            print(f"PLANT evcc {int(time.time() - BEGAN):5} s | {line[:250]}", file=log, flush=True)


def git(*words, cwd):
    subprocess.run(["git", *words], cwd=cwd, check=True, capture_output=True, text=True)


class Real(unittest.TestCase):
    def test_all(self):
        place = Path(tempfile.mkdtemp())
        (place / "rattle").mkdir()
        git("init", "-q", cwd=place / "rattle")
        git("fetch", "-q", "--depth=1", "https://github.com/anthropics/rattle", RATTLE, cwd=place / "rattle")
        git("checkout", "-q", "FETCH_HEAD", cwd=place / "rattle")
        git("clone", "-q", "--depth=1", "https://github.com/LordGnomish/evcc-rattle", "repository", cwd=place)
        home = place / "repository"
        done = subprocess.run([sys.executable, "-I", HERE / "rattle.py"], cwd=home, capture_output=True, text=True)
        note("main as it is today ended with", done.returncode, "\n" + done.stderr[-600:])
        for patch in ("evcc-1.patch", "evcc-2.patch"):
            git("apply", str(HERE / patch), cwd=home)
        (home / "BUILD.bazel").write_text(BUILD, encoding="utf-8")
        lines = (HERE / "evcc-native.tests").read_text(encoding="utf-8").splitlines(True)
        (home / "tests/native.tests").write_text("".join(line for line in lines if not line.startswith("src/tests.rs ")), encoding="utf-8")
        shutil.rmtree(place / "proved", ignore_errors=True)
        done = subprocess.run([sys.executable, "-I", HERE / "rattle.py"], cwd=home, capture_output=True, text=True)
        note("with both crates ended with", done.returncode, "\n" + done.stderr[-1200:] + "\n" + done.stdout[-1500:])
        self.assertEqual(done.returncode, 0)
