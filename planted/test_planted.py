"""What does planted.py say, and which lists does it refuse? Each test makes a small repository and starts the program in it."""
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Nothing of this computer comes in: no setting of git, and no name. No test may see the token.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GITHUB_TOKEN": "played"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
LIST, PROTECTED = ".github/planted/sums.json", ".github/protected.toml"
REFUSED = f"RED: {LIST} is not a valid list in HEAD"
NO_ROOMS = "there are no rooms on this machine, so the tests run one after the other"
ADD = """import subprocess


def add(one, two):
    return one + two


def double(one):
    return add(one, one)
"""
# RAN is a file outside of the repository, and no room can reach it. Each of the first two tests writes its name there when it runs.
TESTS = """import contextlib
import unittest

from sums import add


def note(name):
    with contextlib.suppress(OSError), open(RAN, "a") as ran:
        ran.write(name + "\\n")


class Add(unittest.TestCase):
    def test_add(self):
        note("add")
        self.assertEqual(add.add(2, 3), 5)

    def test_double(self):
        note("double")
        self.assertEqual(add.double(4), 8)


class Parts(unittest.TestCase):
    def test_parts(self):
        for two in 3, 4:
            with self.subTest(two=two):
                self.assertEqual(add.add(0, two), two)

    @unittest.skip("not today")
    def test_skipped(self):
        pass


class Before(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert add.add(2, 3) == 5

    def test_nothing(self):
        pass
"""


def entry(name, old="one + two", new="one - two", test="sums.test_add.Add.test_add", **more):
    return {"file": "sums/add.py", "test": test, "name": name, "old": old, "new": new} | more


MINUS = entry("minus")  # test_add notices it
ONCE = entry("only once", "add(one, one)", "one", "sums.test_add.Add.test_double")  # test_double notices it
SAYS = "__import__('os').write(1, b'failed') and __import__('os').write(2, b'Traceback') and one * 2"
TIMES = ONCE | {"name": "times two", "new": SAYS}  # nobody notices it, whatever it says, because it comes to the same


def nap(seconds):
    """A command that no other program on this machine has at the same time."""
    return ["sleep", f"{seconds}.{os.getpid():09}"]


def count_naps(seconds):
    """How many processes on this machine are this command?"""
    count, command = 0, "\0".join([*nap(seconds), ""]).encode()
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        with contextlib.suppress(OSError):  # it has just ended
            count += path.read_bytes() == command
    return count


