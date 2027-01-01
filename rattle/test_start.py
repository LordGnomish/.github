"""rattle.py: how it is started, what it hands over, and the action. Nothing is proved here, and nothing is fetched."""
import contextlib
import io
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import rattle

HERE = Path(__file__).resolve().parent


class TheStart(unittest.TestCase):
    def setUp(self):
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.place = Path(place.name)
        (self.place / "repository").mkdir()
        self.enterContext(contextlib.chdir(self.place / "repository"))
        self.git("init", "--quiet")
        self.head = self.commit("one")

    def git(self, *words):
        who = ["-c", "user.name=a", "-c", "user.email=a@example.com"]
        return rattle.run_program(["git", *who, *words], check=True, capture_output=True, text=True, timeout=60).stdout.strip()

    def commit(self, text):
        Path("a").write_text(text, encoding="utf-8")
        self.git("add", "a")
        self.git("commit", "--quiet", "--message", text)
        return self.git("rev-parse", "HEAD")

    def start(self, *words):
        done = subprocess.run([sys.executable, "-I", "-B", HERE / "rattle.py", *words], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 1)
        return done.stdout, done.stderr

    def test_it_looks_at_the_folder_where_it_is_started(self):
        found = runpy.run_path(str(HERE / "rattle.py"))
        self.assertEqual([found[name] for name in ("HERE", "ROOT", "RATTLE")], [HERE, self.place / "repository", self.place / "rattle"])

    def test_with_another_number_of_words_it_says_how_it_is_started(self):
        for words in (["one"], ["one", "two"], ["one", "two", "three", "four"]):
            with self.subTest(words=words):
                self.assertEqual(self.start(*words), ("", f"{rattle.__doc__}\n"))

    def test_with_three_words_it_takes_what_is_there(self):
        Path("../release").write_text("another one", encoding="utf-8")
        said, red = self.start("../release", "../bazel", "../new")
        self.assertEqual((said, red), (f"commit {self.head}\n", "red: this is another release of the compiler\n"))
        self.assertRegex(self.start("../release", "../bazel", ".")[1], "^red: FOLDER has to be a new one, .*\n$")

    def test_what_is_not_in_the_commit(self):
        self.assertEqual(rattle.commit_in(Path.cwd()), self.head)
        Path("a").write_text("two", encoding="utf-8")
        Path("b").write_text("", encoding="utf-8")
        self.assertEqual(rattle.commit_in(Path.cwd()), f"{self.head}\n M a\n?? b")
        said, red = self.start("../release", "../bazel", "../new")
        self.assertEqual((said, red), (f"commit {self.head}\n", "red: something here is not as in this commit\n     M a\n    ?? b\n"))

    def test_what_git_replace_has_put_there(self):
        second = self.commit("two")
        self.git("replace", second, self.head)
        Path("a").write_text("one", encoding="utf-8")
        self.git("add", "a")  # so here lies the first commit, and git says that it is the second one
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(rattle.commit_in(Path.cwd()), f"{second}\nM  a")

    def test_without_a_word_it_fetches_both_files_and_looks_at_them(self):
        real = subprocess.run

        def started(command, *, env, **options):
            self.assertEqual(list(env), ["PATH"])
            if command[0] != "curl":
                return real(command, env=env, **options)
            self.assertEqual(command[command.index("--proto") + 1], "=https")
            Path(command[command.index("--output") + 1]).write_text(command[-1], encoding="utf-8")

        with mock.patch("subprocess.run", started), mock.patch("sys.argv", ["rattle.py"]), mock.patch.object(rattle, "ROOT", Path.cwd()):
            self.assertEqual(rattle.fetch(), [self.place / name for name in ("release", "bazel", "proved")])
            with self.assertRaisesRegex(SystemExit, "^red: this is another release"), contextlib.redirect_stdout(io.StringIO()) as said:
                runpy.run_path(str(HERE / "rattle.py"), run_name="__main__")
        self.assertEqual(said.getvalue(), f"commit {self.head}\n")
        for name, address in rattle.ADDRESSES.items():
            self.assertEqual((self.place / name).read_text(encoding="utf-8"), address)
        self.assertEqual((self.place / "bazel").stat().st_mode & 0o777, 0o700)

    def test_a_file_that_cannot_be_fetched_ends_everything(self):
        (self.place / "curl").write_text("#!/bin/sh\nexit 22\n", encoding="utf-8")
        (self.place / "curl").chmod(0o700)
        with mock.patch.dict(os.environ, {"PATH": str(self.place)}), self.assertRaises(subprocess.CalledProcessError):
            rattle.fetch()

    def test_no_token_and_no_setting_goes_to_another_program(self):
        with mock.patch.dict(os.environ, {"GH_TOKEN": "invented", "BAZELRC": "invented"}):
            done = rattle.run_program(["env"], timeout=60, capture_output=True, text=True)
        self.assertEqual(done.stdout, f"PATH={os.environ['PATH']}\n")

    def test_every_program_has_a_time_limit(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            rattle.run_program(["sleep", "60"], timeout=0.1)


class TheAction(unittest.TestCase):
    def test_action_yml(self):
        text = (HERE / "action.yml").read_text(encoding="utf-8")
        self.assertIn(f"        ref: {rattle.RIGHT['Rattle']}\n        path: .rattle/rattle\n", text)
        self.assertIn('      run: python3 -I "$GITHUB_ACTION_PATH/rattle.py"\n      working-directory: .rattle/repository\n', text)
        self.assertEqual(len(re.findall(r"uses:", text)), 2)
        self.assertEqual(len(re.findall(r" uses: actions/checkout@[0-9a-f]{40} # v\S+\n", text)), 2)
        self.assertEqual(text.count("\n        persist-credentials: false\n"), 2)


if __name__ == "__main__":
    unittest.main()
