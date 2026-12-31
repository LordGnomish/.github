"""A trial with the real Rattle and the real Bazel, on a machine of GitHub. It never comes into main."""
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


def note(*words):
    """Into the log of the job, because the output of a test that is good is thrown away."""
    with open(f"/proc/{os.getppid()}/fd/1", "w", encoding="utf-8") as log:
        for line in " ".join(map(str, words)).splitlines():
            print(f"PLANT real {int(time.time() - BEGAN):5} s | {line}", file=log, flush=True)


def git(*words, cwd):
    subprocess.run(["git", *words], cwd=cwd, check=True, capture_output=True, text=True)


BUILD = '''load("@rattle//bazel:rules.bzl", "rattle_library", "rattle_test")

rattle_library(name = "hue_lamp", srcs = ["src/hue_lamp.rt", "src/tests.rs", "src/words.json"], root = "src/hue_lamp.rt")

rattle_test(name = "hue_lamp_test", size = "small", crate = ":hue_lamp")
'''
AGAIN = f'''
import sys
sys.path.append({str(HERE)!r})
import rattle
real = rattle.red_if
rattle.red_if = lambda wrong, reason: None if reason.startswith("FOLDER has") else real(wrong, reason)
rattle.prove(*(rattle.ROOT.parent / name for name in ("release", "bazel", "proved")))
'''


