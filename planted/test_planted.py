"""Does planted.py say which planted mistakes a test notices? Each test makes a small repository and starts the program in it."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
# Nothing of this computer comes in: no setting of git, and no name.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
REFUSED = "RED: .github/planted.json is not a valid list in HEAD"
CUT_OFF = "RED: the history is cut off right behind HEAD, so nobody knows what was planted before"
ADD = """def add(one, two):
    return one + two


def double(one):
    return add(one, one)
"""
# RAN is a file outside of the repository. Each of these tests writes its name there whenever it runs.
TESTS = """import unittest

from sums import add


def note(name):
    with open(RAN, "a") as ran:
        ran.write(name + "\\n")


class Add(unittest.TestCase):
    def test_add(self):
        note("add")
        self.assertEqual(add.add(2, 3), 5)

    def test_double(self):
        note("double")
        self.assertEqual(add.double(4), 8)
"""
# It starts a child, writes both numbers down and goes on for 40 seconds, so nothing stays for ever when the program is wrong.
ENDLESS = """import os
import subprocess
import sys
import time


def endless():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)"])
    with open(PIDS, "w") as pids:
        pids.write(f"{os.getpid()} {child.pid}")
    end = time.monotonic() + 40
    while time.monotonic() < end:
        pass


"""


def entry(name, old, new, test="test_add", **more):
    return {"file": "sums/add.py", "test": f"sums.test_add.Add.{test}", "name": name, "old": old, "new": new} | more


MINUS = entry("minus", "one + two", "one - two")  # test_add notices it
ONCE = entry("only once", "add(one, one)", "one", "test_double")  # test_double notices it
TIMES = entry("times two", "add(one, one)", "one * 2", "test_double")  # nobody notices it, because it comes to the same


def is_running(pid):
    """A process that has ended, but that nobody has asked about yet, counts as gone."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):
        return False


class Planted(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.outside = Path(folder.name)
        self.repo = self.outside / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *words):
        subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True)

    def commit(self, entries, add=ADD, on_top=False):
        """The program, its tests and this list in a first commit, or on top of those until now. A text stands in the list as it is,
        and None takes the list away."""
        text = entries if isinstance(entries, str) else json.dumps(entries)
        tests = TESTS.replace("RAN", repr(str(self.outside / "ran")))
        for name, content in {"sums/add.py": add, "sums/test_add.py": tests, ".github/planted.json": text}.items():
            path = self.repo / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(content)
        if entries is None:
            (self.repo / ".github/planted.json").unlink()
        if not on_top:
            self.git("update-ref", "-d", "HEAD")
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def start(self, *words):
        """Starts the program, and gives back how it ends and the lines that it has said."""
        (self.outside / "ran").unlink(missing_ok=True)
        command = [sys.executable, "-I", HERE / "planted.py", *words]
        done = subprocess.run(command, cwd=self.repo, env=ENVIRONMENT, capture_output=True, text=True, timeout=60, check=False)
        self.assertNotIn("Traceback", done.stderr)
        return done.returncode, done.stdout.splitlines()

    def ran(self):
        """The names of the tests that have run since the last start, in their order."""
        path = self.outside / "ran"
        return path.read_text().split() if path.exists() else []


def are_gone(path):
    """Are all processes gone whose numbers stand in this file? They get five seconds for that."""
    numbers = [int(word) for word in path.read_text().split()]
    end = time.monotonic() + 5
    while any(map(is_running, numbers)) and time.monotonic() < end:
        time.sleep(0.1)
    return not any(map(is_running, numbers))


