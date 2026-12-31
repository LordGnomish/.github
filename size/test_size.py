"""Is size.py red when it should be, and only then? Every test makes a real repository, and HEAD is its last commit."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import size

HERE = Path(__file__).resolve().parent
# Nothing from this computer comes in: no setting of git, and no pull request that these tests run for.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false"}  # a new git tidies up later, on its own
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
BINARY = b"\0\n" * 50


def lines(count):
    return "".join(f"line {number}\n" for number in range(count))


def listed(path, reason="made by a program"):
    return f'[[not_written_by_hand]]\npath = "{path}"\nreason = "{reason}"\n'


def bigger(number, limit):
    return f'[[pull_request]]\nnumber = {number}\nlimit = {limit}\nreason = "one large table"\n'


class Repository(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name, "repo")
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit({"old.txt": lines(700)})

    def git(self, *words):
        return subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        """Commits these files. None takes a file away, and a Path makes a link."""
        for name, content in files.items():
            file = self.repo / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.unlink(missing_ok=True)
            if isinstance(content, Path):
                file.symlink_to(content)
            elif content is not None:
                file.write_bytes(content if isinstance(content, bytes) else content.encode())
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def run_size(self, *words, command=(sys.executable, HERE / "size.py"), folder=".", **environment):
        """The exit code of size.py, and what it says. It only reads, so every file has to stay as it was."""
        before = {file: file.lstat().st_mtime_ns for file in self.repo.rglob("*")}
        done = subprocess.run([*command, *words], cwd=self.repo / folder, env=ENVIRONMENT | environment, capture_output=True, encoding="utf-8", check=False)
        self.assertEqual({file: file.lstat().st_mtime_ns for file in self.repo.rglob("*")}, before)
        self.assertNotIn("Traceback", done.stderr)
        return done.returncode, done.stdout + done.stderr

    def expect(self, by_hand, others=0, limit=600, *, red=False, words=("HEAD^1", "HEAD", "7"), **how):
        """Pull request 7 is the last commit. Compares all numbers and the colour, and returns what size.py says."""
        code, said = self.run_size(*words, **how)
        numbers = re.findall(r"^(?:Written by hand|Not written by hand|Limit): (\d+)", said, re.MULTILINE)
        self.assertEqual((numbers, code), ([str(by_hand), str(others), str(limit)], int(red)), said)
        return said


class TheCount(Repository):
    def test_600_is_green_and_601_is_red(self):
        self.commit({"a.txt": lines(600)})
        self.expect(600)
        self.commit({"b.txt": lines(300), "c.txt": lines(301)})
        self.expect(601, red=True)

    def test_the_output_is_short(self):
        self.commit({size.LIST: listed("made/")})
        self.commit({f"{count}.txt": lines(count) for count in (98, 120, 100, 97, 99, 101)} | {
            "a.bin": BINARY, "made/a.txt": lines(800), "made/a.bin": BINARY, "made/empty": "", "old.txt": None, "moved.txt": lines(700)})
        self.assertEqual(self.expect(616, 801, red=True), f"""\
Written by hand: 616 added lines
Not written by hand: 801 added lines
Limit: 600
The largest files that are written by hand:
     120 120.txt
     101 101.txt
     100 100.txt
      99 99.txt
      98 98.txt
Binary files, 1 for every 10,000 bytes:
       1 a.bin
The files that are not written by hand:
       1 made/a.bin
     800 made/a.txt
