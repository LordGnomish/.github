"""Is tests_stay.py red when a change loses a test, and only then? Each test makes a small repository with a base and a change."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Nothing of this computer comes in: no setting of git, and no pull request that these tests run for.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
# A new git tidies up later, on its own, and then the folder is not there any more.
ENVIRONMENT |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false"}
LIST = ".github/tests-gone.toml"


def rust(*names, mark=""):
    """A file in Rust with these tests. The mark stands before each of them, for example "#[ignore]"."""
    return "".join(f"#[test]\n{mark}\nfn {name}() {{}}\n\n" for name in names)


def python(*names, first="pass"):
    """A file in Python with these tests, as methods of the class Case. first is the first line of each of them."""
    methods = "".join(f"\n    def {name}(self):\n        {first}\n" for name in names)
    return f"import unittest\n\n\nclass Case(unittest.TestCase):\n    number = 1\n{methods}"


def entry(table, file, *tests, reason="It is not needed any more."):
    """One entry of the list, for example entry("gone", "a.rs", "one", "two")."""
    return f'[[{table}]]\nfile = "{file}"\ntests = {list(tests)}\nreason = "{reason}"\n\n'


class Repository(unittest.TestCase):
    def setUp(self):
        self.begin()

    def begin(self):
        """A new and empty repository. A test with many cases calls it for each of them."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q", "-b", "main")

    def git(self, *words):
        return subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        """A dict of names and texts in a new commit. None takes a file away, and a Path makes a link."""
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)
            if isinstance(text, Path):
                path.symlink_to(text)
            elif text is not None:
                path.write_text(text)
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def compare(self, base, change):
        """These files on main, and then this change, put together with it as GitHub does it. Gives back what start gives back.

        Called once more in the same repository, it goes on from what lies there."""
        self.commit(base)
        self.git("switch", "-q", "-c", "change")
        self.commit(change)
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-ff", "--no-edit", "change")
        self.git("branch", "-q", "-D", "change")
        return self.start()

    def start(self, **more):
        """Starts the check on what lies here. Gives back three things: how it ends, the sorted red sentences without "RED: ", and the
        sorted other lines without the first one. more changes the environment, for example GITHUB_REF="refs/heads/main"."""
        here = self.git("rev-parse", "HEAD")
        environment = ENVIRONMENT | {"GITHUB_REF": "refs/pull/7/merge", "GITHUB_SHA": here} | more
        command = [sys.executable, "-I", HERE / "tests_stay.py"]
        done = subprocess.run(command, cwd=self.repo, env=environment, capture_output=True, text=True, timeout=60, check=False)
        self.assertNotIn("Traceback", done.stderr)
        first, *lines = done.stdout.splitlines()
        parents = self.git("rev-parse", "HEAD^@").split()
        self.assertEqual(first, f"Looked at: commit {here}, parents {' and '.join(parents) or 'none'}")
        red = sorted(line.removeprefix("RED: ") for line in lines if line.startswith("RED: "))
        return done.returncode, red, sorted(line for line in lines if not line.startswith("RED: "))


