"""What does planted.py say? Each test makes a small repository and starts the program in it."""
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import planted

SCRIPT = Path(planted.__file__).resolve()
# Nothing of this computer comes in: no setting of git, and no name. No test may see the token.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GITHUB_TOKEN": "played"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
LIST, PROTECTED = ".github/planted/sums.json", ".github/protected.toml"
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
    machines = {},  # the environment of each machine where the program is started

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
        """A path becomes a link to there, None is a file that is not there, and what is no text goes there as JSON."""
        for name, content in files.items():
            path = self.repo / name
            if content is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, Path):
                path.symlink_to(content)
            elif content is not None:
                path.write_text(content if isinstance(content, str) else json.dumps(content))

    def commit(self, entries, files=()):
        """The program, its tests, this list, the page that protects it, and these files. What was in the last commit is gone."""
        self.git("rm", "-rfq", "--ignore-unmatch", ".")
        tests = TESTS.replace("RAN", repr(str(self.outside / "ran")))
        self.write({"sums/add.py": ADD, "sums/test_add.py": tests, LIST: entries, PROTECTED: f'files = ["{LIST}"]'} | dict(files))
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def start(self, *words, folder=".", watch=int):
        """How the program ends, and the lines that it has said. That has to be the same on all machines."""
        answers = [self.start_on(machine, words, folder, watch) for machine in self.machines]
        self.assertEqual(answers[1:], answers[:-1])
        return answers[0]

    def start_on(self, machine, words, folder, watch):
        """No temporary folder may stay. `watch` is called while the program runs."""
        (self.outside / "ran").unlink(missing_ok=True)
        environment = ENVIRONMENT | {"TMPDIR": str(self.temporary)} | machine
        with subprocess.Popen([sys.executable, "-I", HERE / "planted.py", *words], cwd=self.repo / folder, env=environment, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            while process.poll() is None:
                watch()
                time.sleep(0.02)
            lines, errors = process.stdout.read().splitlines(), process.stderr.read()
        some_ran = any(" without a mistake: " in line or line.endswith(" are noticed") for line in lines)
        self.assertEqual((errors if some_ran else "", list(self.temporary.iterdir())), ("", []))
        self.assertNotIn("Traceback", errors)
        # The local room notice can precede a list or HEAD refusal. It remains mandatory
        # for a local test run and forbidden on every other machine.
        if machine:
            self.assertNotIn(NO_ROOMS, lines)
        elif some_ran:
            self.assertIn(NO_ROOMS, lines)
        return process.returncode, [line for line in lines if line != NO_ROOMS]

    def expect(self, code, lines, entries, *words, files=()):
        self.commit(entries, files)
        self.assertEqual(self.start(*words), (code, lines))

    def ran(self):
        """The names of the tests that have run since the last start, in their order."""
        path = self.outside / "ran"
        return path.read_text().split() if path.exists() else []

    def assert_undeclared(self, line, name, test):
        """The CLI hides unreviewed exception details, but must still declare this entry red."""
        prefix = "RED: inconclusive or undeclared outcome "
        suffix = f": {name} | {test}".replace("\n", "\\n")
        self.assertTrue(line.startswith(prefix), line)
        self.assertTrue(line.endswith(suffix), line)
        self.assertGreater(len(line), len(prefix) + len(suffix), line)


class TheAnswer(Planted):
    def test_noticed_and_not_noticed(self):
        self.expect(1, [f"noticed minus | {MINUS['test']}",
                        f"RED: inconclusive or undeclared outcome passed in finished: times two | {TIMES['test']}"],
                    [MINUS, TIMES, ONCE])
        self.assertEqual(self.ran(), ["add", "double", "double", "add", "double"])
        want = [f"noticed minus | {MINUS['test']}", f"noticed only once | {ONCE['test']}",
                "2 of 2 planted mistakes are noticed"]
        self.expect(0, want, [MINUS, ONCE])
        self.assertEqual(self.start(folder="sums"), (0, want))

    def test_cannot_be_planted(self):
        cases = {"several": {"old": "one"}, "two that overlap": {"file": "words", "old": "aa"},
                 "nowhere": {"old": "three"}, "no text": {"old": "\ud800"}, "gone": {"file": "sums/gone"},
                 "no name": {"file": "sums\0"}, "no Python": {"new": "one +"}}
        for name, changes in cases.items():
            with self.subTest(name=name):
                self.expect(1, [f"RED: cannot be planted: {name}"],
                            [MINUS | changes | {"name": name}, ONCE], files={"words": "aaa"})
                self.assertEqual(self.ran(), ["add", "double"])
        self.expect(0, [f"noticed only once | {ONCE['test']}", "1 of 1 planted mistakes are noticed"], [ONCE])

    def test_how_a_test_can_end(self):
        """Each independently witnessed non-body outcome must fail closed."""
        cases = {
            "raise KeyError": "exception in body",
            "raise __import__('unittest').SkipTest": "inconclusive in body",
            "__import__('sys').exit()": "inconclusive",
            "raise KeyboardInterrupt": "inconclusive",
            "__import__('os')._exit(0)": "inconclusive",
            "__import__('os').kill(__import__('os').getpid(), 9)": "inconclusive",
            "return 0\nraise KeyError": "inconclusive",
        }
        for change, category in cases.items():
            with self.subTest(change=change):
                self.commit([entry("mutation", "return one + two", change)])
                code, lines = self.start()
                self.assertEqual(code, 1)
                self.assertEqual(len(lines), 1)
                self.assertNotIn("noticed mutation", lines[0])
                self.assertIn("RED: ", lines[0])
                self.assertIn(category, lines[0])
                self.assertTrue(lines[0].endswith(f"mutation | {MINUS['test']}"))
        parts, before = "sums.test_add.Parts.test_parts", "sums.test_add.Before.test_nothing"
        # Strict witness rejects a subtest-only failure rather than attributing it to a completed plain body.
        self.expect(1, [f"RED: inconclusive or undeclared outcome inconclusive in body: parts | {parts}"],
                    [entry("parts", test=parts)])
        for label, e in (("both", entry("both", new="{3: 0}[two]", test=parts)),
                         ("before", entry("before", test=before))):
            self.commit([e])
            code, lines = self.start()
            self.assertEqual(code, 1)
            self.assertEqual(len(lines), 1)
            self.assertTrue(lines[0].startswith("RED: inconclusive"), lines)
            self.assertTrue(lines[0].endswith(f"{label} | {e['test']}"), lines)

    def test_another_end_that_the_entry_names(self):
        reviewed = {"exception": "builtins.KeyError", "message": "", "review": "review/another-end"}
        for label, new, expected in (
            ("a", "raise KeyError", f"noticed a | {MINUS['test']} (builtins.KeyError)"),
            ("b", "raise ValueError", f"RED: inconclusive or undeclared outcome exception in body: b | {MINUS['test']}"),
            ("c", "return one - two", f"RED: inconclusive or undeclared outcome failed in body: c | {MINUS['test']}"),
            ("d", "raise KeyError('other')", f"RED: inconclusive or undeclared outcome exception in body: d | {MINUS['test']}")):
            with self.subTest(label=label):
                self.expect(0 if label == "a" else 1,
                            [expected, "1 of 1 planted mistakes are noticed"] if label == "a" else [expected],
                            [entry(label, "return one + two", new, ends_with=reviewed)])
                self.assertEqual(self.ran(), ["add", "add"])

    def test_without_a_mistake_it_has_to_pass(self):
        times = {"sums/add.py": ADD.replace("one + two", "one * two")}
        self.expect(1, [f"RED: baseline is not exactly one completed successful test: {ONCE['test']}"],
                    [ONCE, MINUS], files=times)
        self.assertEqual(self.ran().count("double"), 1)
        cases = ["sums.test_add.Add", "sums.test_add.Add.nobody", "sums.add", "sums.gone",
                 "", "sums.test_add.Parts.test_skipped", "\0"]
        for test in cases:
            with self.subTest(test=test):
                wrong = MINUS | {"test": test}
                self.commit([wrong])
                code, lines = self.start()
                self.assertEqual(code, 1)
                self.assertEqual(len(lines), 1)
                if planted.dotted(test):
                    self.assertEqual(lines, [f"RED: baseline is not exactly one completed successful test: {test}"])
                else:
                    self.assertEqual(lines, [f"RED: {LIST} is not a valid list in HEAD, entry 1"])
                self.assertEqual(self.ran(), [])
        self.expect(1, [f"RED: baseline is not exactly one completed successful test: {MINUS['test']}"],
                    [MINUS | {"folder": "gone"}])
        self.assertEqual(self.ran(), [])

    def test_too_long(self):
        long = f"subprocess.run({nap(40)})"
        for label in ("a", "b"):
            with self.subTest(label=label):
                self.commit([entry(label, new=long)])
                code, lines = self.start("--seconds", "2")
                self.assertEqual(code, 1)
                self.assertEqual(len(lines), 1)
                self.assertTrue(lines[0].startswith("RED: inconclusive"), lines)
                self.assertTrue(lines[0].endswith(f"{label} | {MINUS['test']}"), lines)
                self.assertEqual(count_naps(40), 0)
        slow = {"sums/add.py": ADD.replace("return one + two", f"return subprocess.run({nap(3)}) and one + two")}
        self.expect(1, [f"RED: baseline is not exactly one completed successful test: {MINUS['test']}"],
                    [MINUS], "--seconds", "2", files=slow)
        self.assertEqual(count_naps(3), 0)

    def test_a_name_with_a_line_break(self):
        self.expect(0, [f"noticed a\\n::error::b | {MINUS['test']}", "1 of 1 planted mistakes are noticed"], [entry("a\n::error::b")])


class Narrow(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for args in (["init", "-q"], ["config", "user.name", "QA Fixture"], ["config", "user.email", "fixture@example.invalid"]):
            subprocess.run(["git", *args], cwd=self.root, check=True)
        (self.root / "plain.txt").write_bytes(b"fixture\r\n")
        subprocess.run(["git", "add", "plain.txt"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "fixture"], cwd=self.root, check=True)
        self.env = {k: v for k, v in os.environ.items() if k not in ("CI", "GITHUB_ACTIONS", "RUNNER_ENVIRONMENT")}

    def entry(self, *args, **changes):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.root, env=self.env | changes,
                              capture_output=True, text=True, timeout=10)

    def test_local_no_list_green(self):
        r = self.entry()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

    def test_ci_presence_false_empty(self):
        for name in ("CI", "GITHUB_ACTIONS", "RUNNER_ENVIRONMENT"):
            for value in ("", "false", "0", "self-hosted"):
                with self.subTest(name=name, value=value):
                    r = self.entry(**{name: value})
                    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                    self.assertIn("RED", r.stdout)

    def test_invalid_budget(self):
        for x in ("nan", "inf", "-inf", "0", "-1"):
            with self.subTest(x=x):
                r = self.entry("--seconds=" + x)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("finite and positive", r.stdout)

    def test_cleanup_denied(self):
        p = Mock()
        p.poll.return_value = None
        p.pid = 999999
        with patch.object(planted.os, "killpg", side_effect=PermissionError):
            with self.assertRaises(planted.CleanupError):
                planted.stop(p)
        p.kill.assert_called_once()
        p.wait.assert_called_once_with(timeout=2)
        p.stdout.close.assert_called_once()

    def test_hosted_cleanup_rejected_mock(self):
        p = Mock()
        p.poll.return_value = None
        p.pid = 999999
        with patch.object(planted.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "sudo")) as run:
            with self.assertRaises(planted.CleanupError):
                planted.stop(p, rooms=True)
        self.assertTrue(run.call_args.kwargs["check"])
        p.kill.assert_called_once()
        p.wait.assert_called_once_with(timeout=2)

    def test_failed_after_copy_not_tested(self):
        flag = threading.Event()
        tree = Mock()

        def copy(top, limit):
            top.mkdir()
            flag.set()

        tree.checkout.side_effect = copy
        with patch.object(planted, "run_test") as run:
            self.assertEqual(planted.try_entry({}, tree, 1, False, False, flag), planted.INCONCLUSIVE)
            run.assert_not_called()

    def test_failed_after_mutation_not_tested(self):
        flag = threading.Event()
        tree = Mock()
        tree.checkout.side_effect = lambda top, limit: top.mkdir()

        def plant(*args):
            flag.set()
            return True

        with patch.object(planted, "plant_mistake", side_effect=plant), patch.object(planted, "run_test") as run:
            self.assertEqual(planted.try_entry({}, tree, 1, False, True, flag), planted.INCONCLUSIVE)
            run.assert_not_called()

    def test_real_copy_timeout_is_never_expected_timeout(self):
        flag = threading.Event()
        tree = Mock()

        def copy(top, limit):
            top.mkdir()
            raise TimeoutError("fixture")

        tree.checkout.side_effect = copy
        with patch.object(planted, "run_test") as run:
            self.assertEqual(planted.try_entry({"ends_with": "too long"}, tree, 1, False, True, flag), planted.INCONCLUSIVE)
            run.assert_not_called()
        self.assertTrue(flag.is_set())


