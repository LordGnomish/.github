"""Does algorithms.py know which place has an entry that counts, and which day is over? Each test makes a small repository with git."""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Nothing of this computer comes in: no setting of git, and no name.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
LIST = ".github/algorithms.toml"
PROTECTED = ".github/protected.toml"
UNKNOWN = f"a.rs:1 names RSA, and {LIST} does not say why"  # the red sentence for an a.rs with this name, when no entry counts


def day(days):
    """The day that is so many days away from today."""
    return datetime.date.today() + datetime.timedelta(days=days)


def entry(file, *names, look_again=100, ends=200, **more):
    """One entry of the list. The two days are given as a number of days from today. more changes or adds a field, as TOML: owner='" "'."""
    fields = {"path": f'"{file}"', "names": str(list(names)), "for": '"sign"', "reason": '"It has to be."', "owner": '"architect"',
              "look_again": day(look_again), "ends": day(ends)} | more
    return "[[place]]\n" + "".join(f"{name} = {value}\n" for name, value in fields.items()) + "\n"


class Repository(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q", "-b", "main")

    def git(self, *words):
        subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True)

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

    def start(self):
        """Starts the check. Gives back three things: how it ends, the sorted red sentences without "RED: ", and the other lines."""
        command = [sys.executable, "-I", HERE / "algorithms.py"]
        done = subprocess.run(command, cwd=self.repo, env=ENVIRONMENT, capture_output=True, text=True, timeout=60, check=False)
        self.assertNotIn("Traceback", done.stderr)
        lines = done.stdout.splitlines()
        red = sorted(line.removeprefix("RED: ") for line in lines if line.startswith("RED: "))
        return done.returncode, red, [line for line in lines if not line.startswith("RED: ")]


