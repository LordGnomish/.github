"""Is tests_stay.py red when a change loses a test, and only then? Each test makes a small repository with a base and a change."""
import os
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


def rust(*names, mark=""):
    """A file in Rust with these tests. The mark stands before each of them, for example "#[ignore]"."""
    return "".join(f"#[test]\n{mark}\nfn {name}() {{}}\n\n" for name in names)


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
        """A dict of names and texts in a new commit. None takes a file away."""
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)
            if text is not None:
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
        self.cases({
            "one of two": ({"a.rs": rust("one", "two")}, {"a.rs": rust("two")}, [gone]),
            "a file": ({"a.rs": rust("one", "two")}, {"a.rs": None}, [gone, "a.rs: the test 'two' is gone"]),
            "another name": ({"a.rs": rust("one")}, {"a.rs": rust("two")}, [gone]),
            "one of two with one name": ({"a.rs": rust("one", "one")}, {"a.rs": rust("one")}, [gone]),
            "it stands in b.rs too": ({"a.rs": rust("one"), "b.rs": rust("one")}, {"a.rs": None}, [gone]),
            "b.rs gets another one": ({"a.rs": rust("one"), "b.rs": rust("one")}, {"a.rs": None, "b.rs": rust("one", "two")}, [gone]),
        })

    def test_nothing_is_lost(self):
        code, red, notes = self.compare({"a.rs": rust("one")}, {"a.rs": rust("one", "two"), "b.txt": "new"})
        self.assertEqual((code, red, notes), (0, [], ["In the files that have changed: 1 tests before, 2 now"]))
        self.begin()
        code, red, notes = self.compare({}, {"d.txt": "x"})
        self.assertEqual((code, red, notes), (0, [], ["In the files that have changed: 0 tests before, 0 now"]))

    def test_moved(self):
        one, moved = rust("one"), "the test 'one' has moved from {} to {}".format
        self.cases({
            "to another folder": ({"a.rs": one}, {"a.rs": None, "b/c.rs": one}, [], [moved("a.rs", "b/c.rs")]),
            "it stood in three files and stands in two": (
                {"a.rs": one, "b.rs": one, "c.rs": one}, {"a.rs": None, "b.rs": None, "d.rs": one},
                ["b.rs: the test 'one' is gone"], [moved("a.rs", "d.rs")]),
            "the first path counts, and not the nearest marks": (
                {"test_c.rs": one}, {"test_c.rs": None, "b.rs": one, "a.rs": rust("one", mark="#[ignore]")},
                ["a.rs: the test 'one' has a new mark that skips it: '#[ignore]'"], [moved("test_c.rs", "a.rs")]),
        })

    def test_skipped(self):
        new = "the test 'one' has a new mark that skips it"
        on, off, slow = rust("one"), rust("one", mark="#[ignore]"), rust("one", mark='#[ignore = "slow"]')
        two = rust("one", mark="#[ignore]\n#[cfg(unix)]")
        moved = ["the test 'one' has moved from a.rs to b.rs"]
        self.cases({
            "a first mark": ({"a.rs": on}, {"a.rs": off}, [f"a.rs: {new}: '#[ignore]'"]),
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

    def test_one_line_each(self):
        self.check({"a\nb.rs": rust("one", "two")}, {"a\nb.rs": rust("two")}, [r"a\nb.rs: the test 'one' is gone"])

    def test_only_ordinary_files(self):
        self.commit({"a.rs": rust("one")})
        (self.repo / "a.rs").chmod(0o755)
        self.check({}, {"a.rs": None}, ["a.rs: the test 'one' is gone"])

    def test_git_replace_does_not_count(self):
        self.compare({"a.rs": rust("one")}, {"a.rs": None})
        self.git("replace", "HEAD^1^{tree}", "HEAD^{tree}")
        self.assertEqual(self.start()[:2], (1, ["a.rs: the test 'one' is gone"]))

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