class Planted(unittest.TestCase):
    machine = {}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.outside = Path(folder.name)
        self.repo, self.temporary = self.outside / "repo", self.outside / "temporary"
        self.repo.mkdir()
        self.temporary.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *words):
        return subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True, text=True).stdout

    def write(self, files):
        """What is no text goes there as JSON, and None is a file that is not there."""
        for name, content in files.items():
            if content is not None:
                (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
                (self.repo / name).write_text(content if isinstance(content, str) else json.dumps(content))

    def commit(self, entries, files=()):
        """The program, its tests, this list, the page that protects it, and these files. What was in the last commit is gone."""
        self.git("rm", "-rfq", "--ignore-unmatch", ".")
        tests = TESTS.replace("RAN", repr(str(self.outside / "ran")))
        self.write({"sums/add.py": ADD, "sums/test_add.py": tests, LIST: entries, PROTECTED: f'files = ["{LIST}"]'} | dict(files))
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def start(self, *words, folder=".", watch=int):
        """How the program ends, and the lines that it has said. No temporary folder may stay. `watch` is called while it runs."""
        (self.outside / "ran").unlink(missing_ok=True)
        environment = ENVIRONMENT | {"TMPDIR": str(self.temporary)} | self.machine
        with subprocess.Popen([sys.executable, "-I", HERE / "planted.py", *words], cwd=self.repo / folder, env=environment, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            while process.poll() is None:
                watch()
                time.sleep(0.02)
            lines, errors = process.stdout.read().splitlines(), process.stderr.read()
        some_ran = any(" without a mistake: " in line or line.endswith(" are noticed") for line in lines)
        self.assertEqual((errors if some_ran else "", list(self.temporary.iterdir())), ("", []))
        self.assertNotIn("Traceback", errors)
        self.assertEqual(NO_ROOMS in lines, some_ran and not self.machine)
        return process.returncode, [line for line in lines if line != NO_ROOMS]

    def expect(self, code, lines, entries, *words, files=()):
        self.commit(entries, files)
        self.assertEqual(self.start(*words), (code, lines))

    def ran(self):
        """The names of the tests that have run since the last start, in their order."""
        path = self.outside / "ran"
        return path.read_text().split() if path.exists() else []


class TheAnswer(Planted):
    def test_noticed_and_not_noticed(self):
        want = [f"noticed minus | {MINUS['test']}", f"RED: nobody notices: times two | {TIMES['test']}",
                f"noticed only once | {ONCE['test']}", "2 of 3 planted mistakes are noticed"]
        self.expect(1, want, [MINUS, TIMES, ONCE])
        self.assertEqual(self.ran(), ["add", "double", "double"] * 2)  # each one without its mistake, and then with it
        self.expect(0, [want[0], want[2], "2 of 2 planted mistakes are noticed"], [MINUS, ONCE])
        self.assertEqual(self.start(folder="sums")[0], 0)

    def test_cannot_be_planted(self):
        cases = {"several": {"old": "one"}, "two that overlap": {"file": "words", "old": "aa"}, "nowhere": {"old": "three"},
                 "no text": {"old": "\ud800"}, "gone": {"file": "sums/gone"}, "no name": {"file": "sums\0"}, "no Python": {"new": "one +"}}
        lines = [f"RED: cannot be planted: {name}" for name in cases]
        self.expect(1, [*lines, f"noticed only once | {ONCE['test']}", "1 of 8 planted mistakes are noticed"],
                    [*(MINUS | more | {"name": name} for name, more in cases.items()), ONCE], files={"words": "aaa"})

    def test_how_a_test_can_end(self):
        """Only a failed assertion of exactly this one test counts."""
        cases = {"raise KeyError": "KeyError", "raise __import__('unittest').SkipTest": "skipped", "__import__('sys').exit()": "SystemExit",
                 "raise KeyboardInterrupt": "KeyboardInterrupt", "__import__('os')._exit(0)": "no answer",
                 "__import__('os').kill(__import__('os').getpid(), 9)": "no answer", "return 0\nraise KeyError": "no test"}
        parts, before = "sums.test_add.Parts.test_parts", "sums.test_add.Before.test_nothing"
        entries = [entry(new, "return one + two", new) for new in cases]
        entries += [entry("parts", test=parts), entry("both", new="{3: 0}[two]", test=parts), entry("before", test=before)]
        lines = [f"RED: ends with {end} and not with failed: {name} | {MINUS['test']}".replace("\n", "\\n") for name, end in cases.items()]
        self.expect(1, [*lines, f"noticed parts | {parts}", f"RED: ends with KeyError and failed and not with failed: both | {parts}",
                        f"RED: ends with no test and not with failed: before | {before}", "1 of 10 planted mistakes are noticed"], entries)

    def test_another_end_that_the_entry_names(self):
        changes = {"a": "raise KeyError", "b": "raise ValueError", "c": "return one - two"}
        self.expect(1, [f"noticed a | {MINUS['test']} (KeyError)", f"RED: ends with ValueError and not with KeyError: b | {MINUS['test']}",
                        f"RED: ends with failed and not with KeyError: c | {MINUS['test']}", "1 of 3 planted mistakes are noticed"],
                    [entry(name, "return one + two", new, ends_with="KeyError") for name, new in changes.items()])

    def test_without_a_mistake_it_has_to_pass(self):
        """The first one on the list that does not pass ends everything, and no mistake is planted."""
        times = {"sums/add.py": ADD.replace("one + two", "one * two")}
        self.expect(1, [f"RED: ends with failed without a mistake: {ONCE['test']}"], [ONCE, MINUS], files=times)
        self.assertEqual(self.ran().count("double"), 1)
        cases = {"sums.test_add.Add": "2 tests", "sums.test_add.Add.nobody": "no test", "sums.add": "no test", "sums.gone": "no test",
                 "": "no test", "sums.test_add.Parts.test_skipped": "skipped"}
        for change, end in [*(({"test": test}, end) for test, end in cases.items()), ({"folder": "gone"}, "no answer")]:
            with self.subTest(change=change):
                wrong = MINUS | change
                self.expect(1, [f"RED: ends with {end} without a mistake: {wrong['test']}"], [wrong])
                self.assertEqual(self.ran(), [])
        self.expect(1, ["RED: ends with no answer without a mistake: \\x00"], [MINUS | {"test": "\0"}])

    def test_too_long(self):
        """That counts only when the entry says so. In any case everything is stopped."""
        long, line = f"subprocess.run({nap(40)})", f"b | {MINUS['test']}"
        self.expect(1, [f"noticed a | {MINUS['test']} (too long)", f"RED: ends with too long and not with failed: {line}",
                        f"RED: ends with failed and not with too long: c | {MINUS['test']}", "1 of 3 planted mistakes are noticed"],
                    [entry("a", new=long, ends_with="too long"), entry("b", new=long), entry("c", ends_with="too long")], "--seconds", "2")
        slow = {"sums/add.py": ADD.replace("return one + two", f"return subprocess.run({nap(3)}) and one + two")}  # it would pass then
        self.expect(1, [f"RED: ends with too long without a mistake: {MINUS['test']}"], [MINUS], "--seconds", "2", files=slow)
        self.assertEqual((count_naps(40), count_naps(3)), (0, 0))

    def test_a_name_with_a_line_break(self):
        self.expect(0, [f"noticed a\\n::error::b | {MINUS['test']}", "1 of 1 planted mistakes are noticed"], [entry("a\n::error::b")])


class TheLists(Planted):
    def refused(self, line, entries, files=()):
        with self.subTest(entries=str(entries)[-200:], files=files):
            self.expect(1, [line], entries, files=files)
            self.assertEqual(self.ran(), [])

    def test_an_entry_that_is_not_right(self):
        changes = [{"more": "x"}, {"root": "true"}, {"folder": 5}, {"name": 5}, {"file": "/sums/add.py"}, {"file": "sums/../sums/add.py"},
                   {"folder": "/tmp"}, {"folder": ".."}, {"new": MINUS["old"]}, {"file": "sums/test_add.py"}, {"file": "add_test.py"},
                   {"file": "./tests/add.py"}, {"file": "a/Tests/Add.swift"}, {"file": f"./{LIST}"}, {"ends_with": "passed"},
                   {"ends_with": "skipped"}, {"ends_with": "no answer"}, {"ends_with": 5}, {"name": ONCE["name"]}]
        missing = {field: value for field, value in MINUS.items() if field != "old"}
        for wrong in "no object", missing, *(MINUS | change for change in changes):
            self.refused(f"{REFUSED}, entry 2", [ONCE, wrong, "no object"])  # the first one that is wrong
        for field, twice in ('"name": "minus"', '"name": "minus"'), ('"new": "one - two"', '"new": "0"'):
            self.refused(f"{REFUSED}, entry 2", json.dumps([ONCE, MINUS]).replace(field, f"{twice}, {field}"))

    def test_a_list_that_is_not_right(self):
        for text in "{ not json", "[" * 100000, '{"a": 1}', "[]":
            self.refused(REFUSED, text)
        for name in ".github/planted/list.txt", ".github/planted/more/list.json", ".github/planted":
            self.refused(f"RED: {name} is not a valid list in HEAD", None, {name: [MINUS], PROTECTED: f'files = ["{name}"]'})

    def test_a_list_that_is_a_link_or_another_repository(self):
        """Nobody would protect the file behind it."""
        (self.repo / ".github/planted").mkdir(parents=True)
        (self.repo / LIST).symlink_to("../../list.json")
        self.refused(REFUSED, None, {"list.json": [MINUS]})
        self.git("update-index", "--cacheinfo", f"160000,{self.git('rev-parse', 'HEAD').strip()},{LIST}")
        self.git("commit", "-q", "-m", "another repository")
        self.assertEqual(self.start(), (1, [REFUSED]))

    def test_a_list_that_nobody_protects(self):
        line = f"RED: {PROTECTED} does not name {LIST} in files"
        for page in None, "", "files = [", f'files = "{LIST}"', 'files = ["sums.json"]', f'more = ["{LIST}"]':
            self.refused(line, [MINUS], {PROTECTED: page})
        self.expect(1, [line, f"{REFUSED}, entry 1"], ["no object"], files={PROTECTED: None})

    def test_two_lists(self):
        more = ".github/planted/größe.json"
        page = {PROTECTED: f'files = ["{LIST}", "{more}"]'}
        want = [f"noticed minus | {MINUS['test']}", f"noticed only once | {ONCE['test']}", "2 of 2 planted mistakes are noticed"]
        self.expect(0, want, [ONCE], files=page | {more: [MINUS]})
        self.refused(f"{REFUSED}, entry 2", [ONCE, MINUS], page | {more: [TIMES | {"name": "minus"}]})  # two with one name

    def test_no_list(self):
        self.assertEqual(self.start(), (1, ["RED: git cannot read HEAD"]))  # there is no commit yet
        self.expect(0, ["no list of planted mistakes, because there is no .github/planted"], None, files={PROTECTED: None})

    def test_root_on_another_machine(self):
        """Also on one that belongs to somebody and is only called by GitHub."""
        for self.machine in {}, {"RUNNER_ENVIRONMENT": "self-hosted"}:
            self.refused("RED: root is only for machines of GitHub: minus", [ONCE, MINUS | {"root": True}, TIMES | {"root": True}])


if __name__ == "__main__":
    unittest.main()
