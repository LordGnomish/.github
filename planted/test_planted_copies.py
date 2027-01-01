"""Where do the tests run? In copies of HEAD, and on a machine of GitHub in rooms. Here sudo may not ask for a password."""
import os
import time
import unittest
from pathlib import Path

from test_planted import ADD, ENVIRONMENT, LIST, MINUS, PROTECTED, TESTS, TIMES, Planted, count_naps, entry, nap

ROOMS, ONE = {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted"}, "1 of 1 planted mistakes are noticed"
# A test that looks at the place where it is. Its lines hold with the mistake and without it, and only then the last one can fail.
LOOK = """import errno
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from sums import add


class Look(unittest.TestCase):
    def test_look(self):
        LINES
        self.assertEqual(add.add(2, 3), 5)
"""


def looks(*lines):
    return LOOK.replace("LINES", "\n        ".join(lines))


class Looks(Planted):
    def look(self, *lines, **more):
        self.commit([entry("look", test="look.Look.test_look", **more)], {"look.py": looks(*lines)})
        self.assertEqual(self.start(), (0, ["noticed look | look.Look.test_look", ONE]))


class TheCopy(Looks):
    machines = {}, ROOMS

    def test_only_head_counts(self):
        self.commit([MINUS])
        for name in "sums/add.py", "sums/test_add.py", "unittest.py", LIST, PROTECTED:
            for words in ("status",), ("add", "--all"):  # changed in the folder, and then in the index too
                with self.subTest(changed=name, git=words):
                    self.write({name: "broken("})
                    self.git(*words)
                    self.assertEqual(self.start(), (0, [f"noticed minus | {MINUS['test']}", ONE]))
            self.git("reset", "-q", "--hard")

    def test_the_repository_stays(self):
        self.commit([MINUS, TIMES, entry("nowhere", "three")])
        self.write({"sums/add.py": ADD + "\n", "sums/new.py": ""})
        before = {path: path.lstat().st_mtime_ns for path in self.repo.rglob("*")}
        self.assertEqual(self.start()[1][-1], "1 of 3 planted mistakes are noticed")
        self.assertEqual({path: path.lstat().st_mtime_ns for path in self.repo.rglob("*")}, before)

    def test_it_has_everything_and_only_one_place_changes(self):
        """The file with the mistake is no Python, and has line ends of its own. Nothing else is there, not even a __pycache__."""
        self.write({"tool": "", "words": "a word\r\nor two\r\n", "link": Path("words"), "lines": "$Id$\n"})
        self.write({".gitattributes": "words export-ignore\nlines text eol=crlf ident\n"})
        (self.repo / "tool").chmod(0o755)
        self.look("self.assertEqual({*os.listdir()}, {'.gitattributes', '.github', 'lines', 'link', 'look.py', 'sums', 'tool', 'words'})",
                  "self.assertTrue(Path('link').is_symlink() and os.access('tool', os.X_OK))",
                  "self.assertEqual(Path('lines').read_bytes(), b'$Id$\\n')",
                  "words = {b'a word\\r\\nor two\\r\\n': True, b'no word\\r\\nor two\\r\\n': False}",
                  "self.assertTrue(words[Path('words').read_bytes()])", file="words", old="a", new="no")
        self.write({".git/info/sparse-checkout": "/sums/add.py\n"})
        for setting in "core.sparseCheckout", "core.autocrlf":  # this repository shows only one file, and that one with other line ends
            self.git("config", setting, "true")
        self.assertEqual(self.start()[0], 0)

    def test_what_git_replace_has_put_there_does_not_count(self):
        self.commit([MINUS])
        for name in "sums/add.py", LIST, PROTECTED:
            self.git("replace", f"HEAD:{name}", "HEAD:sums/test_add.py")
        self.assertEqual(self.start(), (0, [f"noticed minus | {MINUS['test']}", ONE]))

    def test_another_repository_in_this_one(self):
        """It is no file, and its files are not here."""
        self.commit([entry("itself", file="other"), entry("in it", file="other/add.py"), MINUS])
        self.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},other")
        self.git("commit", "-q", "-m", "another repository")
        self.assertEqual(self.start(), (1, ["RED: cannot be planted: itself", "RED: cannot be planted: in it",
                                            f"noticed minus | {MINUS['test']}", "1 of 3 planted mistakes are noticed"]))

    def test_links_that_lead_out_or_to_a_test(self):
        self.write({"../other/sums/add.py": ADD, "../other/sums/test_add.py": TESTS.replace("RAN", "'ran'")})
        links = {"out": self.outside / "other", "a_test": Path("sums/test_add.py")}
        entries = [entry("out", file="out/sums/add.py"), entry("a test", "add.add(2, 3), 5", "add.add(2, 3), 6", file="a_test"), MINUS]
        self.expect(1, ["RED: cannot be planted: out", "RED: cannot be planted: a test", f"noticed minus | {MINUS['test']}",
                        "1 of 3 planted mistakes are noticed"], entries, files=links)
        self.assertEqual((self.outside / "other/sums/add.py").read_text(), ADD)
        self.expect(1, [f"RED: ends with no answer without a mistake: {MINUS['test']}"], [MINUS | {"folder": "out"}], files=links)

    def test_the_folder(self):
        part = entry("part", test="test_add.Add.test_add", file="part/add.py", folder="part")
        tests = TESTS.replace("from sums import", "import").replace("RAN", "'ran'")
        files = {"part/add.py": ADD, "part/test_add.py": tests, "part/unittest.py": "raise KeyError"}  # nobody imports that one
        self.expect(0, [f"noticed part | {part['test']}", ONE], [part], files=files)
        self.expect(1, [f"RED: ends with no test without a mistake: {part['test']}"], [part | {"folder": ""}], files=files)

    def test_what_a_test_leaves(self):
        """It ends at once, but its child goes on, and nobody takes its temporary folder away."""
        self.look(f"subprocess.Popen({nap(40)})", "tempfile.mkdtemp()")
        self.assertEqual(count_naps(40), 0)

    def test_an_answer_without_a_good_end(self):
        """The test has already passed when its program ends with 3."""
        self.commit([entry("look", test="look.Look.test_look")], {"look.py": looks("os._exit = lambda code: sys.exit(3)")})
        self.assertEqual(self.start(), (1, ["RED: ends with no answer without a mistake: look.Look.test_look"]))

    def test_the_environment(self):
        """No token goes along, and nothing can be read. All that the test writes comes into one folder, and its copy lies in there."""
        self.look("self.assertEqual((sorted(os.environ), sys.stdin.read()), (['HOME', 'LANG', 'PATH', 'TMPDIR'], ''))",
                  "self.assertEqual({os.environ['HOME'], os.environ['TMPDIR'], tempfile.gettempdir()}, {str(Path.cwd().parent)})")