class TheAnswer(Planted):
    def test_noticed_and_not_noticed(self):
        slow = MINUS | {"new": "__import__('time').sleep(1) or one - two"}
        self.commit([slow, TIMES, ONCE])
        want = [f"noticed minus | {MINUS['test']}", f"RED: nobody notices: times two | {TIMES['test']}",
                f"noticed only once | {ONCE['test']}", "2 of 3 planted mistakes are noticed"]
        self.assertEqual(self.start(), (1, want))
        self.commit([MINUS, ONCE])
        want = [f"noticed minus | {MINUS['test']}", f"noticed only once | {ONCE['test']}", "2 of 2 planted mistakes are noticed"]
        self.assertEqual(self.start(), (0, want))

    def test_cannot_be_planted(self):
        cases = {"several": {"old": "one"}, "two that overlap": {"old": "\n\n"}, "nowhere": {"old": "three"}, "no text": {"old": "\ud800"},
                 "gone": {"file": "sums/gone.py"}, "no name for a file": {"file": "sums\0"}, "no Python": {"new": "one +"}}
        for name, more in cases.items():
            with self.subTest(name=name):
                self.commit([MINUS | more | {"name": name}, ONCE])
                want = [f"RED: cannot be planted: {name}", f"noticed only once | {ONCE['test']}", "1 of 2 planted mistakes are noticed"]
                self.assertEqual(self.start(), (1, want))

    def test_red_without_a_mistake(self):
        """Both tests are red. The first one on the list ends last, but it is the one that is said."""
        slow = ADD.replace("return add", "return __import__('time').sleep(1) or add")
        self.commit([ONCE, MINUS], add=slow.replace("one + two", "one * two"))
        self.assertEqual(self.start(), (1, [f"RED: not green without a mistake: {ONCE['test']}"]))
        self.assertEqual(sorted(self.ran()), ["add", "double"])  # each of them once, so no mistake has run

    def test_each_entry_runs_once_without_its_mistake(self):
        names = {"first": {}, "second": {"root": False}, "third": {"folder": "."}}
        self.commit([MINUS | more | {"name": name} for name, more in names.items()])
        want = [f"noticed {name} | {MINUS['test']}" for name in names] + ["3 of 3 planted mistakes are noticed"]
        self.assertEqual(self.start(), (0, want))
        self.assertEqual(self.ran(), ["add"] * 6)

    def test_too_long(self):
        pids = self.outside / "pids"
        self.commit([entry("too long", "one + two", "endless()"), ONCE], add=ENDLESS.replace("PIDS", repr(str(pids))) + ADD)
        want = [f"noticed too long | {MINUS['test']} (too long)", f"noticed only once | {ONCE['test']}",
                "2 of 2 planted mistakes are noticed"]
        self.assertEqual(self.start("--seconds", "2"), (0, want))
        self.assertTrue(are_gone(pids))

    def test_refused(self):
        self.assertEqual(self.start(), (1, [REFUSED]))  # there is no commit yet
        missing = {field: value for field, value in MINUS.items() if field != "old"}
        changes = [{"more": "x"}, {"root": "true"}, {"folder": 5}, {"name": 5}, {"file": "/sums/add.py"}, {"folder": "/tmp"},
                   {"file": "sums/../sums/add.py"}, {"folder": ".."}]
        wrong = ["no object", missing, MINUS | {"name": ONCE["name"]}, *(MINUS | change for change in changes)]
        cases = [(text, REFUSED) for text in ("{ not json", "[" * 100000, '{"a": 1}', "[]")]  # here no entry is to blame
        cases += [([ONCE, one, "no object"], f"{REFUSED}, entry 2") for one in wrong]
        for field, before in ('"name": "minus"', '"name": "minus"'), ('"new": "one - two"', '"new": "0"'):  # a field that stands twice
            cases.append((json.dumps([ONCE, MINUS]).replace(field, f"{before}, {field}"), f"{REFUSED}, entry 2"))
        for case, said in cases:
            with self.subTest(case=str(case)[:300]):
                self.commit(case)
                self.assertEqual(self.start(), (1, [said]))
                self.assertEqual(self.ran(), [])

    def test_root_on_another_machine(self):
        self.commit([ONCE, MINUS | {"root": True}])
        for machine in {}, {"RUNNER_ENVIRONMENT": "self-hosted"}:
            with self.subTest(machine=machine), mock.patch.dict(ENVIRONMENT, machine):
                self.assertEqual(self.start(), (1, ["RED: root is only for machines of GitHub: minus"]))
                self.assertEqual(self.ran(), [])


class NoList(Planted):
    NONE = "no list of planted mistakes, neither here nor before"
    GONE = "RED: .github/planted.json was here before and is gone"

    def test_a_first_commit(self):
        self.commit(None)
        self.assertEqual(self.start(), (0, [self.NONE]))

    def test_neither_here_nor_before(self):
        for entries in [MINUS], None, None:  # two commits before it does not count
            self.commit(entries, on_top=True)
        self.assertEqual(self.start(), (0, [self.NONE]))

    def test_here_before_and_gone(self):
        self.commit([MINUS])
        self.commit(None, on_top=True)
        self.assertEqual(self.start(), (1, [self.GONE]))

    def test_a_history_that_was_cut_off(self):
        """One commit alone does not say what was there before. What the action gets has to be enough."""
        whole, enough = self.repo, (HERE / "action.yml").read_text().split("fetch-depth: ")[1].split()[0]
        for name, entries, said in ("none", None, self.GONE), ("less", [ONCE], "RED: this mistake is not planted any more: minus"):
            self.repo = whole
            self.commit([MINUS, ONCE])
            self.commit(entries, on_top=True)
            for depth, line in {"1": CUT_OFF, enough: said}.items():
                with self.subTest(name=name, depth=depth):
                    self.repo = self.outside / f"{name}-{depth}"
                    subprocess.run(["git", "clone", "-q", "--depth", depth, whole.as_uri(), self.repo], env=ENVIRONMENT, check=True)
                    self.assertEqual(self.start(), (1, [line]))