CASES = '''
import unittest
class DomainError(Exception): pass
class Deadline(TimeoutError): pass
class AssertionError(Exception): pass
class OK(unittest.TestCase):
    def test_one(self): self.assertEqual(1,1)
    def test_fail(self): self.assertEqual(1,2)
    def test_semantic(self): raise DomainError("exact")
    def test_timeout(self): raise Deadline("exact")
    def test_fake(self): raise AssertionError("exact")
    @unittest.skip("skip")
    def test_skip(self): pass
    @unittest.expectedFailure
    def test_expected(self): self.fail("expected")
    @unittest.expectedFailure
    def test_unexpected(self): pass
class Setup(unittest.TestCase):
    def setUp(self): self.fail("before")
    def test_one(self): pass
class Tear(unittest.TestCase):
    def tearDown(self): self.skipTest("after")
    def test_one(self): self.fail("body")
class Clean(unittest.TestCase):
    def test_one(self):
        self.addCleanup(self.skipTest, "after")
        self.fail("body")
class Extra(unittest.TestCase):
    def tearDown(self): raise DomainError("teardown")
    def test_one(self): self.fail("body")
class Async(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self): self.fail("async before")
    async def test_one(self): pass
class AsyncTear(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self): self.skipTest("async after")
    async def test_one(self): self.fail("body")
class ClassSetup(unittest.TestCase):
    @classmethod
    def setUpClass(cls): raise DomainError("class setup")
    def test_one(self): pass
class ClassTear(unittest.TestCase):
    @classmethod
    def tearDownClass(cls): raise DomainError("class teardown")
    def test_one(self): self.fail("body")
class Multiple(unittest.TestCase):
    def test_one(self): pass
    def test_two(self): pass
Alias = OK
'''


