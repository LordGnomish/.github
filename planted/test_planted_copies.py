"""Where and how does planted.py run the tests? In copies of HEAD, in the right folder, with sudo when asked, and four at a time."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Nothing of this computer comes in: no setting of git, and no name.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
TEST = "test_value.Value.test_value"
VALUE = """def get():
    return 1
"""
# The import works only in the folder of this file.
TESTS = """import unittest

import value


class Value(unittest.TestCase):
    def test_value(self):
        self.assertEqual(value.get(), 1)
"""
# A played sudo: it writes down its words in one line, takes the -n away and starts the rest. The numbers of processes stay the same.
SUDO = """#!/bin/sh
printf '%s\\n' "$*" >> "LOG"
shift
exec "$@"
"""


def entry(name="two", new="return 2", folder="one", **more):
    """A mistake in FOLDER/value.py that its test notices."""
    return {"file": f"{folder}/value.py", "test": TEST, "name": name, "old": "return 1", "new": new, "folder": folder} | more


def is_running(pid):
    """A process that has ended, but that nobody has asked about yet, counts as gone."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):
        return False


class Copies(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.outside = Path(folder.name)
        self.repo = self.outside / "repo"
        self.temporary = self.outside / "temporary"
        self.programs = self.outside / "programs"
        for path in self.repo, self.temporary, self.programs:
            path.mkdir()
        sudo = self.programs / "sudo"
        sudo.write_text(SUDO.replace("LOG", str(self.outside / "log")))
        sudo.chmod(0o755)
        self.git("init", "-q", "-b", "main")

    def git(self, *words):
        return subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True, text=True).stdout

    def write(self, files):
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)

    def commit(self, entries, files=()):
        """one/value.py, its test, this list and these files in a first commit, so nothing was there before."""
        self.write({"one/value.py": VALUE, "one/test_value.py": TESTS, ".github/planted.json": json.dumps(entries)} | dict(files))
        self.git("update-ref", "-d", "HEAD")
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def start(self, *words):
        """Starts the program, and gives back how it ends and the lines that it has said. No temporary folder may stay."""
        environment = ENVIRONMENT | {"TMPDIR": str(self.temporary), "PATH": f"{self.programs}:{ENVIRONMENT['PATH']}"}
        environment["RUNNER_ENVIRONMENT"] = "github-hosted"
        command = [sys.executable, "-I", HERE / "planted.py", *words]
        done = subprocess.run(command, cwd=self.repo, env=environment, capture_output=True, text=True, timeout=60, check=False)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(list(self.temporary.iterdir()), [])
        return done.returncode, done.stdout.splitlines()

    def asked_sudo(self):
        """The words of each call of sudo, one line for each."""
        path = self.outside / "log"
        return path.read_text().splitlines() if path.exists() else []


# Two value.py files whose get() a mistake can turn into a call of slow().
SLOW = """import os
import time


def slow(folder):
    with open(os.path.join(folder, "pid"), "w") as file:
        file.write(str(os.getpid()))
    time.sleep(40)


def get():
    return 1
"""
TIMING = """import os
import time


def slow(folder):
    began = time.time()
    time.sleep(2)
    with open(os.path.join(folder, "times"), "a") as file:
        file.write(f"{began} {time.time()}\\n")


def get():
    return 1
"""
# Tests that want the same port.
PORTS = """import socket
import time
import unittest


class Port(unittest.TestCase):
    def test_one(self):
        with socket.create_server(("127.0.0.1", NUMBER)):
            time.sleep(2)

    test_two = test_one
"""
# This test looks at its copy: a link, a file that may start, and line ends of its own. A mistake may change the first word.
LOOKS = """import os
import unittest
from pathlib import Path


class Value(unittest.TestCase):
    def test_value(self):
        self.assertTrue(Path("link").is_symlink())
        self.assertTrue(os.access("tool", os.X_OK))
        self.assertIn(Path("lines").read_bytes(), (b"a word\\r\\nor two\\r\\n", b"no word\\r\\nor two\\r\\n"))
"""


def leaves(path):
    """A mistake that starts a child, writes its number down and ends at once."""
    return f"return print(__import__('subprocess').Popen(['sleep', '40']).pid, file=open({str(path)!r}, 'w'))"


