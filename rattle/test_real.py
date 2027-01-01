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
WHO = ["-c", "user.name=a", "-c", "user.email=a@example.com"]


def note(*words):
    """Into the log of the job, because the output of a test that is good is thrown away."""
    with open(f"/proc/{os.getppid()}/fd/1", "w", encoding="utf-8") as log:
        for line in " ".join(map(str, words)).splitlines():
            print(f"PLANT real {int(time.time() - BEGAN):5} s | {line[:260]}", file=log, flush=True)


def git(*words, cwd):
    return subprocess.run(["git", *WHO, *words], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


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
LAST = ".rs files in no crate, so nobody looks at them here: "


class Real(unittest.TestCase):
    def test_all(self):
        self.place = Path(tempfile.mkdtemp())
        (self.place / "rattle").mkdir()
        git("init", "-q", cwd=self.place / "rattle")
        git("fetch", "-q", "--depth=1", "https://github.com/anthropics/rattle", RATTLE, cwd=self.place / "rattle")
        git("checkout", "-q", "FETCH_HEAD", cwd=self.place / "rattle")
        home = self.place / "repository"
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
            "web/main.rs": "fn main() {}\n",
            "door/BUILD.bazel": 'load("@rattle//bazel:rules.bzl", "rattle_binary")\n\nrattle_binary(name = "door")\n',
            "door/src/main.rt": "fn main() {}\n",
            "bazel-testlogs/hue_lamp_test/test.log": "ok      hue_lamp::nobody_reads_this\n",
            "tests/native.tests": (HERE / "example.tests").read_text(encoding="utf-8")
                                  + "src/tests.rs has 0 ensures, 0 requires, 0 #[total]\nsrc/tests.rs tests hue_out_of_another_file\n"
                                  + "src/words.json has 0 ensures, 0 requires, 0 #[total]\ndoor/src/main.rt has 0 ensures, 0 requires, 0 #[total]\n",
        }
        head = self.commit(home, self.files)
        note("python", sys.version.split()[0], "commit", head)
        done = subprocess.run([sys.executable, "-I", HERE / "rattle.py"], cwd=home, capture_output=True, text=True)
        said = done.stdout.splitlines() or [""]
        note("GREEN RUN ended with", done.returncode, "\nfirst:", said[0], "\nlast:", "\n".join(said[-3:]), "\n" + done.stderr[-500:])
        for log in (self.place / "proved").glob("base/execroot/*/bazel-out/*/testlogs/*/test.log"):
            note("THE LOG", log.parent.name, "\n" + repr(log.read_text(encoding="utf-8")[-200:]))
        self.assertEqual((done.returncode, said[0], said[-1]), (0, f"commit {head}", LAST + "1, the first one is web/main.rs"))
        self.assertEqual(said[-2], "green: all crates are proved, 6 tests ran, and the prover refused 23 planted mistakes")

        listed, lamp = self.files["tests/native.tests"], self.files["src/hue_lamp.rt"]
        wrong = {
            "a file that nobody compiles": ({
                "BUILD.bazel": BUILD.replace('"src/words.json"', '"src/words.json", "src/more.rt"'), "src/more.rt": "fn more() {}\n",
                "tests/native.tests": listed + "src/more.rt has 0 ensures, 0 requires, 0 #[total]\n"},
                "red: nobody compiles src/more.rt, although it stands in //:hue_lamp.tests.dev\n"),
            "a library without a target of tests": ({
                "BUILD.bazel": BUILD + '\nrattle_library(name = "rooms", srcs = ["src/rooms.rt"], root = "src/rooms.rt")\n',
                "src/rooms.rt": '#![targets("x86_64-linux")]\n\npub fn rooms() -> u8 {\n    return 2;\n}\n',
                "tests/native.tests": listed + "src/rooms.rt has 0 ensures, 0 requires, 0 #[total]\n"},
                "red: no test of these libraries ran\n    //:rooms\n"),
            "all tests are passed over": ({
                "src/hue_lamp.rt": lamp.replace("#[test]\n", "#[test]\n#[ignore]\n"),
                "src/tests.rs": self.files["src/tests.rs"].replace("#[test]\n", "#[test]\n#[ignore]\n")},
                "red: no test of these libraries ran\n    //:hue_lamp\n"),
            "one test is passed over": ({"src/tests.rs": self.files["src/tests.rs"].replace("#[test]\n", "#[test]\n#[ignore]\n")},
                "red: tests/native.tests and the run are not the same\n    only in tests/native.tests: src/tests.rs tests hue_out_of_another_file\n"),
            "a name with a dot": ({
                "BUILD.bazel": BUILD.replace('name = "hue_lamp"', 'name = "hue_lamp.a"').replace('":hue_lamp"', '":hue_lamp.a"')},
                "red: the name of their crate has a dot, so nobody can see whether these files are compiled\n"
                "    src/hue_lamp.rt\n    src/tests.rs\n"),
            "a mistake that is none": ({
                "tests/native.tests": listed.replace('refuses "return connected"', 'refuses "return true && transport_valid && connected"')},
                "red: the prover does not refuse this mistake because of this contract\n"),
            "a contract behind a text with two strokes": ({
                "src/hue_lamp.rt": lamp + 'pub const A: &str = "https://example.com"; pub fn more() -> u8 ensures never_more { result ≤ 1 } { return 1; }\n'},
                "only in the sources: src/hue_lamp.rt needs a mistake because of never_more in more\n"),
        }
        for number, (name, (files, reason)) in enumerate(wrong.items()):
            with self.subTest(name=name):
                place = self.place / f"wrong{number}"
                self.commit(place, self.files | files)
                self.red(name, place, reason)
        with self.subTest(name="something that is not in the commit"):
            (home / "src/new.rs").write_text("", encoding="utf-8")
            self.red("something that is not in the commit", home, "red: something here is not as in this commit\n")
            (home / "src/new.rs").unlink()
        with self.subTest(name="a link"):
            place = self.place / "link"
            self.commit(place, self.files | {"papers/tests.txt": self.files["src/tests.rs"]})
            (place / "src/tests.rs").unlink()
            (place / "src/tests.rs").symlink_to("../papers/tests.txt")
            git("commit", "-q", "-a", "-m", "a link", cwd=place)
            self.red("a link", place, "red: these files of a crate are links, so this commit does not say what is in them\n    src/tests.rs\n")

        with self.subTest(name="cave-smart-home"):
            git("clone", "-q", "--depth=1", "https://github.com/LordGnomish/cave-smart-home", "cave", cwd=self.place)
            cave = self.place / "cave"
            self.red("cave-smart-home as it is", cave, "red: these files are in no crate, so nobody proves them\n    src/hue_observation.rt\n    src/reconciler.rt\n")
            for file in ("src/hue_observation.rt", "src/reconciler.rt"):
                (cave / file).unlink()
            path = cave / "tests/native.tests"
            path.write_text("".join(line for line in path.read_text(encoding="utf-8").splitlines(True) if " is not proved" not in line), encoding="utf-8")
            git("commit", "-q", "-a", "-m", "two files go", cwd=cave)
            done = self.again(cave)
            said = done.stdout.splitlines() or [""]
            note("cave-smart-home without the two files ended with", done.returncode, "\nfirst:", said[0], "\nlast:", "\n".join(said[-2:]), "\n" + done.stderr[-500:])
            self.assertEqual(done.returncode, 0)

    def commit(self, place, files):
        for file, text in files.items():
            (place / file).parent.mkdir(parents=True, exist_ok=True)
            (place / file).write_text(text, encoding="utf-8")
        git("init", "-q", cwd=place)
        git("add", "--force", "--all", cwd=place)
        git("commit", "-q", "-m", "all", cwd=place)
        return git("rev-parse", "HEAD", cwd=place)

    def red(self, name, place, reason):
        done = self.again(place)
        note(name, "ended with", done.returncode, "\n" + done.stderr[done.stderr.rfind("red: "):][:900])
        self.assertEqual(done.returncode, 1)
        self.assertIn(reason, done.stderr)

    def again(self, place):
        """The same without the long proof of Rattle's own library: FOLDER is the one of the first run, and this is the only thing that is passed over."""
        return subprocess.run([sys.executable, "-I", "-B", "-c", AGAIN], cwd=place, capture_output=True, text=True)
