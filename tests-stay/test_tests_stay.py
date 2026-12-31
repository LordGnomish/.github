"""Is tests_stay.py red when a change loses a test, and only then? Each test makes a small repository with a base and a change."""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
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


def entry(table, file, *tests, reason="It is not needed any more.", mark=None):
    """One entry of the list, for example entry("gone", "a.rs", "one", "two"). A mark stands there as the red line writes it."""
    line = f"mark = {mark!r}\n" if mark else ""
    return f'[[{table}]]\nfile = "{file}"\ntests = {list(tests)}\n{line}reason = "{reason}"\n\n'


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

    def cases(self, table):
        """Each case is a change in a repository of its own."""
        for name, case in table.items():
            with self.subTest(name):
                self.begin()
                self.check(*case)

    def test_gone(self):
        gone = "a.rs: the test 'one' is gone"
        both = python("test_one", "test_two")
        self.cases({
            "one of two": ({"a.rs": rust("one", "two")}, {"a.rs": rust("two")}, [gone]),
            "a file": ({"a.rs": rust("one", "two")}, {"a.rs": None}, [gone, "a.rs: the test 'two' is gone"]),
            "a method": ({"test_a.py": both}, {"test_a.py": python("test_two")}, ["test_a.py: the test 'Case.test_one' is gone"]),
            "a function": ({"test_a.py": "def test_f(): pass\n"}, {"test_a.py": "x = 1\n"}, ["test_a.py: the test 'test_f' is gone"]),
            "another name": ({"a.rs": rust("one")}, {"a.rs": rust("two")}, [gone]),
            "one of two with one name": ({"a.rs": rust("one", "one")}, {"a.rs": rust("one")}, [gone]),
            "it stands in b.rs too": ({"a.rs": rust("one"), "b.rs": rust("one")}, {"a.rs": None}, [gone]),
            "b.rs gets another one": ({"a.rs": rust("one"), "b.rs": rust("one")}, {"a.rs": None, "b.rs": rust("one", "two")}, [gone]),
            "another language": ({"a.rs": rust("one")}, {"a.rs": None, "b.ts": 'test("one", () => {});'}, [gone]),
        })

    def test_nothing_is_lost(self):
        code, red, notes = self.compare({"a.rs": rust("one")}, {"a.rs": rust("one", "two"), "b.txt": "new"})
        self.assertEqual((code, red, notes), (0, [], ["In the files that have changed: 1 tests before, 2 now"]))
        self.begin()
        code, red, notes = self.compare({}, {"d.txt": "x"})
        self.assertEqual((code, red, notes), (0, [], ["In the files that have changed: 0 tests before, 0 now"]))

    def test_moved(self):
        one, method, function = rust("one"), python("test_one"), "def test_f(): pass\n"
        moved = "the test {} has moved from {} to {}".format
        self.cases({
            "to another folder": ({"a.rs": one}, {"a.rs": None, "b/c.rs": one}, [], [moved("'one'", "a.rs", "b/c.rs")]),
            "it stood in three files and stands in two": (
                {"a.rs": one, "b.rs": one, "c.rs": one}, {"a.rs": None, "b.rs": None, "d.rs": one},
                ["b.rs: the test 'one' is gone"], [moved("'one'", "a.rs", "d.rs")]),
            "the first path counts, and not the nearest marks": (
                {"test_c.rs": one}, {"test_c.rs": None, "b.rs": one, "a.rs": rust("one", mark="#[ignore]")},
                ["a.rs: the test 'one' has a new mark that skips it: '#[ignore]'"], [moved("'one'", "test_c.rs", "a.rs")]),
            "a name with a point in another language": (
                {"test_a.ts": "test('a.b', f)"}, {"test_a.ts": None, "b.ts": "test('a.b', f)"}, [], [moved("'a.b'", "test_a.ts", "b.ts")]),
            "a method where unittest does not look": (
                {"x/test_a.py": method}, {"x/test_a.py": None, "tests/a.py": method}, ["x/test_a.py: the test 'Case.test_one' is gone"]),
            "a method where only pytest looks": (
                {"test_a.py": method}, {"test_a.py": None, "a_test.py": method}, ["test_a.py: the test 'Case.test_one' is gone"]),
            "a function where pytest looks": (
                {"test_a.py": function}, {"test_a.py": None, "a_test.py": function}, [], [moved("'test_f'", "test_a.py", "a_test.py")]),
            "a function where nobody looks": (
                {"test_a.py": function}, {"test_a.py": None, "a.py": function}, ["test_a.py: the test 'test_f' is gone"]),
        } | {
            f"from {old} to {new}": ({old: method}, {old: None, new: method}, [], [moved("'Case.test_one'", old, new)])
            for old, new in (("a.py", "test_b.py"), ("a.py", "b.py"), ("test_a.py", "x/test_b.py"))
        })

    def test_skipped(self):
        new, method = "the test 'one' has a new mark that skips it", python("test_one")
        on, off, slow = rust("one"), rust("one", mark="#[ignore]"), rust("one", mark='#[ignore = "slow"]')
        two = rust("one", mark="#[ignore]\n#[cfg(unix)]")
        moved = ["the test 'one' has moved from a.rs to b.rs"]
        self.cases({
            "in Rust": ({"a.rs": on}, {"a.rs": off}, [f"a.rs: {new}: '#[ignore]'"]),
            "in Python": ({"test_a.py": method}, {"test_a.py": python("test_one", first="self.skipTest('x')")},
                          ["""test_a.py: the test 'Case.test_one' has a new mark that skips it: "self.skipTest('x')\""""]),
            "it moves": ({"a.rs": on}, {"a.rs": None, "b.rs": off}, [f"b.rs: {new}: '#[ignore]'"], moved),
            "before too": ({"a.rs": off}, {"a.rs": rust("one", "two", mark="#[ignore]")}, []),
            "before too, and it moves": ({"a.rs": off}, {"a.rs": None, "b.rs": off}, [], moved),
            "not any more": ({"a.rs": off}, {"a.rs": rust("one", "two")}, []),
            "the one in another file is gone": (
                {"a.rs": on, "b.rs": on}, {"a.rs": off, "b.rs": None}, [f"a.rs: {new}: '#[ignore]'", "b.rs: the test 'one' is gone"]),
            "a second mark": ({"a.rs": off}, {"a.rs": two}, [f"a.rs: {new}: '#[cfg(unix)]'"]),
            "two marks at once": ({"a.rs": on}, {"a.rs": two}, [f"a.rs: {new}: '#[cfg(unix)]'", f"a.rs: {new}: '#[ignore]'"]),
            "one mark less": ({"a.rs": two}, {"a.rs": off}, []),
            "the mark has another text": ({"a.rs": off}, {"a.rs": slow}, [f"a.rs: {new}: '#[ignore = \"slow\"]'"]),
            "a mark of the whole file": ({"a.rs": on}, {"a.rs": "#![cfg(unix)]\n" + on}, [f"a.rs: {new}: '#[cfg(unix)]'"]),
        })

    def test_two_tests_with_one_name(self):
        on, off, two = rust("one"), rust("one", mark="#[ignore]"), rust("one", mark="#[ignore]\n#[cfg(unix)]")
        moved, gone = ["the test 'one' has moved from a.rs to b.rs"], ["a.rs: the test 'one' is gone"]
        self.cases({
            "they change places": ({"a.rs": on + off}, {"a.rs": off + on}, []),
            "both are gone": ({"a.rs": on + on}, {"a.rs": None}, gone),
            "the one that runs is gone": ({"a.rs": on + off}, {"a.rs": off}, gone),
            "one is gone, and the other one is skipped": (
                {"a.rs": on + on}, {"a.rs": off}, ["a.rs: the test 'one' has a new mark that skips it: '#[ignore]'", *gone]),
            "the one that is skipped moves": ({"a.rs": off + on}, {"a.rs": on, "b.rs": off}, [], moved),
            "both move": ({"a.rs": off + on}, {"a.rs": None, "b.rs": on + off}, [], moved * 2),
            "the nearest one stays": ({"a.rs": off}, {"a.rs": two + on}, []),
        })

    def test_entry_fits(self):
        ignored = rust("three", mark="#[ignore]\n#[cfg(unix)]")
        listing = entry("gone", "a.rs", "one", "two", reason="No links.")
        listing += entry("skipped", "test_a.py", "Case.test_s", mark="self.skipTest('x')", reason="No clock.")
        listing += entry("skipped", "b.rs", "three", mark="#[ignore]")
        listing += entry("skipped", "b.rs", "three", mark="#[cfg(unix)]", reason="Unix.")
        base = {"a.rs": rust("one", "two"), "test_a.py": python("test_s"), "b.rs": rust("three")}
        change = {"a.rs": rust(), LIST: listing, "test_a.py": python("test_s", first="self.skipTest('x')"), "b.rs": ignored}
        self.check(base, change, [], [
            "a.rs: the test 'one' is gone, with a reason: No links.",
            "a.rs: the test 'two' is gone, with a reason: No links.",
            """test_a.py: the test 'Case.test_s' has a new mark that skips it: "self.skipTest('x')", with a reason: No clock.""",
            "b.rs: the test 'three' has a new mark that skips it: '#[ignore]', with a reason: It is not needed any more.",
            "b.rs: the test 'three' has a new mark that skips it: '#[cfg(unix)]', with a reason: Unix."])

    def test_the_example_in_the_text_at_the_top(self):
        text = (HERE / "tests_stay.py").read_text()
        listing = textwrap.dedent(text[text.index("    [[gone]]"):text.index("An entry counts")])
        lost, clock = python("test_a_link", "test_a_folder").replace("Case", "List"), "a_clock_that_stands"
        base = {"deploy/test_list.py": lost, "src/clock.rs": rust(clock)}
        change = {"deploy/test_list.py": None, "src/clock.rs": rust(clock, mark='#[ignore = "no such clock"]'), LIST: listing}
        code, red, notes = self.compare(base, change)
        self.assertEqual((code, red, len(notes)), (0, [], 4))

    def test_entry_does_not_fit(self):
        gone, new = "a.rs: the test 'one' is gone", "a.rs: the test 'one' has a new mark that skips it: '#[ignore]'"
        off, end = rust("one", mark="#[ignore]"), "in this change. Delete it there"
        cases = [
            (None, entry("gone", "a.rs", "on"), f"the test 'on' in a.rs is not gone {end}", gone),
            (None, entry("gone", "b.rs", "one"), f"the test 'one' in b.rs is not gone {end}", gone),
            (None, entry("skipped", "a.rs", "one", mark="#[ignore]"), f"the test 'one' in a.rs has no new mark '#[ignore]' {end}", gone),
            (off, entry("gone", "a.rs", "one"), f"the test 'one' in a.rs is not gone {end}", new),
            (off, entry("skipped", "a.rs", "one", mark="ignore"), f"the test 'one' in a.rs has no new mark 'ignore' {end}", new),
        ]
        for now, listing, more, red in cases:
            with self.subTest(listing):
                self.begin()
                self.check({"a.rs": rust("one")}, {"a.rs": now, LIST: listing}, [f"{LIST}: {more}", red])

    def test_earlier_entry(self):
        old = entry("gone", "a.rs", "one", reason="Old.")
        self.check({"a.rs": rust("one", "two"), LIST: old}, {"c.rs": rust("three")}, [])
        self.check({"c.rs": rust("three")}, {"a.rs": rust("two")}, ["a.rs: the test 'one' is gone"])
        both = old + entry("gone", "a.rs", "two", reason="New.")
        stale = f"{LIST}: the test 'one' in a.rs is from an earlier change. Delete it there"
        self.check({"a.rs": rust("two")}, {"a.rs": rust(), LIST: both}, [stale], ["a.rs: the test 'two' is gone, with a reason: New."])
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
            entry("gone", "a.rs", "one", mark="#[ignore]"), entry("skipped", "a.rs", "one"), entry("skipped", "a.rs", "one", mark=" "),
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

    def test_one_line_each(self):
        listing = entry("gone", "c.rs", "three", reason=r"One.\nRED: Two.")
        change = {"a\nb.rs": rust("two"), "c.rs": None, LIST: listing}
        self.check({"a\nb.rs": rust("one", "two"), "c.rs": rust("three")}, change, [r"a\nb.rs: the test 'one' is gone"],
                   [r"c.rs: the test 'three' is gone, with a reason: One.\nRED: Two."])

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