class TheList(Repository):
    def setUp(self):
        super().setUp()
        self.commit({PROTECTED: f'files = ["{LIST}"]\n'})

    def entry_line(self, file, names, use, ends):
        return f"{file}: {', '.join(names)}, for: {use}, until {day(ends)}"

    def count_line(self, files, named):
        return f"Looked at {files} files. {named} of them name such a kind of key"

    def test_one_entry_for_two_names(self):
        names = ["RSA", "P-256"]
        self.commit({"a.rs": "RSA P-256\nRSA\n", LIST: entry("a.rs", *names)})
        code, red, other = self.start()
        self.assertEqual((code, red), (0, []))
        self.assertEqual(other, [self.entry_line("a.rs", names, "sign", 200), self.count_line(1, 1)])

    def test_name_without_entry(self):
        self.commit({"a.rs": "let x = 1;\nP-256\nRSA P-256\n", LIST: entry("a.rs", "RSA")})
        code, red, _ = self.start()
        self.assertEqual(code, 1)
        self.assertEqual(red, [f"a.rs:2 names P-256, and {LIST} does not say why"])

    def test_an_entry_for_another_file(self):
        self.commit({"a.rs": "RSA\n", "b.rs": "RSA\n", LIST: entry("b.rs", "RSA")})
        self.assertEqual(self.start()[:2], (1, [UNKNOWN]))

    def test_entry_without_place(self):
        gone_name = f"{LIST}: P-256 does not stand in a.rs any more. Delete it there"
        gone_file = f"{LIST}: RSA does not stand in b.rs any more. Delete it there"
        cases = [
            ("one name gone", {"a.rs": "RSA\n", LIST: entry("a.rs", "RSA", "P-256")}, [gone_name]),
            ("file gone", {"a.rs": "let x = 1;\n", LIST: entry("b.rs", "RSA")}, [gone_file]),
        ]
        for case, files, want in cases:
            with self.subTest(case):
                self.commit(files)
                code, red, _ = self.start()
                self.assertEqual(code, 1)
                self.assertEqual(red, want)

    def test_days(self):
        look_yesterday = f"LOOK AGAIN: RSA in a.rs, since {day(-1)}. architect answers for it"
        ended = f"{LIST}: the time of RSA in a.rs has ended on {day(-1)}"
        too_long = f"{LIST}: the time of RSA in a.rs is longer than 400 days"
        cases = [
            ("both today", {"look_again": 0, "ends": 0}, [], 0, None),
            ("look again yesterday", {"look_again": -1, "ends": 200}, [], 0, look_yesterday),
            ("ends yesterday", {"look_again": -2, "ends": -1}, [ended], 1, None),
            ("ends in 400 days", {"look_again": 100, "ends": 400}, [], 0, None),
            ("ends in 401 days", {"look_again": 100, "ends": 401}, [too_long], 1, None),
        ]
        for case, more, want_red, want_code, want_look in cases:
            with self.subTest(case):
                self.commit({"a.rs": "RSA\n", LIST: entry("a.rs", "RSA", **more)})
                code, red, other = self.start()
                self.assertEqual((code, red), (want_code, want_red))
                lines = [self.entry_line("a.rs", ["RSA"], "sign", more["ends"]), self.count_line(1, 1)]
                self.assertEqual(other, [want_look, f"::warning file=a.rs::{want_look}", *lines] if want_look else lines)

    def test_an_entry_writes_no_command_for_github(self):
        path, owner = "::error file=a,b::50% ##[error].rs", "you\n::error::and\r##[error]me"
        text = entry("", "RSA", look_again=-1, path=json.dumps(path), owner=json.dumps(owner))
        self.commit({path: "RSA\n", LIST: text})
        name = ": :error file=a,b: :50% ## [error].rs"
        look = f"LOOK AGAIN: RSA in {name}, since {day(-1)}. you\\n: :error: :and\\r## [error]me answers for it"
        warning = f"LOOK AGAIN: RSA in {path}, since {day(-1)}. {owner} answers for it"
        warning = warning.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        warning = f"::warning file=%3A%3Aerror file=a%2Cb%3A%3A50%25 ##[error].rs::{warning}"
        self.assertEqual(self.start(), (0, [], [look, warning, self.entry_line(name, ["RSA"], "sign", 200), self.count_line(1, 1)]))

    def test_a_list_that_nobody_protects(self):
        sentence = f"{PROTECTED} does not name {LIST}. Put it into files there, so that a new entry needs two pull requests"
        cases = [
            ("no file", None),
            ("nothing in it", ""),
            ("another file", 'files = ["a.rs"]\n'),
            ("files is a text", f'files = "{LIST}"\n'),
            ("files belongs to a change", f'[[change]]\npath = "{LIST}"\nfiles = ["{LIST}"]\n'),
            ("no toml", f'files = ["{LIST}"\n'),
        ]
        for case, text in cases:
            with self.subTest(case):
                self.commit({"a.rs": "RSA\n", LIST: entry("a.rs", "RSA"), PROTECTED: text})
                self.assertEqual(self.start()[:2], (1, [sentence]))
        self.commit({"a.rs": "let x = 1;\n", LIST: "", PROTECTED: None})
        self.assertEqual(self.start()[:2], (0, []))  # without an entry there is nothing to protect

    def test_the_reason_of_an_announced_entry(self):
        change = f'[[change]]\npath = "{LIST}"\nreason = "It makes an RSA certificate."\n'
        self.commit({"a.rs": "let x = 1;\n", PROTECTED: f'files = ["{LIST}"]\n{change}'})
        self.assertEqual(self.start(), (0, [], [self.count_line(1, 0)]))

    def test_same_name_for_two_purposes(self):
        first = entry("a.rs", "RSA")
        second = entry("a.rs", "RSA", **{"for": '"agree"'})
        self.commit({"a.rs": "RSA\n", LIST: first + second})
        code, red, other = self.start()
        self.assertEqual((code, red), (0, []))
        want = [self.entry_line("a.rs", ["RSA"], "sign", 200), self.entry_line("a.rs", ["RSA"], "agree", 200), self.count_line(1, 1)]
        self.assertEqual(other, want)

    def test_list_not_right(self):
        good = entry("a.rs", "RSA")
        cases = [
            ("no toml", "not toml"),
            ("another table", good.replace("[[place]]", "[place]", 1)),
            ("another table with nothing in it", "[place]\n"),
            ("one more table", good + "[[hole]]\n"),
            ("field less", "\n".join(line for line in good.splitlines() if not line.startswith("reason = "))),
            ("field more", entry("a.rs", "RSA", extra='"x"')),
            ("day is a number", good.replace(str(day(100)), "100")),
            ("day is a text", good.replace(str(day(200)), f'"{day(200)}"')),
            ("day is a time", good.replace(str(day(100)), f"{day(100)}T00:00:00")),
            ("blank path", entry("a.rs", "RSA", path='" "')),
            ("blank reason", entry("a.rs", "RSA", reason='""')),
            ("blank owner", entry("a.rs", "RSA", owner='"   "')),
            ("names empty", entry("a.rs")),
            ("names is a text", entry("a.rs", names='"RSA"')),
            ("name not in the list", entry("a.rs", "rsa")),
            ("wrong for", entry("a.rs", "RSA", **{"for": '"wrong"'})),
            ("look again after ends", entry("a.rs", "RSA", look_again=200, ends=199)),
            ("same name twice for one purpose", good + good),
            ("same name twice in one entry", entry("a.rs", "RSA", "RSA")),
        ]
        for case, bad in cases:
            with self.subTest(case):
                self.commit({"a.rs": "RSA\n", LIST: bad})
                code, red, other = self.start()
                self.assertEqual(code, 1)
                self.assertEqual(len(red), 2)
                self.assertIn(UNKNOWN, red)
                self.assertTrue(any(line.startswith(f"{LIST} is not right: ") for line in red))
                self.assertEqual(other, [self.count_line(1, 1)])

    def test_a_list_that_is_not_right_is_red_by_itself(self):
        for raw in b"not toml", b"# \xff":
            with self.subTest(raw):
                self.commit({"a.rs": "let x = 1;\n", LIST: ""})
                (self.repo / LIST).write_bytes(raw)
                self.commit({})
                code, red, _ = self.start()
                self.assertEqual((code, len(red)), (1, 1))

    def test_without_list_and_empty_list(self):
        cases = [
            ("no list", {"a.rs": "RSA\n", LIST: None}, 1, [UNKNOWN], [self.count_line(1, 1)]),
            ("empty list", {"a.rs": "let x = 1;\n", LIST: ""}, 0, [], [self.count_line(1, 0)]),
        ]
        for case, files, want_code, want_red, want_other in cases:
            with self.subTest(case):
                self.commit(files)
                code, red, other = self.start()
                self.assertEqual((code, red, other), (want_code, want_red, want_other))

    def test_a_list_that_is_only_in_the_folder(self):
        self.commit({"a.rs": "RSA\n"})
        (self.repo / LIST).write_text(entry("a.rs", "RSA"))
        self.assertEqual(self.start(), (1, [UNKNOWN], [self.count_line(1, 1)]))

    def test_the_example_at_the_top_of_the_program(self):
        text = (HERE / "algorithms.py").read_text()
        start = text.index("    [[place]]")
        example = textwrap.dedent(text[start:text.index("\n\n", start)])
        example = example.replace("2027-06-30", str(day(1))).replace("2027-12-31", str(day(2)))
        self.commit({"src/door.rs": "ES256 P256\n", LIST: example})
        self.assertEqual(self.start()[:2], (0, []))

    def test_the_order_of_the_lines(self):
        self.commit({"a.rs": "RSA\n", "b.rs": "DSA\n", "c.md": "", LIST: entry("a.rs", "RSA", look_again=-1)})
        command = [sys.executable, "-I", HERE / "algorithms.py"]
        done = subprocess.run(command, cwd=self.repo, env=ENVIRONMENT, capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual([line.split(" ")[0] for line in done.stdout.splitlines()], ["RED:", "LOOK", "::warning", "a.rs:", "Not", "Looked"])