class Elsewhere(Looks):
    def test_one_after_the_other(self):
        test, seen = "look.Look.test_look", []
        self.commit([entry("a", test=test), entry("b", test=test)], {"look.py": looks(f"subprocess.run({nap(1)})")})
        code, _ = self.start(watch=lambda: seen.append(count_naps(1)))
        self.assertEqual((code, max(seen)), (0, 1))

    def test_nobody_waits_for_a_process_that_leaves(self):
        """It is a copy of the program that runs the test, so it holds the pipe of the answer too. A thread holds nobody up either."""
        began, leave = time.monotonic(), ("if not os.fork():", "    os.setsid()", "    time.sleep(7)", "    os._exit(0)")
        self.look(*leave, "threading.Thread(target=time.sleep, args=[7]).start()")
        self.commit([entry("look", test="look.Look.test_look")], {"look.py": looks(*leave, "os._exit(0)")})
        self.assertEqual(self.start(), (1, ["RED: ends with no answer without a mistake: look.Look.test_look"]))
        self.assertLess(time.monotonic() - began, 7)


class TheRooms(Looks):
    machines = ROOMS,

    def test_four_at_a_time_that_never_meet(self):
        """They want the same port and the same names."""
        lines = ("with socket.create_server(('127.0.0.1', 8123)) as server, open('/tmp/a', 'x'), open('/dev/shm/a', 'x'):",
                 "    socket.create_connection(server.getsockname()).close()", f"    subprocess.run({nap(1)})")
        test, seen = "look.Look.test_look", []
        self.commit([entry(name, test=test) for name in "abcde"], {"look.py": looks(*lines)})
        want = [*(f"noticed {name} | {test}" for name in "abcde"), "5 of 5 planted mistakes are noticed"]
        self.assertEqual(self.start(watch=lambda: seen.append(count_naps(1))), (0, want))
        self.assertEqual(max(seen), 4)

    def test_root_comes_last_and_alone(self):
        tests, seen = {"root": "root.Look.test_look", "plain": "look.Look.test_look"}, []
        entries = [entry(f"{who} {number}", test=test, root=who == "root") for who, test in tests.items() for number in range(2)]
        self.commit(entries, {"look.py": looks(f"subprocess.run({nap(1)})"), "root.py": looks(f"subprocess.run({nap(2)})")})
        want = [*(f"noticed {who} {number} | {tests[who]}" for who in ("plain", "root") for number in range(2))]
        self.assertEqual(self.start(watch=lambda: seen.append((count_naps(1), count_naps(2)))),
                         (0, [*want, "4 of 4 planted mistakes are noticed"]))
        self.assertEqual((max(seen), max(root for _, root in seen)), ((2, 0), 1))
        self.assertEqual({plain for plain, _ in seen[seen.index((0, 1)):]}, {0})

    def test_rights(self):
        none, status = "0" * 16, "status = dict(line.split(':\\t', 1) for line in Path('/proc/self/status').read_text().splitlines())"
        rights = dict.fromkeys(("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"), none)
        rights |= {"Uid": "\t".join([str(os.getuid())] * 4), "Gid": "\t".join([str(os.getgid())] * 4), "Groups": "", "NoNewPrivs": "1"}
        self.look(status, f"self.assertEqual({{name: status[name].strip() for name in {[*rights]}}}, {rights})")
        self.look(status, f"self.assertNotEqual(status['CapEff'], '{none}')", "self.assertEqual(os.getuid(), 0)", root=True)

    def test_the_walls(self):
        """It sees only itself and the first process, no way out over the network, and no socket of a service of this machine."""
        outside = {name: os.readlink(f"/proc/self/ns/{name}") for name in ("pid", "net", "ipc", "mnt")}
        for root in False, True:
            self.look(f"for name, outside in {outside}.items():",
                      "    self.assertNotEqual(os.readlink(f'/proc/self/ns/{name}'), outside)",
                      "self.assertEqual([name for name in os.listdir('/proc') if name.isdigit()], ['1', str(os.getpid())])",
                      "self.assertEqual(Path('/proc/net/route').read_text().splitlines()[1:], [])",  # the first line has only names
                      "self.assertLessEqual({*os.listdir('/run')}, {'mount'})", root=root)  # that one is of mount itself

    def test_what_it_writes_does_not_get_out(self):
        names = [Path(folder, f"planted-{os.getpid()}") for folder in ("/tmp", "/var/tmp")]
        for name in names:
            self.addCleanup(name.unlink, missing_ok=True)
        for root in False, True:
            self.look(f"Path('{names[0]}').touch()", "with self.assertRaises(OSError) as refused:", f"    Path('{names[1]}').touch()",
                      "self.assertEqual(refused.exception.errno, errno.EROFS)", root=root)
            self.assertEqual([name.exists() for name in names], [False, False])

    def test_a_process_that_leaves_its_group(self):
        self.look(f"subprocess.Popen({nap(40)}, start_new_session=True)")
        self.assertEqual(count_naps(40), 0)
        seen, test, began = [], "look.Look.test_look", time.monotonic()
        self.commit([entry("long", test=test)], {"look.py": looks(f"subprocess.run({nap(40)}, start_new_session=True)")})
        self.assertEqual(self.start("--seconds", "4", watch=lambda: seen.append(count_naps(40))),
                         (1, [f"RED: ends with too long without a mistake: {test}"]))
        self.assertEqual((max(seen), count_naps(40)), (1, 0))
        self.assertLess(time.monotonic() - began, 40)

    def test_a_room_that_cannot_be_built(self):
        self.write({"../sudo": "#!/bin/sh\nexit 1\n"})
        (self.outside / "sudo").chmod(0o755)
        self.machines = ROOMS | {"PATH": f"{self.outside}:{ENVIRONMENT['PATH']}"},
        self.expect(1, [f"RED: ends with no answer without a mistake: {MINUS['test']}"], [MINUS])


if __name__ == "__main__":
    unittest.main()