def is_gone(pid):
    """Is this process gone? It gets five seconds for that."""
    end = time.monotonic() + 5
    while is_running(pid) and time.monotonic() < end:
        time.sleep(0.1)
    return not is_running(pid)


class TheRuns(Copies):
    def test_folder(self):
        self.commit([entry()])
        self.assertEqual(self.start(), (0, [f"noticed two | {TEST}", "1 of 1 planted mistakes are noticed"]))
        plain = entry()
        del plain["folder"]
        self.commit([plain])
        self.assertEqual(self.start(), (1, [f"RED: not green without a mistake: {TEST}"]))

    def test_another_folder_is_another_test(self):
        entries = [entry(name="one"), entry(name="two", folder="two")]
        self.commit(entries, files={"two/value.py": VALUE, "two/test_value.py": TESTS})
        want = [f"noticed one | {TEST}", f"noticed two | {TEST}", "2 of 2 planted mistakes are noticed"]
        self.assertEqual(self.start(), (0, want))
        for order in entries, entries[::-1]:
            with self.subTest(first=order[0]["name"]):
                self.commit(order, files={"two/value.py": "def get():\n    return 2\n"})
                self.assertEqual(self.start(), (1, [f"RED: not green without a mistake: {TEST}"]))

    def test_root(self):
        entries = [entry(name="root", root=True), entry(name="plain"), entry(name="no", root=False)]
        self.commit(entries)
        want = [f"noticed {name} | {TEST}" for name in ("root", "plain", "no")] + ["3 of 3 planted mistakes are noticed"]
        self.assertEqual(self.start(), (0, want))
        line = f"-n {sys.executable} -B -m unittest {TEST}"
        self.assertEqual(self.asked_sudo(), [line, line])

    def test_sudo_kill(self):
        self.commit([entry(name="slow", new=f"slow({str(self.outside)!r})", root=True)], files={"one/value.py": SLOW})
        want = [f"noticed slow | {TEST} (too long)", "1 of 1 planted mistakes are noticed"]
        self.assertEqual(self.start("--seconds", "2"), (0, want))
        pid = int((self.outside / "pid").read_text())
        self.assertEqual(self.asked_sudo()[-1], f"-n kill -KILL -- -{pid}")
        self.assertTrue(is_gone(pid))

    def test_only_head_counts(self):
        self.commit([entry()])
        for name in "one/value.py", "one/test_value.py", "one/unittest.py", ".github/planted.json":
            with self.subTest(changed=name):
                self.write({name: "[]" if name.endswith(".json") else "broken("})
                self.assertEqual(self.start(), (0, [f"noticed two | {TEST}", "1 of 1 planted mistakes are noticed"]))
                self.git("checkout", "-q", ".")
                self.git("clean", "-q", "-fd")

    def test_repository_stays(self):
        slow = f"slow({str(self.outside)!r})"
        entries = [entry(name="noticed"), entry(name="absent", old="return 9"),
                   entry(name="slow", new=slow), entry(name="quiet", new="return 1  # planted")]
        self.commit(entries, files={"one/value.py": SLOW})
        self.write({"one/value.py": SLOW + "\n", "one/new.py": "x = 1\n", "one/added.py": "x = 1\n"})
        self.git("add", "one/added.py")
        before = self.git("status", "--porcelain")
        want = [f"noticed noticed | {TEST}", "RED: cannot be planted: absent",
                f"noticed slow | {TEST} (too long)", f"RED: nobody notices: quiet | {TEST}",
                "2 of 4 planted mistakes are noticed"]
        self.assertEqual(self.start("--seconds", "2"), (1, want))
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual((self.repo / "one/value.py").read_text(), SLOW + "\n")

    def test_four_at_a_time(self):
        entries = [entry(name=f"n{i}", new=f"slow({str(self.outside)!r})") for i in range(5)]
        self.commit(entries, files={"one/value.py": TIMING})
        want = [f"noticed n{i} | {TEST}" for i in range(5)] + ["5 of 5 planted mistakes are noticed"]
        self.assertEqual(self.start(), (0, want))
        times = [tuple(map(float, line.split())) for line in (self.outside / "times").read_text().splitlines()]
        most = max(sum(began <= moment < ended for began, ended in times) for moment, _ in times)
        self.assertEqual(most, 4)

    def test_the_same_port(self):
        """Each of them is green alone, but not beside the other one or itself. Later that would look as if it had noticed something."""
        with socket.create_server(("127.0.0.1", 0)) as server:
            tests = PORTS.replace("NUMBER", str(server.getsockname()[1]))
        one, two = "test_port.Port.test_one", "test_port.Port.test_two"
        for pair in (one, two), (one, one):
            with self.subTest(pair=pair):
                entries = [entry(name=name, test=test) for name, test in zip(("first", "second"), pair)]
                self.commit(entries, files={"one/test_port.py": tests})
                self.assertIn(self.start(), [(1, [f"RED: not green without a mistake: {test}"]) for test in pair])


