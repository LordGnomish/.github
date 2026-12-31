"""rattle.py: how it is started, what it hands over, and the action. Nothing is proved here, and nothing is fetched."""
import contextlib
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

    def start(self, *words):
        done = subprocess.run([sys.executable, "-I", "-B", HERE / "rattle.py", *words], capture_output=True, text=True, check=False)
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        return done.stderr

    def test_it_looks_at_the_folder_where_it_is_started(self):
        found = runpy.run_path(str(HERE / "rattle.py"))
        self.assertEqual([found[name] for name in ("HERE", "ROOT", "RATTLE")], [HERE, self.place / "repository", self.place / "rattle"])

    def test_with_another_number_of_words_it_says_how_it_is_started(self):
        for words in (["one"], ["one", "two"], ["one", "two", "three", "four"]):
            with self.subTest(words=words):
                self.assertEqual(self.start(*words), f"{rattle.__doc__}\n")

    def test_with_three_words_it_takes_what_is_there(self):
        Path("release").write_text("another one", encoding="utf-8")
        self.assertEqual(self.start("release", "bazel", "new"), "red: this is another release of the compiler\n")
        self.assertRegex(self.start("release", "bazel", "."), "^red: FOLDER has to be a new one, .*\n$")

    def test_without_a_word_it_fetches_both_files_and_looks_at_them(self):
        def curl(command, *, env, **_):
            self.assertEqual((command[0], list(env)), ("curl", ["PATH"]))
            self.assertEqual(command[command.index("--proto") + 1], "=https")
            Path(command[command.index("--output") + 1]).write_text(command[-1], encoding="utf-8")

        with mock.patch("subprocess.run", curl), mock.patch("sys.argv", ["rattle.py"]), mock.patch.object(rattle, "ROOT", Path.cwd()):
            self.assertEqual(rattle.fetch(), [self.place / name for name in ("release", "bazel", "proved")])
            with self.assertRaisesRegex(SystemExit, "^red: this is another release of the compiler$"):
                runpy.run_path(str(HERE / "rattle.py"), run_name="__main__")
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
