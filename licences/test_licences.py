"""Tests for licences.py.

Every test makes a real small repository with git and starts licences.py as the action does.
osv-scanner is played by a small script of Python: it writes down its words in FAKE_LOG and
says what the test wants, from the plan in FAKE_PLAN, at an address that begins with file://.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parent
SCRIPT = CHECK / "licences.py"
LICENCES_WORD = "--licenses=Apache-2.0,MIT,MIT-0,BSD-2-Clause,BSD-3-Clause,ISC,Zlib,0BSD,CC0-1.0,Unlicense,Unicode-3.0,BSL-1.0,MPL-2.0"

FAKE = """#!/usr/bin/env python3
import json, os, sys
words = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(words) + "\\n")
plan = json.load(open(os.environ["FAKE_PLAN"]))
locks = [w.split("=", 1)[1] for w in words if w.startswith("--lockfile=")]
if plan.get("scanned", True):
    for lock in locks:
        sys.stderr.write(f"Scanned {lock} file and found 1 packages\\n")
if "raw" in plan:
    sys.stdout.write(plan["raw"])
else:
    answer = {"results": []}
    if plan.get("results", True):
        for lock in locks:
            answer["results"].append({"source": {"path": lock}, "packages": plan.get("packages", [])})
    sys.stdout.write(json.dumps(answer))