class NotAnyMore(Planted):
    """The list of HEAD^1 and the one of HEAD are not the same."""
    GONE = "RED: this mistake is not planted any more: "
    GOOD = 0, [f"noticed only once | {ONCE['test']}", "1 of 1 planted mistakes are noticed"]

    def after(self, before, now):
        self.commit(before)
        self.commit(now, on_top=True)
        return self.start()

    def test_an_entry_is_taken_away(self):
        self.assertEqual(self.after([MINUS, ONCE], [ONCE]), (1, [f"{self.GONE}minus"]))
        self.assertEqual(self.ran(), [])
        self.commit([ONCE], on_top=True)  # now HEAD^1 has the same list
        self.assertEqual(self.start(), self.GOOD)

    def test_two_are_taken_away(self):
        self.assertEqual(self.after([MINUS, ONCE, TIMES], [ONCE]), (1, [f"{self.GONE}minus", f"{self.GONE}times two"]))

    def test_another_name(self):
        self.assertEqual(self.after([MINUS, ONCE], [MINUS | {"name": "less"}, ONCE]), (1, [f"{self.GONE}minus"]))

    def test_another_mistake_under_the_same_name(self):
        other = {"file": "sums/test_add.py", "test": MINUS["test"], "name": ONCE["name"], "old": "add.add(2, 3)", "new": "4"}
        self.assertEqual(self.after([other], [ONCE]), self.GOOD)

    def test_its_file_is_gone_too(self):
        """That is said, but it is not red. The file still lies in the folder, but HEAD does not have it any more."""
        file, said = self.repo / "sums/old.py", "not planted any more, because its file is gone: minus"
        old = MINUS | {"file": "sums/old.py", "old": "1", "new": "2"}
        file.parent.mkdir()
        for before, want in ([old, ONCE], (0, [said, *self.GOOD[1]])), ([old, ONCE, TIMES], (1, [said, f"{self.GONE}times two"])):
            with self.subTest(before=[entry["name"] for entry in before]):
                file.write_text("one = 1\n")
                self.commit(before)
                file.unlink()
                self.commit([ONCE], on_top=True)
                file.write_text("one = 1\n")
                self.assertEqual(self.start(), want)

    def test_no_list_before_or_a_broken_one(self):
        """What is broken in main has to be repairable."""
        for before in None, "{ not json", "[" * 100000, [MINUS, "no object"], [MINUS, ONCE | {"name": "minus"}]:
            with self.subTest(before=str(before)[-100:]):
                self.assertEqual(self.after(before, [ONCE]), self.GOOD)

    def test_the_list_of_today_is_wrong(self):
        """Then this is what it says, whatever was there before."""
        for before in "{ not json", [MINUS, ONCE]:
            with self.subTest(before=before):
                self.assertEqual(self.after(before, [ONCE, "no object"]), (1, [f"{REFUSED}, entry 2"]))

    def test_an_entry_with_root_before(self):
        """Elsewhere its list was refused, so there it has to be repairable. On a machine of GitHub it was a good one."""
        self.assertEqual(self.after([MINUS | {"root": True}, ONCE], [ONCE]), self.GOOD)
        with mock.patch.dict(ENVIRONMENT, {"RUNNER_ENVIRONMENT": "github-hosted"}):
            self.assertEqual(self.start(), (1, [f"{self.GONE}minus"]))


class OddEntries(Planted):
    def test_a_name_with_a_line_break(self):
        self.commit([MINUS | {"name": "a\n::error::b"}])
        want = [f"noticed a\\n::error::b | {MINUS['test']}", "1 of 1 planted mistakes are noticed"]
        self.assertEqual(self.start(), (0, want))

    def test_a_test_that_cannot_start(self):
        cases = {"no name": {"test": ""}, "nowhere": {"test": "sums.gone"}, "no folder": {"folder": "gone"}, "odd": {"test": "a\0b"}}
        for case, more in cases.items():
            with self.subTest(case=case):
                self.commit([MINUS | more])
                test = (MINUS | more)["test"].replace("\0", "\\x00")
                self.assertEqual(self.start(), (1, [f"RED: not green without a mistake: {test}"]))

    def test_too_long_without_a_mistake(self):
        """It would be green after four seconds. But then all of its mistakes would count as noticed, only because it is slow."""
        pids = self.outside / "pids"
        slow = ENDLESS.replace("PIDS", repr(str(pids))).replace("+ 40", "+ 4") + ADD.replace("one + two", "endless() or one + two")
        self.commit([MINUS], add=slow)
        self.assertEqual(self.start("--seconds", "2"), (1, [f"RED: not green without a mistake: {MINUS['test']}"]))
        self.assertTrue(are_gone(pids))
