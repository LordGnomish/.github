"""Tests for code_scan.py: when an exception counts, and when the list with them is not right."""
import re
import subprocess

from played import ENVIRONMENT
from played import HERE
from played import LIST
from played import Played
from played import days
from played import entry
from played import finding

PYTHON, FOUND = "python: 1 files, 0 findings, 0 seconds", "python: 1 files, 1 findings, 0 seconds"
FINDING = "RED: a.py:3 py/bad-thing: This is bad. Its place is 0123456789abcdef:1"
KEY = "py/bad-thing", "a.py", "0123456789abcdef:1"
NAME = f"{LIST}: the entry for {' '.join(KEY)}"
USED, WAITS = f"{NAME} is used: It has to be.", f"{NAME} waits until {days(10)}"
NEW = ". The entry for it is new here. It counts as soon as the base has it"
SWIFT = "RED: swift: this check does not scan it, for example x.swift"
PULL = "refs/pull/7/merge"
BAD = {"findings": {"python": [finding()]}}


def used(what):
    return f"{LIST}: the entry for {what} is used: It has to be."


class TheExceptions(Played):
    def test_an_exception_counts_only_when_the_base_has_it(self):
        self.commit({"a.py": ""})
        self.commit({LIST: entry("finding", *KEY)})
        self.assertEqual(self.start(BAD, ref=PULL), [FINDING + NEW, FOUND])
        self.assertEqual(self.start(BAD), [USED, FOUND])
        self.commit({"a.py": "more"})
        self.assertEqual(self.start(BAD, ref=PULL), [USED, FOUND])
        self.commit({LIST: entry("finding", *KEY, reason="Another one.")})
        self.assertEqual(self.start(BAD, ref=PULL), [FINDING + NEW, FOUND])

    def test_the_action_in_github(self):
        words = r"(?m)^ +(run|path|working-directory|fetch-depth|persist-credentials): (.*?)(?: #.*)?$"
        words = dict(re.findall(words, (HERE / "action.yml").read_text()))
        self.assertEqual((words["run"], words["persist-credentials"]), ('python3 -I "$GITHUB_ACTION_PATH/code_scan.py"', "false"))
        self.commit({"a.py": "", LIST: entry("finding", *KEY)})
        self.commit({"a.py": "more"})
        clone = ["git", "clone", "-q", f"--depth={words['fetch-depth']}", self.repo.as_uri(), self.outside / words["path"]]
        subprocess.run(clone, env=ENVIRONMENT, check=True)
        self.assertEqual(self.start(BAD, ref=PULL, repo=words["working-directory"]), [USED, FOUND])

    def test_the_list_that_counts_is_the_committed_one(self):
        self.commit({"a.py": ""})
        (self.repo / ".github").mkdir()
        (self.repo / LIST).write_text(entry("finding", *KEY))
        for ref in "refs/heads/main", PULL:  # this pull request has no base
            self.assertEqual(self.start(BAD, ref=ref), [FINDING, FOUND])

    def test_one_entry_is_for_one_finding(self):
        self.commit({"a.py": "", LIST: entry("finding", *KEY)})
        second = ". Its entry is for one finding, and another one has the same place. Give each of them a line of its own"
        lines = [FINDING.replace("is bad", "too") + second, USED, "python: 1 files, 2 findings, 0 seconds"]
        self.assertEqual(self.start({"findings": {"python": [finding(), finding(message="This too.")]}}), lines)

    def test_an_entry_for_something_else(self):
        self.commit({"a.py": ""})
        for key in ("py/other-thing", *KEY[1:]), (KEY[0], "b.py", KEY[2]), (*KEY[:2], "ffff:2"):
            with self.subTest(key=key):
                self.commit({LIST: entry("finding", *key)})
                self.assertEqual(self.start(BAD), [FINDING, WAITS.replace(" ".join(KEY), " ".join(key)), FOUND])

    def test_an_entry_that_nothing_needs(self):
        ends = {0: f" waits until {days(0)}", 30: f" waits until {days(30)}"}
        ends |= {31: " may wait for 30 days at most", -1: " is not needed. Delete it"}
        for wait, end in ends.items():
            with self.subTest(wait=wait):
                self.commit({"a.py": "", LIST: entry("finding", *KEY, wait=wait)})
                self.assertEqual(self.start(), [("" if "until" in end else "RED: ") + NAME + end, PYTHON])
                self.assertEqual(self.start(BAD), [USED, FOUND])

    def test_no_whole_answer_no_word_about_entries(self):
        self.commit({"a.py": "", LIST: entry("finding", *KEY, wait=-1) + entry("elsewhere", "swift", wait=-1)})
        failed = ["RED: python: codeql database create ended with 1", "create python is done"]
        gone = f"RED: {LIST}: the entry for swift is not needed. Delete it"
        self.assertEqual(self.start({"ends": {"create python": 1}}), [*failed, gone])
        self.assertEqual(self.start(sha256="0" * 64)[1:], [gone])

    def test_elsewhere(self):
        self.commit({"a.py": "", "x.swift": ""})
        self.assertEqual(self.start(), [SWIFT, PYTHON])
        self.commit({LIST: entry("elsewhere", "swift") + entry("elsewhere", "python")})
        waits = f"{LIST}: the entry for python waits until {days(10)}"
        self.assertEqual(self.start(BAD), [FINDING, used("swift"), waits, FOUND])
        self.assertEqual(self.start(ref=PULL), [SWIFT + NEW, waits, PYTHON])

    def test_a_private_repository(self):
        self.archive.unlink()  # if it was fetched, one more line would say that it is gone
        private = {"event": '{"repository": {"private": true}}', "sha256": "0" * 64}
        why = "CodeQL did not look, because this repository is private, and it may only look at public code"
        files = {"actions": ".github/workflows/x.yml", "c-cpp": "x.c", "python": "a.py", "rust": "x.rs"}
        red = [f"RED: {language}: this check does not scan it, for example {path}" for language, path in files.items()]
        old = entry("finding", *KEY, wait=-1)
        self.commit(dict.fromkeys(files.values(), "") | {LIST: entry("elsewhere", "python") + old})
        self.assertEqual(self.start(**private), [*red[:2], red[3], used("python"), why])
        self.commit({LIST: "".join(entry("elsewhere", language) for language in files)})
        self.assertEqual(self.start(**private), [*map(used, files), why])
        self.assertEqual(self.start(**private, ref=PULL), [one + NEW for one in (*red[:2], red[3])] + [used("python"), why])

    def test_what_stands_first(self):
        self.commit({"a.py": "", "act/action.yml": "", "x.swift": "", "y.c": "", LIST: entry("finding", *KEY)})
        lines = ["RED: c-cpp: this check does not scan it, for example y.c", SWIFT, FINDING.replace("bad-thing", "other-thing")]
        lines += ["CodeQL has not read act/action.yml", WAITS, "actions: 1 files, 0 findings, 0 seconds", FOUND]
        self.assertEqual(self.start({"findings": {"python": [finding(rule="py/other-thing")]}, "unread": ["act/action.yml"]}), lines)

    def test_a_list_that_is_not_right(self):
        self.commit({"a.py": ""})
        good, reason, day = entry("finding", *KEY), 'reason = "It has to be."\n', days(10)
        cases = ["rule = ", "[[other]]\n", good + "other = []", good.replace("[[", "[").replace("]]", "]"), good.replace(KEY[2], "")]
        cases += [good.replace(f'"{KEY[0]}"', "5")]
        cases += [good + 'extra = "x"', good + 'extra = ""', good.replace(reason, ""), good.replace(reason, 'reason = "   "\n')]
        cases += [good.replace(day, f'"{day}"'), good.replace(day, f"{day}T00:00:00"), good + good.replace("has", "had")]
        cases += [entry("elsewhere", "go") + entry("elsewhere", "go", wait=11)]
        for text in cases:
            with self.subTest(text=text):
                self.commit({LIST: text})
                first, *others = self.start(BAD)
                self.assertEqual((first.split(": ")[1], others), (f"{LIST} is not right", [FINDING, FOUND]))
        self.commit({LIST: good})
        self.assertEqual(self.start(BAD, ref=PULL), [FINDING + NEW, FOUND])  # the list of its base is not right
        self.commit({LIST: None, f"{LIST}/a-folder": ""})
        self.assertEqual(self.start(BAD)[0].split(": ")[1], f"{LIST} is not right")