sys.exit(plan.get("code", 0))
"""

GIT_ENV = dict(
    os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com"
)

SWIFT_ENTRY = """[[library]]
lock = "Package.resolved"
name = "*"
licence = "MIT"
reason = "the test has looked at the Swift package"
"""

STRANGE_ENTRY = """[[library]]
lock = "crates/Cargo.lock"
name = "strange"
licence = "GPL-3.0-only"
reason = "the test has looked at it"
"""


class Licences(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.log = self.root / "words.log"
        self.plan_file = self.root / "plan.json"
        self.fake = self.root / "fake-osv-scanner"
        self.fake.write_text(FAKE)
        self.fake.chmod(0o700)
        self.digest = hashlib.sha256(self.fake.read_bytes()).hexdigest()
        self.git("init", "-q")

    def git(self, *words):
        subprocess.run(["git", "-C", str(self.repo), *words], check=True, env=GIT_ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def commit(self, files):
        if ".github/licences.toml" in files:
            files = {".github/protected.toml": 'files = [".github/licences.toml"]\n'} | files
        for path, text in files.items():
            target = self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "c")

    def play(self, plan, event="push", digest=None):
        self.plan_file.write_text(json.dumps(plan))
        env = dict(
            os.environ, GITHUB_ACTION_PATH=str(CHECK), GITHUB_EVENT_NAME=event, FAKE_LOG=str(self.log), FAKE_PLAN=str(self.plan_file)
        )
        words = [sys.executable, "-I", str(SCRIPT), "--scanner", self.fake.as_uri(), "--sha256", digest or self.digest]
        return subprocess.run(words, cwd=self.repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def words(self):
        return json.loads(self.log.read_text().strip().splitlines()[-1]) if self.log.exists() else []

    @staticmethod
    def library(name, version, licenses=None, violations=None):
        package = {"package": {"name": name, "version": version, "ecosystem": "crates.io"}}
        if licenses is not None:
            package["licenses"] = licenses
        if violations is not None:
            package["license_violations"] = violations
        return package

    def test_no_lock_file_is_green(self):
        self.commit({"README.md": "hello\n"})
        done = self.play({})
        self.assertEqual(done.returncode, 0, done.stdout.decode())
        self.assertIn("no lock file, so no library", done.stdout.decode())
        self.assertFalse(self.log.exists())

    def test_a_licence_that_is_not_on_the_list(self):
        self.commit({"crates/Cargo.lock": ""})
        done = self.play({"packages": [self.library("strange", "0.2.3", ["GPL-3.0-only"], ["GPL-3.0-only"])]})
        out = done.stdout.decode()
        self.assertEqual(done.returncode, 1, out)
        self.assertIn("RED: crates/Cargo.lock: strange 0.2.3 has the licence GPL-3.0-only, and that is not on the list", out)

    def test_nobody_knows_the_licence(self):
        self.commit({"Cargo.lock": ""})
        plan = {"packages": [self.library("mystery", "1.0.0", [], []), self.library("unknown", "2.0.0", ["UNKNOWN"], ["UNKNOWN"])]}
        done = self.play(plan)
        out = done.stdout.decode()
        self.assertEqual(done.returncode, 1, out)
        self.assertIn("nobody knows the licence of mystery 1.0.0", out)
        self.assertIn("nobody knows the licence of unknown 2.0.0", out)
        self.assertLess(out.index("nobody knows the licence of unknown 2.0.0"), out.index("has the licence UNKNOWN"))

    def test_a_lock_file_that_was_not_looked_at(self):
        self.commit({"Cargo.lock": ""})
        done = self.play({"scanned": False, "packages": []})
        self.assertEqual(done.returncode, 1, done.stdout.decode())
        self.assertIn("RED: osv-scanner did not look at Cargo.lock", done.stdout.decode())

    def test_swift_is_red_unless_an_entry_names_it(self):
        self.commit({"Package.resolved": '{"pins": []}\n'})
        done = self.play({})
        self.assertEqual(done.returncode, 1, done.stdout.decode())
        self.assertIn("RED: Package.resolved: osv-scanner knows no licences for Swift", done.stdout.decode())
        self.assertFalse(self.log.exists())
        self.commit({".github/licences.toml": SWIFT_ENTRY})
        self.assertEqual(self.play({}).returncode, 0)

    def test_an_entry_that_excuses(self):
        self.commit({"crates/Cargo.lock": "", ".github/licences.toml": STRANGE_ENTRY})
        done = self.play({"packages": [self.library("strange", "0.2.3", ["GPL-3.0-only"], ["GPL-3.0-only"])]})
        out = done.stdout.decode()
        self.assertEqual(done.returncode, 0, out)
        self.assertNotIn("RED", out)
        self.assertIn("crates/Cargo.lock: 1 libraries, GPL-3.0-only 1", out)

    def test_a_list_that_anybody_could_change(self):
        for protected in None, "files = []\n", 'files = ["Cargo.lock"]\n':
            with self.subTest(protected=protected):
                self.commit({"crates/Cargo.lock": "", ".github/licences.toml": STRANGE_ENTRY, ".github/protected.toml": protected or ""})
                if protected is None:
                    (self.repo / ".github/protected.toml").unlink()
                done = self.play({"packages": [self.library("strange", "0.2.3", ["GPL-3.0-only"], ["GPL-3.0-only"])]})
                out = done.stdout.decode()
                self.assertEqual(done.returncode, 1, out)
                self.assertIn("so that nobody excuses himself", out)
                self.assertFalse(self.log.exists())

    def test_a_list_with_another_form(self):
        for text in (
            "library = [",
            "[[other]]\nlock = 'x'\n",
            STRANGE_ENTRY.replace("reason", "because"),
            STRANGE_ENTRY.replace("the test has looked at it", " "),
        ):
            with self.subTest(text=text):
                self.commit({"crates/Cargo.lock": "", ".github/licences.toml": text})
                self.assertEqual(self.play({}).returncode, 1)
                self.assertFalse(self.log.exists())

    def test_an_entry_without_any_lock_file(self):
        self.commit({".github/licences.toml": STRANGE_ENTRY})
        done = self.play({})
        self.assertEqual(done.returncode, 1)
        self.assertIn("is not needed any more. Delete it", done.stdout.decode())

    def test_an_entry_for_another_library(self):
        """Its name, its lock file and its licence have to be the same."""
        for old, new in ("strange", "other"), ("crates/Cargo.lock", "Cargo.lock"), ("GPL-3.0-only", "AGPL-3.0-only"):
            with self.subTest(new=new):
                self.commit({"crates/Cargo.lock": "", ".github/licences.toml": STRANGE_ENTRY.replace(old, new)})
                done = self.play({"packages": [self.library("strange", "0.2.3", ["GPL-3.0-only"], ["GPL-3.0-only"])]})
                out = done.stdout.decode()
                self.assertEqual(done.returncode, 1, out)
                self.assertIn("has the licence GPL-3.0-only", out)
                self.assertIn("is not needed any more. Delete it", out)

    def test_an_entry_that_nothing_needs(self):
        self.commit({"crates/Cargo.lock": "", ".github/licences.toml": STRANGE_ENTRY})
        done = self.play({"packages": [self.library("fine", "1.0.0", ["MIT"])]})
        out = done.stdout.decode()
        self.assertEqual(done.returncode, 1, out)
        self.assertIn("is not needed any more. Delete it", out)
        self.assertNotIn("has the licence", out)

    def test_a_wrong_checksum_never_starts(self):
        self.commit({"Cargo.lock": ""})
        done = self.play({"packages": []}, digest="0" * 64)
        self.assertEqual(done.returncode, 1, done.stdout.decode())
        self.assertIn("does not start", done.stdout.decode())
        self.assertFalse(self.log.exists())

    def test_an_answer_that_is_no_json(self):
        self.commit({"Cargo.lock": ""})
        done = self.play({"raw": "this is not JSON"})
        self.assertEqual(done.returncode, 1, done.stdout.decode())
        self.assertIn("did not answer with JSON", done.stdout.decode())

    def test_an_end_that_is_neither_0_nor_1(self):
        self.commit({"Cargo.lock": ""})
        done = self.play({"code": 3, "raw": "first line\nthe last line"})
        self.assertEqual(done.returncode, 1, done.stdout.decode())
        self.assertIn("ended with 3", done.stdout.decode())
        self.assertIn("the last line", done.stdout.decode())

    def test_the_words_and_the_copies(self):
        self.commit({"a/Cargo.lock": "", "b/Cargo.lock": ""})
        done = self.play({"packages": [self.library("fine", "1.0.0", ["MIT"])]})
        out = done.stdout.decode()
        self.assertEqual(done.returncode, 0, out)
        words = self.words()
        self.assertEqual(words[0:3], ["scan", "source", "--all-packages"])
        self.assertIn("--allow-no-lockfiles", words)
        self.assertIn(LICENCES_WORD, words)
        self.assertIn("--format=json", words)
        self.assertIn("--verbosity=info", words)
        lockfiles = [w for w in words if w.startswith("--lockfile=")]
        self.assertEqual(len(lockfiles), 2)
        self.assertNotEqual(lockfiles[0], lockfiles[1])
        self.assertTrue(all(w.endswith("/Cargo.lock") for w in lockfiles))
        self.assertIn("a/Cargo.lock: 1 libraries, MIT 1", out)
        self.assertIn("b/Cargo.lock: 1 libraries, MIT 1", out)

    def test_a_lock_file_with_nothing_else(self):
        self.commit({"Cargo.lock": ""})
        done = self.play({"results": False, "packages": []})
        self.assertEqual(done.returncode, 0, done.stdout.decode())
        self.assertIn("Cargo.lock: 0 libraries", done.stdout.decode())

    def test_which_files_are_lock_files(self):
        self.commit(
            {
                "requirements.txt": "",
                "old/requirements-dev.txt": "",
                "uv.lock": "",
                "x/npm-shrinkwrap.json": "",
                "go.mod": "",
                "not-a-lock.txt": "",
                "Cargo.lock.bak": "",
            }
        )
        done = self.play({"packages": []})
        out = done.stdout.decode()
        self.assertEqual(done.returncode, 0, out)
        for lock in ["go.mod", "old/requirements-dev.txt", "requirements.txt", "uv.lock", "x/npm-shrinkwrap.json"]:
            self.assertIn(f"{lock}: 0 libraries", out)
        self.assertNotIn("not-a-lock.txt", out)
        self.assertNotIn("Cargo.lock.bak", out)


if __name__ == "__main__":
    unittest.main()