This is too big. Cut it into smaller ones. Or bring an entry into {size.LIST} first, with a pull request of its own.
""")

    def test_a_file_that_was_only_moved(self):
        self.commit({"old.txt": None, "new/name.txt": lines(700)})
        self.assertEqual(self.expect(0), "Written by hand: 0 added lines\nNot written by hand: 0 added lines\nLimit: 600\n")

    def test_a_file_that_was_moved_and_changed(self):
        self.commit({"old.txt": None, "new/name.txt": lines(700).replace("\n", " \n", 1) + "\n"})  # one space, one empty line
        self.assertIn("\n       2 new/name.txt\n", self.expect(2))

    def test_a_file_that_was_moved_with_its_lines_in_another_order(self):
        self.commit({"old.txt": None, "new/name.txt": "".join(reversed(lines(700).splitlines(keepends=True)))})
        self.expect(699, red=True)

    def test_a_file_that_was_moved_and_something_new_has_its_name(self):
        self.commit({"old.txt": Path("a.txt"), "a.txt": lines(700)})
        self.expect(1)
        self.commit({"a.txt": "see b.txt\n", "b.txt": lines(700)})
        self.expect(1)

    def test_a_copy_was_not_moved(self):
        self.commit({"old.txt": lines(70) + "something new\n" * 630, "copy.txt": lines(700)})
        self.expect(1330, red=True)

    def test_a_binary_file(self):
        self.commit({f"{number}.bin": BINARY for number in range(7)})
        self.assertEqual(re.findall(r"1 (\d\.bin)", self.expect(7).partition("10,000 bytes:")[2]), [f"{number}.bin" for number in range(7)])
        self.commit({"0.bin": BINARY[:50], "1.bin": None, "2.bin": None, "new/2.bin": BINARY})  # shorter, deleted, moved
        self.expect(1)
        self.commit({name: b"\0" * size for name, size in {"a": 9999, "b": 10000, "c": 10001, "größe:HEAD": 20000}.items()})
        self.assertEqual(re.findall(r"(\d) (?:a|b|c|größe:HEAD)\n", self.expect(6).partition("Binary")[2]), ["1", "1", "2", "2"])

    def test_a_binary_file_that_is_text_now(self):
        self.commit({"a": BINARY, "b": BINARY})
        self.commit({"a": lines(601), "b": Path("a")})
        self.git("checkout", "-q", "HEAD^1")  # so it is also seen that HEAD can be a commit that is not checked out
        self.expect(602, red=True, words=("main^1", "main"))

    def test_a_name_with_a_space_a_line_break_and_an_umlaut(self):
        self.commit({"größe und\nmaß.txt": lines(599), "größe und\nmaß.bin": BINARY, os.fsdecode(b"no utf-8 \xff"): BINARY})
        said = self.expect(601, red=True)
        self.assertIn("\n     599 'größe und\\nmaß.txt'\n", said)
        self.assertIn("\n       1 'no utf-8 \\udcff'\n", said)

    def test_a_name_that_begins_with_a_dash_or_means_something_for_git_or_github(self):
        names = ["--output=x", "HEAD", "*", ":(exclude)a", ":1 2 3 4 R", "##[debug]a"]
        self.commit({"-R": lines(595)} | dict.fromkeys(names, BINARY))
        said = self.expect(601, red=True)
        self.assertIn("\n     595 -R\n", said)
        self.assertIn("\n       1 ## [debug]a\n", said)

    def test_only_deleted_lines(self):
        self.commit({"old.txt": lines(10)})
        self.expect(0)
        self.commit({"old.txt": None})
        self.expect(0)

    def test_a_link(self):
        self.commit({"link": Path("old.txt")})
        self.expect(1)

    def test_a_submodule(self):
        self.git("init", "-q", "part")
        self.git("-C", "part", "commit", "-q", "--allow-empty", "-m", "first")
        self.commit({".gitmodules": '[submodule "part"]\npath = part\nurl = ../part\nignore = all\n'})
        self.expect(5)
        self.git("-C", "part", "commit", "-q", "--allow-empty", "-m", "second")
        self.git("update-index", "--cacheinfo", f"160000,{self.git('-C', 'part', 'rev-parse', 'HEAD')},part")
        self.git("commit", "-q", "-m", "a change")
        self.expect(1)

    def test_a_file_without_an_end_of_line(self):
        self.commit({"a.txt": lines(600) + "the end"})
        self.expect(601, red=True)

    def test_an_attribute_changes_nothing(self):
        self.commit({".gitattributes": "* binary\n*.md -diff\n*.bin diff\n", "a.txt": lines(300), "a.md": lines(297), "a.bin": BINARY})
        self.expect(601, red=True)
        self.commit({"old.txt": lines(1301)})  # now the attributes are in BASE
        self.expect(601, red=True)

    def test_an_attribute_that_changes_the_working_tree_changes_nothing(self):
        self.commit({".gitattributes": "*.txt eol=crlf\n"})
        self.commit({"old.txt": lines(701)})
        (self.repo / "old.txt").unlink()
        self.git("checkout", "--", "old.txt")
        os.utime(self.repo / "old.txt", (0, 0))  # without this, git looks twice at a file that is so new
        self.git("update-index", "--refresh")
        self.expect(1)

    def test_a_setting_of_this_computer_or_another_folder_changes_nothing(self):
        for name, value in {"renames": "false", "renameLimit": "1", "algorithm": "histogram", "relative": "true"}.items():
            self.git("config", f"diff.{name}", value)
        self.commit({"a": "a\nc\nc\nb\n", "b.txt": "b\n" * 50, "c.txt": "c\n" * 50, "folder/d": "", size.LIST: "limit = 4"})
        self.commit({"a": "b\na\na\nb\n", "b.txt": None, "c.txt": None, "e.txt": "b\n" * 50 + "e\n", "f.txt": "c\n" * 50 + "f\n", "g": BINARY})
        self.expect(5, limit=4, folder="folder", red=True)

    def test_a_file_that_git_cannot_read(self):
        self.commit({"a.txt": lines(601)})
        content = self.git("rev-parse", "HEAD:a.txt")
        (self.repo / ".git/objects" / content[:2] / content[2:]).unlink()
        code, said = self.run_size("HEAD^1", "HEAD")
        self.assertEqual(code, 1)
        self.assertIn(content, said)


class TheList(Repository):
    def test_what_is_in_the_list_is_counted_apart_and_named(self):
        self.commit({size.LIST: listed("größe -\\n/") + listed("a.txt")})
        self.commit({f"größe -\n/{number}/a": lines(200) for number in range(7)} | {"a.txt": BINARY, "b.txt": lines(600)})
        named = self.expect(600, 1401).partition("The files that are not written by hand:\n")[2]
        self.assertEqual(named, "       1 a.txt\n" + "".join(f"     200 'größe -\\n/{number}/a'\n" for number in range(7)))

    def test_a_path_means_only_what_it_says(self):
        self.commit({size.LIST: listed("made/") + listed("folder") + listed("a.txt")})
        self.commit(dict.fromkeys(["made.txt", "x/made/a", "Made/a", "folder/a", "a.txt.old", "x/a.txt"], "1\n"))
        self.expect(6)

    def test_a_lower_limit_for_all(self):
        self.commit({size.LIST: "limit = 10"})
        self.commit({"a.txt": lines(10)})
        self.expect(10, limit=10)
        self.commit({"b.txt": lines(11), size.LIST: None})
        self.expect(11, limit=10, red=True)

    def test_a_pull_request_that_raises_its_own_limit(self):
        self.commit({size.LIST: bigger(7, 900), "a.txt": lines(597)})
        self.expect(601, red=True)
        self.commit({size.LIST: bigger(7, 2000), "b.txt": lines(900)})
        self.expect(901, limit=900, red=True)

    def test_a_pull_request_that_breaks_the_list_is_red_itself(self):
        for text, where in (("limits = 5", "HEAD"), (None, "HEAD^1")):  # in the base it also stops whoever repairs it, so it must never get there
            self.commit({size.LIST: text})
            code, said = self.run_size("HEAD^1", "HEAD")
            self.assertEqual((code, f"{size.LIST} in {where} has mistakes" in said), (1, True), said)

    def test_a_pull_request_that_puts_its_own_file_into_the_list(self):
        self.commit({size.LIST: listed("a.txt"), "a.txt": lines(598)})
        self.expect(601, red=True)
        self.commit({size.LIST: listed("a.txt") + listed("b.txt"), "a.txt": lines(599), "b.txt": lines(598)})
        self.expect(601, 1, red=True)

    def test_an_entry_for_another_pull_request(self):
        self.commit({size.LIST: bigger(77, 900) + bigger(8, 900)})
        self.commit({"a.txt": lines(601)})
        self.expect(601, red=True, GITHUB_REF="refs/pull/8/merge")  # the number on the command line counts

    def test_an_entry_for_this_pull_request_is_only_as_big_as_it_says(self):
        self.commit({size.LIST: "limit = 10\n" + bigger(8, 900) + bigger(7, 800) + bigger(7, 900)})
        self.commit({"a.txt": lines(800)})
        self.expect(800, limit=800)
        self.commit({"b.txt": lines(801), size.LIST: bigger(7, 5)})
        self.expect(802, limit=800, red=True)
        self.commit({"c.txt": lines(6)})
        self.expect(6, limit=5, red=True)

    def test_the_example_in_the_docstring(self):
        self.commit({size.LIST: "\n".join(line[4:] for line in size.__doc__.splitlines() if line.startswith("    "))})
        self.commit({"docs/api/a.html": lines(5), "a.txt": lines(401)})
        self.expect(401, 5, 400, red=True)
        self.expect(401, 5, 900, words=("HEAD^1", "HEAD", "12"))


class ABadList(Repository):
    def refuse(self, text, word):
        """It is red for the smallest pull request, and says why."""
        with self.subTest(text=text):
            self.commit({size.LIST: text})
            self.commit({})
            code, said = self.run_size("HEAD^1", "HEAD")
            self.assertEqual(code, 1)
            self.assertIn(word, said)

    def test_a_star(self):
        for path in ("docs/*", "*", "docs/*.html", "**/"):
            self.refuse(listed("made/") + listed(path), f"path = '{path}' is not allowed")

    def test_without_a_reason(self):
        self.refuse(listed("made/", reason=" "), "reason = ' ' is not allowed")
        self.refuse('[[not_written_by_hand]]\npath = "made/"', "path, reason and nothing else")
        self.refuse("[[pull_request]]\nnumber = 7\nlimit = 900", "limit, number, reason and nothing else")

    def test_a_field_that_nobody_knows(self):
        self.refuse("limits = 500", "nobody knows limits")
        self.refuse(listed("made/") + "until = 2030", "path, reason and nothing else")
        self.refuse(bigger(7, 900) + "author = 'somebody'", "limit, number, reason and nothing else")

    def test_a_path_that_leads_out(self):
        for path in ("../other/", "/etc/", "made/../../other", "/", "", ".", "./", "./made/", "made//"):
            self.refuse(listed(path), f"path = '{path}' is not allowed")

    def test_a_limit_for_all_above_600(self):
        self.refuse("limit = 601", "limit = 601, but the limit for all is a number from 1 to 600")

    def test_something_that_is_no_number_or_no_entry(self):
        for value in ("0", "-1", "true", "5.5", "'500'"):
            self.refuse(f"limit = {value}", "is a number from 1 to 600")
            self.refuse(bigger(7, value), "limit = ")
            self.refuse(bigger(value, 900), "number = ")
        self.refuse("[[not_written_by_hand]]\npath = 5\nreason = 5", "path = 5 is not allowed")
        self.refuse("[pull_request]\nnumber = 7", "needs two brackets")
        self.refuse("pull_request = [7]", "but here is 7")
        self.refuse("limit 500", "is not toml")


class TheHistory(Repository):
    def in_github(self, depth):
        """The checkout of pull request 7. It has 650 lines, and somebody else has brought 700 into the base since then."""
        self.git("checkout", "-q", "-b", "mine")
        self.commit({"mine.txt": lines(649), "tomllib.py": "raise SystemExit"})  # Python must not take this one
        self.git("checkout", "-q", "main")
        self.commit({"other.txt": lines(700), size.LIST: bigger(7, 649)})
        self.git("checkout", "-q", "--detach")
        self.git("merge", "-q", "--no-ff", "-m", "the merge", "mine")
        self.git("update-ref", "refs/pull/7/merge", "HEAD")
        origin, self.repo = self.repo, self.repo.with_name("checkout")
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("fetch", "-q", f"--depth={depth}", f"file://{origin}", "+refs/pull/7/merge:refs/remotes/pull/7/merge")
        self.git("checkout", "-q", "refs/remotes/pull/7/merge")

    def test_the_action_in_github(self):
        action = (HERE / "action.yml").read_text()
        self.assertIn("persist-credentials: false", action)
        self.assertNotIn(" ref:", action)  # without it, the checkout is the merge of the pull request
        self.in_github(depth=re.search(r"fetch-depth: (\d+)", action)[1])
        command = ["bash", "-c", re.search(r"run: (.*)", action)[1]]
        github = {"GITHUB_ACTION_PATH": str(HERE), "GITHUB_REF": "refs/pull/7/merge", "PYTHONPATH": "."}
        self.expect(650, limit=649, red=True, words=(), command=command, **github)

    ONLY_THERE = "Without BASE and HEAD this works only in GitHub, and only for the event pull_request.\n"

    def test_something_else_than_a_pull_request(self):
        for ref in ("refs/heads/main", "refs/heads/refs/pull/7/merge", ""):
            self.assertEqual(self.run_size(GITHUB_REF=ref), (1, self.ONLY_THERE))

    def test_a_pull_request_that_is_in_already(self):
        """Somebody changes its text. GitHub starts this once more then, and shows main."""
        nothing = "This pull request is in already, so there is nothing to count.\n"
        with tempfile.TemporaryDirectory() as folder:
            event = Path(folder, "event.json")
            github = {"GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "pull_request", "GITHUB_EVENT_PATH": str(event)}
            for merged in False, None, "true", True:
                event.write_text(json.dumps({"pull_request": {"merged": merged, "state": "closed"}}))
                self.assertEqual(self.run_size(**github), (0, nothing) if merged is True else (1, self.ONLY_THERE))
            for text in "", "{", "[]", "{}", json.dumps({"pull_request": {}}):  # an event that does not say it is as red as one that says no
                Path(folder, "odd.json").write_text(text)
                self.assertEqual(self.run_size(**github | {"GITHUB_EVENT_PATH": f"{folder}/odd.json"}), (1, self.ONLY_THERE))
            self.assertEqual(self.run_size(**github | {"GITHUB_EVENT_PATH": f"{folder}/not there"}), (1, self.ONLY_THERE))
            for other in {"GITHUB_EVENT_NAME": "push"}, {"GITHUB_EVENT_NAME": "pull_request_target"}, {"GITHUB_REF": "refs/heads/other"}:
                self.assertEqual(self.run_size(**github | other), (1, self.ONLY_THERE))

    def test_a_history_that_was_cut_off(self):
        self.in_github(depth=1)
        code, said = self.run_size(GITHUB_REF="refs/pull/7/merge")
        self.assertEqual(code, 1)
        self.assertIn("The history was cut off", said)

    def test_base_that_is_no_ancestor_of_head(self):
        self.git("checkout", "-q", "-b", "mine")
        self.commit({"a.txt": "1\n"})
        self.git("checkout", "-q", "main")
        self.commit({"b.txt": "1\n"})
        for base, words in {"main": "main is no ancestor of mine", "nothing": "valid object name nothing"}.items():
            code, said = self.run_size(base, "mine")
            self.assertEqual(code, 1)
            self.assertIn(words, said)


if __name__ == "__main__":
    unittest.main()