class TheTests(Repository):
    def check(self, base, change, red, notes=()):
        """One change: exactly these red sentences, exactly these other ones before the numbers, and a 1 at the end when one is red."""
        code, got_red, got_notes = self.compare(base, change)
        others = [line for line in got_notes if not line.startswith("In the files that have changed: ")]
        self.assertEqual((code, got_red, others), (1 if red else 0, red, sorted(notes)))

    def test_gone(self):
        both = python("test_one", "test_two")
        cases = [
            ({"a.rs": rust("one", "two")}, {"a.rs": rust("two")}, ["a.rs: the test 'one' is gone"]),
            ({"a.rs": rust("one", "two")}, {"a.rs": None}, ["a.rs: the test 'one' is gone", "a.rs: the test 'two' is gone"]),
            ({"test_a.py": both}, {"test_a.py": python("test_two")}, ["test_a.py: the test 'Case.test_one' is gone"]),
            ({"a.rs": rust("one")}, {"a.rs": rust("two")}, ["a.rs: the test 'one' is gone"]),
            ({"a.rs": rust("one", "one")}, {"a.rs": rust("one")}, ["a.rs: the test 'one' is gone"]),
            ({"a.rs": rust("one"), "b.rs": rust("one")}, {"a.rs": None, "b.rs": rust("one")}, ["a.rs: the test 'one' is gone"]),
            ({"a.rs": rust("one"), "b.rs": rust("one")}, {"a.rs": None, "b.rs": rust("one", "two")}, ["a.rs: the test 'one' is gone"]),
            ({"a.rs": rust("one")}, {"a.rs": None, "b.ts": 'test("one", () => {});'}, ["a.rs: the test 'one' is gone"]),
        ]
        for base, change, red in cases:
            with self.subTest(change=change):
                self.begin()
                self.check(base, change, red)

    def test_nothing_is_lost(self):
        code, red, notes = self.compare({"a.rs": rust("one")}, {"a.rs": rust("one", "two"), "b.txt": "new"})
        self.assertEqual((code, red, notes), (0, [], ["In the files that have changed: 1 tests before, 2 now"]))
        self.begin()
        code, red, notes = self.compare({}, {"d.txt": "x"})
        self.assertEqual((code, red, notes), (0, [], ["In the files that have changed: 0 tests before, 0 now"]))

    def test_moved(self):
        self.check({"a.rs": rust("one")}, {"a.rs": None, "b/c.rs": rust("one")}, [], ["the test 'one' has moved from a.rs to b/c.rs"])
        self.begin()
        base = {"a.rs": rust("one"), "b.rs": rust("one")}
        change = {"a.rs": None, "b.rs": None, "c.rs": rust("one")}
        self.check(base, change, ["b.rs: the test 'one' is gone"], ["the test 'one' has moved from a.rs to c.rs"])
        self.begin()
        change = {"test_c.rs": None, "b.rs": rust("one"), "a.rs": rust("one")}
        self.check({"test_c.rs": rust("one")}, change, [], ["the test 'one' has moved from test_c.rs to a.rs"])
        self.begin()
        self.check({"x/test_a.py": python("test_one")}, {"x/test_a.py": None, "tests/a.py": python("test_one")},
                   ["x/test_a.py: the test 'Case.test_one' is gone"])
        for old, new in ("a.py", "test_b.py"), ("a.py", "b.py"), ("test_a.py", "x/test_b.py"):
            with self.subTest(old=old, new=new):
                self.begin()
                self.check({old: python("test_one")}, {old: None, new: python("test_one")}, [],
                           [f"the test 'Case.test_one' has moved from {old} to {new}"])

    def test_skipped(self):
        self.check({"a.rs": rust("one")}, {"a.rs": rust("one", mark="#[ignore]")},
                   ["a.rs: the test 'one' is skipped now, and it was not before"])
        self.begin()
        change = {"test_a.py": python("test_one", first="self.skipTest('x')")}
        self.check({"test_a.py": python("test_one")}, change,
                   ["test_a.py: the test 'Case.test_one' is skipped now, and it was not before"])
        self.begin()
        self.check({"a.rs": rust("one")}, {"a.rs": None, "b.rs": rust("one", mark="#[ignore]")},
                   ["b.rs: the test 'one' is skipped now, and it was not before"],
                   ["the test 'one' has moved from a.rs to b.rs"])
        self.begin()
        self.check({"a.rs": rust("one", mark="#[ignore]")}, {"a.rs": rust("one", "two", mark="#[ignore]")}, [])
        self.begin()
        self.check({"a.rs": rust("one", mark="#[ignore]")}, {"a.rs": None, "b.rs": rust("one", mark="#[ignore]")}, [],
                   ["the test 'one' has moved from a.rs to b.rs"])
        self.begin()
        self.check({"a.rs": rust("one", mark="#[ignore]")}, {"a.rs": rust("one", "two")}, [])
        self.begin()
        self.check({"a.rs": rust("one"), "b.rs": rust("one")}, {"a.rs": rust("one", mark="#[ignore]"), "b.rs": None},
                   ["a.rs: the test 'one' is skipped now, and it was not before", "b.rs: the test 'one' is gone"])

    def test_two_tests_with_one_name(self):
        on, off = rust("one"), rust("one", mark="#[ignore]")
        moved = ["the test 'one' has moved from a.rs to b.rs"]
        cases = {
            "they change places": (on + off, {"a.rs": off + on}, [], []),
            "both are gone": (on + on, {"a.rs": None}, ["a.rs: the test 'one' is gone"], []),
            "the one that runs is gone": (on + off, {"a.rs": off}, ["a.rs: the test 'one' is gone"], []),
            "the one that is skipped moves": (off + on, {"a.rs": on, "b.rs": off}, [], moved),
            "both move": (off + on, {"a.rs": None, "b.rs": on + off}, [], moved * 2),
        }
        for name, (base, change, red, notes) in cases.items():
            with self.subTest(name):
                self.begin()
                self.check({"a.rs": base}, change, red, notes)

    def test_entry_fits(self):
        listing = entry("gone", "a.rs", "one", "two", reason="No links.")
        listing += entry("skipped", "test_a.py", "Case.test_s", reason="No clock.")
        base = {"a.rs": rust("one", "two"), "test_a.py": python("test_s")}
        change = {"a.rs": rust(), LIST: listing, "test_a.py": python("test_s", first="self.skipTest('x')")}
        notes = ["a.rs: the test 'one' is gone, with a reason: No links.",
                 "a.rs: the test 'two' is gone, with a reason: No links.",
                 "test_a.py: the test 'Case.test_s' is skipped, with a reason: No clock."]
        self.check(base, change, [], notes)

    def test_entry_does_not_fit(self):
        base = {"a.rs": rust("one")}
        cases = [
            (entry("gone", "a.rs", "on"), "the test 'on' in a.rs is not gone in this change. Delete it there"),
            (entry("gone", "b.rs", "one"), "the test 'one' in b.rs is not gone in this change. Delete it there"),
            (entry("skipped", "a.rs", "one"), "the test 'one' in a.rs is not skipped in this change. Delete it there"),
        ]
        for listing, extra in cases:
            with self.subTest(entry=listing):
                self.begin()
                self.check(base, {"a.rs": None, LIST: listing},
                           [".github/tests-gone.toml: " + extra, "a.rs: the test 'one' is gone"])

    def test_earlier_entry(self):
        old = entry("gone", "a.rs", "one", reason="Old.")
        self.check({"a.rs": rust("one", "two"), LIST: old}, {"c.rs": rust("three")}, [])
        self.check({"c.rs": rust("three")}, {"a.rs": rust("two")}, ["a.rs: the test 'one' is gone"])
        both = old + entry("gone", "a.rs", "two", reason="New.")
        stale = ".github/tests-gone.toml: the test 'one' in a.rs is from an earlier change. Delete it there"
        self.check({"a.rs": rust("two")}, {"a.rs": rust(), LIST: both}, [stale],
                   ["a.rs: the test 'two' is gone, with a reason: New."])
        self.check({"a.rs": rust(), LIST: both}, {"a.rs": rust(), LIST: None}, [])
        fresh = entry("gone", "a.rs", "one", "two", reason="Another.")
        notes = [f"a.rs: the test '{name}' is gone, with a reason: Another." for name in ("one", "two")]
        self.check({"a.rs": rust("one", "two"), LIST: old}, {"a.rs": rust(), LIST: fresh}, [], notes)

    def test_list_is_not_right(self):
        base, good = {"a.rs": rust("one")}, entry("gone", "a.rs", "one")
        broken = [
            "[[gone]\n", good.replace("gone", "other"), good.replace("[[gone]]", "[gone]"), "gone = 5\n", "gone = [5]\n",
            good.replace("reason", "# reason"), good.replace("reason", "more = 'x'\nreason"), good.replace("['one']", "'one'"),
            good.replace("['one']", "[]"), good.replace("['one']", "['one', 5]"), good.replace('"a.rs"', "5"),
            entry("gone", "a.rs", "one", reason="   "), entry("gone", "a.rs", "one", " "), entry("gone", " ", "one"),
            entry("gone", "a.rs", "one", "one"), good + entry("gone", "a.rs", "one", reason="Another."),
        ]
        for text in broken:
            with self.subTest(list=text):
                self.begin()
                code, red, _ = self.compare(base, {"a.rs": None, LIST: text})
                self.assertEqual((code, len(red), red[-1]), (1, 2, "a.rs: the test 'one' is gone"))
                self.assertRegex(red[0], r"^\.github/tests-gone\.toml is not right: .")
        self.check({"a.rs": rust("one")}, {"a.rs": None, LIST: good}, [],  # now the broken one is the list of the base
                   ["a.rs: the test 'one' is gone, with a reason: It is not needed any more."])

    def test_unreadable_file(self):
        base = {"a.rs": rust("one"), "test_a.py": python("test_x")}
        code, red, notes = self.compare(base, {"a.rs": None, "test_a.py": "def broken(:\n"})
        self.assertEqual((code, len(red), red[0]), (1, 2, "a.rs: the test 'one' is gone"))
        self.assertRegex(red[1], "^test_a.py cannot be read, so nobody knows its tests: .*line 1")
        self.assertEqual(notes, ["In the files that have changed: 1 tests before, 0 now"])  # nothing else is said about test_a.py
        self.check({"test_a.py": "def broken(:\n"}, {"b.txt": "x"}, [])
        code, red, notes = self.compare({}, {"test_a.py": python("test_x")})
        self.assertEqual((code, red, notes), (0, [], ["In the files that have changed: 0 tests before, 1 now"]))

    def test_only_ordinary_files(self):
        self.commit({"a.rs": rust("one")})
        (self.repo / "a.rs").chmod(0o755)
        self.check({}, {"a.rs": None}, ["a.rs: the test 'one' is gone"])
        self.check({}, {"test_a.py": Path("to another place")}, [])  # what git has for a link is no Python

    def test_git_replace_does_not_count(self):
        self.compare({"a.rs": rust("one")}, {"a.rs": None})
        self.git("replace", "HEAD^1^{tree}", "HEAD^{tree}")
        self.assertEqual(self.start()[:2], (1, ["a.rs: the test 'one' is gone"]))

    def test_nothing_is_left_beside_the_program(self):
        names = ["read_tests.py", "tests_stay.py"]
        for name in names:
            shutil.copy(HERE / name, self.repo)
        command = [sys.executable, "-I", "tests_stay.py"]
        done = subprocess.run(command, cwd=self.repo, env=ENVIRONMENT, capture_output=True, text=True, check=False)
        self.assertRegex(done.stdout, "^RED: git rev-parse does not work: ")  # here is no commit
        self.assertEqual(sorted(path.name for path in self.repo.iterdir()), [".git", *names])

    def test_what_lies_here(self):
        two = "a pull request is put together out of two commits, and here are"
        self.commit({})
        self.assertEqual(self.start(), (1, [f"{two} 0"], []))
        self.commit({})
        self.commit({})
        nothing = "main is compared with nothing, because every pull request was"
        self.assertEqual(self.start(GITHUB_REF="refs/heads/main"), (0, [], [nothing]))
        only = "this is only for main and for a pull request, and not for"
        cases = [
            ({}, f"{two} 1"),
            ({"GITHUB_SHA": "deadbeef"}, "the event is about another commit: 'deadbeef'"),
            ({"GITHUB_SHA": "deadbeef", "GITHUB_REF": "refs/heads/main"}, "the event is about another commit: 'deadbeef'"),
            ({"GITHUB_REF": "refs/heads/other"}, f"{only} 'refs/heads/other'"),
            ({"GITHUB_REF": "refs/pull/7/head"}, f"{only} 'refs/pull/7/head'"),
        ]
        for more, red in cases:
            with self.subTest(more=more):
                self.assertEqual(self.start(**more), (1, [red], []))
        three = self.git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-p", "HEAD^", "-p", "HEAD~2", "-m", "x")
        self.git("reset", "-q", "--hard", three)
        self.assertEqual(self.start(), (1, [f"{two} 3"], []))