class TheCopy(Copies):
    def test_it_has_everything_and_only_one_place_changes(self):
        self.write({"one/tool": "", ".gitattributes": "lines export-ignore\n", ".git/info/sparse-checkout": "/one/value.py\n"})
        (self.repo / "one/tool").chmod(0o755)
        (self.repo / "one/link").symlink_to("lines")
        files = {"one/lines": "a word\r\nor two\r\n", "one/test_value.py": LOOKS}  # this is no Python, and it does not have to be
        self.commit([entry(file="one/lines", old="a", new="no")], files=files)
        self.git("config", "core.sparseCheckout", "true")
        self.assertEqual(self.start(), (1, [f"RED: nobody notices: two | {TEST}", "0 of 1 planted mistakes are noticed"]))

    def test_a_link_that_leads_out(self):
        other = self.outside / "other"
        other.mkdir()
        (other / "value.py").write_text(VALUE)
        (other / "test_value.py").write_text(TESTS)
        (self.repo / "out").symlink_to(other)
        self.commit([entry(file="out/value.py"), entry(name="good")])
        want = ["RED: cannot be planted: two", f"noticed good | {TEST}", "1 of 2 planted mistakes are noticed"]
        self.assertEqual(self.start(), (1, want))
        self.assertEqual((other / "value.py").read_text(), VALUE)
        self.commit([entry(file="one/value.py", folder="out")])
        self.assertEqual(self.start(), (1, [f"RED: not green without a mistake: {TEST}"]))

    def test_a_list_that_is_a_link(self):
        """Otherwise a change of the file behind it could take entries away, and nothing would compare them."""
        self.commit([entry()])
        listed = self.repo / ".github/planted.json"
        listed.rename(self.repo / "list.json")
        listed.symlink_to("../list.json")
        self.git("add", "--all")
        self.git("commit", "-q", "-m", "the list is a link")
        self.assertEqual(self.start(), (1, ["RED: .github/planted.json is not a valid list in HEAD"]))

    def test_what_a_test_leaves(self):
        """It ends at once, but its child goes on, and it has made a temporary folder that nobody takes away."""
        self.commit([entry(new=f"__import__('tempfile').mkdtemp()\n    {leaves(self.outside / 'child')}")])
        self.assertEqual(self.start(), (0, [f"noticed two | {TEST}", "1 of 1 planted mistakes are noticed"]))
        self.assertTrue(is_gone(int((self.outside / "child").read_text())))

    def test_the_real_sudo(self):
        """It needs a sudo that asks for no password, as on a machine of GitHub. A folder of root and a child of root go away too."""
        (self.programs / "sudo").unlink()
        slow = SLOW.replace("    time", "    os.makedirs('left/deep')\n    time")
        mistakes = {"slow": f"slow({str(self.outside)!r})", "quick": leaves(self.outside / "child")}
        self.commit([entry(name, new, root=True) for name, new in mistakes.items()], files={"one/value.py": slow})
        want = [f"noticed slow | {TEST} (too long)", f"noticed quick | {TEST}", "2 of 2 planted mistakes are noticed"]
        self.assertEqual(self.start("--seconds", "2"), (0, want))
        for name in "pid", "child":
            self.assertTrue(is_gone(int((self.outside / name).read_text())))