class Real(unittest.TestCase):
    def test_all(self):
        self.place = Path(tempfile.mkdtemp())
        (self.place / "rattle").mkdir()
        git("init", "-q", cwd=self.place / "rattle")
        git("fetch", "-q", "--depth=1", "https://github.com/anthropics/rattle", RATTLE, cwd=self.place / "rattle")
        git("checkout", "-q", "FETCH_HEAD", cwd=self.place / "rattle")
        self.home = self.place / "repository"
        example = (HERE / "example.rt").read_text(encoding="utf-8")
        self.files = {
            "MODULE.bazel": (HERE / "MODULE.bazel").read_text(encoding="utf-8").replace("NAME", "a_home"),
            "MODULE.bazel.lock": (HERE / "MODULE.bazel.lock").read_text(encoding="utf-8"),
            "BUILD.bazel": BUILD,
            "proofs/Lib.antt": "from RattleGenerated.Prelude use ThisTarget\nmod proofs ⦃this_target : ThisTarget⦄ where\n\n"
                               "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n",
            "src/hue_lamp.rt": example.replace('#![targets("x86_64-linux")]\n', '#![targets("x86_64-linux")]\n\n#[cfg(test)]\nmod tests;\n'),
            "src/tests.rs": "use super::*;\n\n#[test]\nfn hue_out_of_another_file() {\n    assert!(usable_hue_observation(true, true, true));\n}\n",
            "src/words.json": "{}\n",
            "door/BUILD.bazel": 'load("@rattle//bazel:rules.bzl", "rattle_binary")\n\nrattle_binary(name = "door")\n',
            "door/src/main.rt": "fn main() {}\n",
            "bazel-testlogs/hue_lamp_test/test.log": "ok      hue_lamp::nobody_reads_this\n",
            "tests/native.tests": (HERE / "example.tests").read_text(encoding="utf-8")
                                  + "src/tests.rs has 0 ensures, 0 requires, 0 #[total]\nsrc/tests.rs tests hue_out_of_another_file\n"
                                  + "src/words.json has 0 ensures, 0 requires, 0 #[total]\ndoor/src/main.rt has 0 ensures, 0 requires, 0 #[total]\n",
        }
        self.write(self.home, self.files)
        note("python", sys.version.split()[0], "the machine gives GH_TOKEN:", "GH_TOKEN" in os.environ)
        done = subprocess.run([sys.executable, "-I", HERE / "rattle.py"], cwd=self.home, capture_output=True, text=True)
        note("GREEN RUN ended with", done.returncode)
        note(done.stderr[-1500:])
        note(done.stdout[-2500:])
        self.assertEqual(done.returncode, 0)
        self.assertIn("green: all crates are proved, 6 tests ran, and the prover refused 23 planted mistakes\n", done.stdout)
        note("bazel-testlogs is a link:", (self.home / "bazel-testlogs").is_symlink(), sorted(it.name for it in self.home.iterdir()))
        note("left in the home of the machine:", [str(it) for it in Path.home().glob(".cache/bazel/*/*")])
        note("the same once more:", subprocess.run([sys.executable, "-I", HERE / "rattle.py"], cwd=self.home, capture_output=True, text=True).stderr)

        listed = self.files["tests/native.tests"]
        lamp = self.files["src/hue_lamp.rt"]
        wrong = {
            "a file that nobody compiles": ({
                "BUILD.bazel": BUILD.replace('"src/words.json"', '"src/words.json", "src/more.rt"'), "src/more.rt": "fn more() {}\n",
                "tests/native.tests": listed + "src/more.rt has 0 ensures, 0 requires, 0 #[total]\n"},
                "red: nobody compiles src/more.rt, although it stands in //:hue_lamp.tests.dev\n"),
            "no target of tests": ({
                "BUILD.bazel": BUILD.partition("rattle_test(")[0] + 'rattle_test(name = "door_test", size = "small", crate = "//door")\n'},
                "red: "),
            "all tests are passed over": ({
                "src/hue_lamp.rt": lamp.replace("#[test]\n", "#[test]\n#[ignore]\n"),
                "src/tests.rs": self.files["src/tests.rs"].replace("#[test]\n", "#[test]\n#[ignore]\n")},
                "red: no test of these libraries ran\n    //:hue_lamp\n"),
            "a name with a dot": ({
                "BUILD.bazel": BUILD.replace('name = "hue_lamp"', 'name = "hue_lamp.a"').replace('":hue_lamp"', '":hue_lamp.a"')},
                "red: the name of their crate has a dot, so nobody can see whether these files are compiled\n"
                "    src/hue_lamp.rt\n    src/tests.rs\n"),
            "a mistake that is none": ({
                "tests/native.tests": listed.replace('refuses "return connected"', 'refuses "return true && transport_valid && connected"')},
                "red: the prover does not refuse this mistake because of this contract\n"),
            "a contract that does not hold": ({
                "src/hue_lamp.rt": lamp.replace("<= 10000;", "<= 10001;"),
                "tests/native.tests": listed.replace('"<= 10001;" for "<= 10000;"', '"<= 10002;" for "<= 10001;"')
                                            .replace('"< 10000;" for "<= 10000;"', '"< 10001;" for "<= 10001;"')},
                "red: bazel test failed"),
        }
        for number, (name, (files, reason)) in enumerate(wrong.items()):
            with self.subTest(name=name):
                place = self.place / f"wrong{number}"
                self.write(place, self.files | files)
                done = self.again(place)
                note(name, "ended with", done.returncode, "\n" + done.stderr[-700:])
                self.assertEqual(done.returncode, 1)
                self.assertIn(reason, done.stderr)

        with self.subTest(name="cave-smart-home"):
            git("clone", "-q", "--depth=1", "https://github.com/LordGnomish/cave-smart-home", "cave", cwd=self.place)
            cave = self.place / "cave"
            done = self.again(cave)
            note("cave-smart-home as it is ended with", done.returncode, "\n" + done.stderr[-700:])
            for file in ("src/hue_observation.rt", "src/reconciler.rt"):
                (cave / file).unlink()
            path = cave / "tests/native.tests"
            path.write_text("".join(line for line in path.read_text(encoding="utf-8").splitlines(True) if " is not proved" not in line), encoding="utf-8")
            done = self.again(cave)
            note("cave-smart-home without the two files ended with", done.returncode, "\n" + done.stderr[-700:] + "\n" + done.stdout[-300:])
            self.assertEqual(done.returncode, 0)

    def write(self, place, files):
        for file, text in files.items():
            (place / file).parent.mkdir(parents=True, exist_ok=True)
            (place / file).write_text(text, encoding="utf-8")

    def again(self, place):
        """The same without the long proof of Rattle's own library: FOLDER is the one of the first run, and this is the only thing that is passed over."""
        return subprocess.run([sys.executable, "-I", "-B", "-c", AGAIN], cwd=place, capture_output=True, text=True)