class Witness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(self.tmp.name)
        (self.top / "cases.py").write_text(textwrap.dedent(CASES))

    def entry(self, name, ends="failed"):
        return {"test": name, "ends_with": ends, "folder": "", "root": False, "name": "fixture"}

    def run_case(self, name, ends="failed"):
        e = self.entry(name, ends)
        return planted.run_test(e, self.top, 2, False), e

    def test_positive_baseline(self):
        r, e = self.run_case("cases.OK.test_one")
        self.assertTrue(planted.passed(r, e), r)

    def test_positive_assertion(self):
        r, e = self.run_case("cases.OK.test_fail")
        self.assertTrue(planted.noticed(r, e), r)

    def test_semantic_exact(self):
        r, e = self.run_case("cases.OK.test_semantic", {"exception": "cases.DomainError", "message": "exact", "review": "review/a"})
        self.assertTrue(planted.noticed(r, e), r)
        for t, m in [("another.DomainError", "exact"), ("cases.DomainError", "wrong")]:
            self.assertFalse(planted.noticed(r, self.entry(e["test"], {"exception": t, "message": m, "review": "review/a"})))

    def test_operational_subclass(self):
        r, e = self.run_case("cases.OK.test_timeout", {"exception": "cases.Deadline", "message": "exact", "review": "review/a"})
        self.assertFalse(planted.noticed(r, e), r)

    def test_fake_assertion(self):
        r, e = self.run_case("cases.OK.test_fake")
        self.assertFalse(planted.noticed(r, e), r)

    def test_bad_phases(self):
        for label in ("Setup", "Tear", "Clean", "Extra", "Async", "AsyncTear", "ClassSetup", "ClassTear"):
            with self.subTest(label=label):
                r, e = self.run_case(f"cases.{label}.test_one")
                self.assertFalse(planted.noticed(r, e), r)
                self.assertFalse(planted.passed(r, e), r)

    def test_skip_expected_unexpected(self):
        for name in ("test_skip", "test_expected", "test_unexpected"):
            with self.subTest(name=name):
                r, e = self.run_case("cases.OK." + name)
                self.assertFalse(planted.noticed(r, e), r)
                self.assertFalse(planted.passed(r, e), r)

    def test_invalid_identity(self):
        for name in ("cases.Alias.test_one", "cases.Multiple", "cases.nothing", "bad-id", "cases"):
            with self.subTest(name=name):
                r, e = self.run_case(name)
                self.assertFalse(planted.passed(r, e), r)
                self.assertFalse(planted.noticed(r, e), r)

    def test_legacy_and_missing_review(self):
        e = {"file": "src.py", "test": "cases.OK.test_semantic", "name": "fixture", "old": "before", "new": "after"}
        for end in ("KeyError", "too long", {"exception": "cases.DomainError", "message": "exact", "review": ""},
                    {"exception": "cases.DomainError", "message": "exact"}):
            self.assertFalse(planted.is_right(e | {"ends_with": end}))
        self.assertTrue(planted.is_right(e | {"ends_with": {"exception": "cases.DomainError", "message": "exact", "review": "review/a"}}))

    def test_report_framing(self):
        name = "cases.OK.test_one"
        r, e = self.run_case(name)
        raw = json.dumps(r, separators=(",", ":")).encode()
        self.assertIsNotNone(planted.parse_report(raw + b"\n", 0, name))
        for bad in (raw, raw + b"\n\n", b" " + raw + b"\n", raw + b" \n", b"\xff\n",
                    raw.replace(b'"version":1', b'"version":1,"version":1') + b"\n",
                    raw.replace(b'"exception_message":null', b'"exception_message":{"x":1,"x":2}') + b"\n",
                    raw.replace(b'"version":1', b'"version":true') + b"\n"):
            self.assertIsNone(planted.parse_report(bad, 0, name))
        self.assertIsNone(planted.parse_report(raw + b"\n", 1, name))

    def test_oversize_timeout_and_crash(self):
        e = self.entry("cases.OK.test_one")
        for code in ('import os;os.write(1,b"x"*16385)', 'import time;time.sleep(10)', 'import os;os._exit(5)'):
            with self.subTest(code=code), patch.object(planted, "RUNNER", code):
                result = planted.run_test(e, self.top, .3, False)
                self.assertFalse(planted.passed(result, e), result)
                self.assertFalse(planted.noticed(result, e), result)

    def test_descendant_holds_pipe(self):
        e = self.entry("cases.OK.test_one")
        code = ("import subprocess,sys,pathlib;"
                "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']);"
                "pathlib.Path('child.pid').write_text(str(p.pid))")
        started = time.monotonic()
        with patch.object(planted, "RUNNER", code):
            result = planted.run_test(e, self.top, .5, False)
        self.assertFalse(planted.passed(result, e), result)
        self.assertFalse(planted.noticed(result, e), result)
        self.assertLess(time.monotonic() - started, 4)
        pid = int((self.top / "child.pid").read_text())
        stat = Path(f"/proc/{pid}/stat")

        def gone():
            try:
                return not stat.exists() or stat.read_text().split(") ", 1)[1][0] == "Z"
            except FileNotFoundError:
                return True

        # Do not demand that the next scheduler tick has already reaped the child.
        # The wait shares the original four-second budget; a live child after it is
        # a source cleanup defect, not a reason to relax the run_test deadline.
        deadline = started + 4
        while not gone() and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertTrue(gone(), f"descendant {pid} is still running after cleanup")

    def test_end_to_end_git_mutation(self):
        for args in (["init", "-q"], ["config", "user.name", "QA Fixture"], ["config", "user.email", "fixture@example.invalid"]):
            subprocess.run(["git", *args], cwd=self.top, check=True)
        (self.top / "source.py").write_text("value = 1\n")
        (self.top / "test_src.py").write_text(
            "import unittest\nfrom source import value\nclass Case(unittest.TestCase):\n"
            "    def test_value(self): self.assertEqual(value,1)\n")
        folder = self.top / ".github/planted"
        folder.mkdir(parents=True)
        (folder / "fixture.json").write_text(json.dumps([
            {"file": "source.py", "test": "test_src.Case.test_value", "name": "mutation", "old": "value = 1", "new": "value = 2"}]))
        (self.top / ".github/protected.toml").write_text('files = [".github/planted/fixture.json"]\n')
        subprocess.run(["git", "add", "."], cwd=self.top, check=True)
        subprocess.run(["git", "commit", "-qm", "fixture"], cwd=self.top, check=True)
        env = {k: v for k, v in os.environ.items() if k not in ("CI", "GITHUB_ACTIONS", "RUNNER_ENVIRONMENT")}
        run = subprocess.run([sys.executable, str(SCRIPT), "--seconds", "5"], cwd=self.top, env=env,
                             capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("1 of 1 planted mistakes are noticed", run.stdout)


if __name__ == "__main__":
    unittest.main()
