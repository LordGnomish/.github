"""Tests for code_scan.py: what counts as a whole answer of CodeQL, and what counts as an exception."""
import datetime

from played import Played
from played import finding

FINDING = "RED: a.py:3 py/bad-thing: This is bad. Its place is 0123456789abcdef:1"
NEW_HERE = ". The entry for it is new here. It counts as soon as the base has it"
SWIFT = "RED: swift: this check does not scan it, for example x.swift"
CALL = {"executionSuccessful": True, "toolExecutionNotifications": []}
RUN = {"tool": {"driver": {"name": "CodeQL"}}, "invocations": [CALL], "results": []}


def days(number):
    """The date this many days from today, as a plain date."""
    return str(datetime.date.today() + datetime.timedelta(days=number))


def toml_table(name, fields):
    """One table of a list, from a dict of its fields as text."""
    return "\n".join([f"[[{name}]]"] + [f"{k} = {v}" for k, v in fields.items()]) + "\n"


def finding_entry(over=None, drop=()):
    fields = {"rule": '"py/bad-thing"', "path": '"a.py"', "place": '"0123456789abcdef:1"',
              "reason": '"It comes from us."', "waits_until": days(10)}
    fields = {k: v for k, v in fields.items() if k not in drop}
    fields.update(over or {})
    return toml_table("finding", fields)


def elsewhere_entry(language="swift", reason="It is scanned on a machine with Xcode.", wait=10):
    return toml_table("elsewhere", {"language": f'"{language}"', "reason": f'"{reason}"', "waits_until": days(wait)})


class TheAnswer(Played):
    """A file that was not read, and the answer itself."""

    def test_a_file_that_was_not_read(self):
        self.commit({"a.py": "", "b c.py": "", ".github/workflows/x.yml": "", "act/action.yml": ""})
        self.assertEqual(0, self.start()[0])
        for path, red in [("a.py", True), ("b c.py", True), (".github/workflows/x.yml", True), ("act/action.yml", False)]:
            with self.subTest(path=path):
                code, lines = self.start({"unread": [path]})
                sentence = "CodeQL has not read " + path
                if red:
                    self.assertEqual(1, code)
                    self.assertIn("RED: " + sentence, lines)
                else:
                    self.assertEqual(0, code)
                    self.assertIn(sentence, lines)
                    self.assertNotIn("RED: " + sentence, lines)

    def test_a_file_that_could_not_be_analyzed(self):
        self.commit({"a.py": ""})
        bad = [("py/diagnostics/syntax-error", True), ("js/parse-error", True), ("js/diagnostics/extraction-errors", True)]
        for name, red in bad + [("rust/diagnostics/extraction-warnings", False)]:
            with self.subTest(name=name):
                code, lines = self.start({"notes": [[name, "a.py"]]})
                if red:
                    self.assertEqual(1, code)
                    self.assertIn("RED: CodeQL has not read a.py", lines)
                else:
                    self.assertEqual(0, code)
                    self.assertFalse(any("CodeQL has not read" in line for line in lines))
        self.assertEqual(0, self.start({"notes": [["py/diagnostics/syntax-error", None]]})[0])

    def test_an_answer_that_is_not_whole(self):
        self.commit({"a.py": ""})
        prefix = "RED: python: the answer of CodeQL is not whole: "
        cases = [
            {"set": [[["version"], "9.9.9"]]}, {"set": [[["runs"], []]]},
            {"set": [[["runs", 0, "tool", "driver", "name"], "Other"]]}, {"set": [[["runs", 0, "results"], None]]},
            {"set": [[["runs", 0, "invocations"], []]]},
            {"set": [[["runs", 0, "invocations", 0, "executionSuccessful"], False]]},
            {"set": [[["runs", 0, "invocations", 0, "toolExecutionNotifications"], None]]},
            {"raw": "this is not json {"}, {"raw": None}, {"findings": {"python": [{}]}}, {"raw": ""}, {"raw": "{}"}, {"raw": "[]"},
            {"set": [[["runs"], [RUN, RUN]]]}, {"set": [[["runs", 0, "invocations"], [CALL, CALL]]]},
            {"set": [[["runs", 0, "results"], {}]]}, {"set": [[["runs", 0, "invocations", 0, "toolExecutionNotifications"], {}]]},
            {"set": [[["runs", 0, "invocations", 0, "toolExecutionNotifications", 0, "locations"], [{}]]]},
        ]
        for plan in cases:
            with self.subTest(plan=plan):
                code, lines = self.start(plan)
                self.assertEqual(1, code)
                self.assertEqual(1, len(lines))
                self.assertTrue(lines[0].startswith(prefix), lines[0])

    def test_findings(self):
        self.commit({"a.py": "", "b c.py": ""})
        other = finding(path="b c.py", line=5, message="First line\nSecond line", place="abcdef:9")
        code, lines = self.start({"findings": {"python": [finding(), other]}})
        self.assertEqual(1, code)
        self.assertIn(FINDING, lines)
        self.assertIn("RED: b c.py:5 py/bad-thing: First line Its place is abcdef:9", lines)
        summary = [line for line in lines if line.startswith("python: ")]
        self.assertEqual(1, len(summary))
        self.assertTrue(summary[0].startswith("python: 2 files, 2 findings, "), summary[0])

    def test_a_workflow_with_the_name_of_an_action(self):
        self.commit({".github/workflows/action.yml": "", "a.py": ""})
        code, lines = self.start({"unread": [".github/workflows/action.yml"]})
        self.assertEqual((1, "RED: CodeQL has not read .github/workflows/action.yml"), (code, lines[0]))

    def test_a_finding_with_only_what_it_has_to_have(self):
        self.commit({"a.py": ""})
        short = {"ruleId": "py/x", "message": {"text": "Bad."}, "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}}}]}
        self.assertIn("RED: a.py:1 py/x: Bad. Its place is -", self.start({"findings": {"python": [short]}})[1])
        for change in {"ruleId": ""}, {"message": {"text": ""}}, {"message": {}}, {"locations": []}:
            with self.subTest(change=change):
                code, lines = self.start({"findings": {"python": [short | change]}})
                self.assertEqual((1, 1), (code, len(lines)))
                self.assertTrue(lines[0].startswith("RED: python: the answer of CodeQL is not whole: "), lines[0])

    def test_a_comment_in_the_code_switches_no_finding_off(self):
        self.commit({"a.py": ""})
        hidden = finding() | {"suppressions": [{"kind": "inSource", "status": "accepted"}]}
        code, lines = self.start({"findings": {"python": [hidden]}})
        self.assertEqual((1, FINDING), (code, lines[0]))

    def test_no_sign_that_begins_a_line_or_hides_one(self):
        name = "a\npython: 1 files, 0 findings, 1 seconds\n.py"
        self.commit({name: "", "\u00fc.py": ""})
        one = finding(path=name, message="\x1b[2K\u202eRight.\nMore")
        code, lines = self.start({"findings": {"python": [one, finding(path="%C3%BC.py")]}, "unread": [name]})
        shown = "a\\npython: 1 files, 0 findings, 1 seconds\\n.py"
        self.assertEqual((1, 4), (code, len(lines)))
        self.assertEqual(f"RED: CodeQL has not read {shown}", lines[0])
        self.assertEqual(f"RED: {shown}:3 py/bad-thing: \\x1b[2K\\u202eRight. Its place is 0123456789abcdef:1", lines[1])
        self.assertEqual(FINDING.replace("a.py", "\u00fc.py"), lines[2])


class TheExceptions(Played):
    """When an exception counts, and when the list is not right."""

    def test_an_exception_counts_only_when_the_base_has_it(self):
        plan = {"findings": {"python": [finding()]}}
        self.commit({"a.py": ""})
        self.commit({".github/code-scan.toml": finding_entry()})
        code, lines = self.start(plan, ref="refs/pull/7/merge")
        self.assertEqual(1, code)
        self.assertTrue(any(line.startswith(FINDING) and line.endswith(NEW_HERE) for line in lines), lines)
        self.assertEqual(0, self.start(plan)[0])
        self.commit({"c.py": ""})
        self.assertEqual(0, self.start(plan, ref="refs/pull/7/merge")[0])
        self.commit({".github/code-scan.toml": finding_entry({"reason": '"It comes from us too."'})})
        code, lines = self.start(plan, ref="refs/pull/7/merge")
        self.assertEqual(1, code)
        self.assertTrue(any(line.startswith(FINDING) and line.endswith(NEW_HERE) for line in lines), lines)

    def test_the_list_that_counts_is_the_committed_one(self):
        self.commit({"a.py": ""})
        (self.repo / ".github").mkdir()
        (self.repo / ".github/code-scan.toml").write_text(finding_entry())
        for ref in "refs/heads/main", "refs/pull/7/merge":  # this pull request has no base
            code, lines = self.start({"findings": {"python": [finding()]}}, ref=ref)
            self.assertEqual((1, FINDING), (code, lines[0]))

    def test_one_entry_is_for_one_finding(self):
        self.commit({"a.py": "", ".github/code-scan.toml": finding_entry()})
        code, lines = self.start({"findings": {"python": [finding(), finding(message="This too.")]}})
        self.assertEqual((1, 2), (code, len(lines)))
        self.assertIn(FINDING.replace("is bad", "too") + ". Its entry is for one finding", lines[0])

    def test_an_entry_for_something_else(self):
        plan = {"findings": {"python": [finding()]}}
        self.commit({"a.py": ""})
        for over in [{"rule": '"py/other-thing"'}, {"path": '"b.py"'}, {"place": '"ffff:2"'}]:
            with self.subTest(over=over):
                self.commit({".github/code-scan.toml": finding_entry(over)})
                code, lines = self.start(plan)
                self.assertEqual(1, code)
                self.assertIn(FINDING, lines)

    def test_an_entry_that_nothing_needs(self):
        what = "py/bad-thing a.py 0123456789abcdef:1"
        cases = [(0, False, ""), (30, False, ""), (31, True, "may wait for 30 days at most"), (-1, True, "is not needed. Delete it")]
        for wait, red, end in cases:
            with self.subTest(wait=wait):
                day = days(wait)
                self.commit({"a.py": "", ".github/code-scan.toml": finding_entry({"waits_until": day})})
                code, lines = self.start()
                if red:
                    self.assertEqual(1, code)
                    self.assertIn("RED: .github/code-scan.toml: the entry for " + what + " " + end, lines)
                else:
                    self.assertEqual(0, code)
                    self.assertIn(".github/code-scan.toml: the entry for " + what + " waits until " + day, lines)
                self.assertEqual(0, self.start({"findings": {"python": [finding()]}})[0])

    def test_no_whole_answer_no_word_about_entries(self):
        self.commit({"a.py": "", ".github/code-scan.toml": finding_entry({"waits_until": days(-1)})})
        code, lines = self.start({"ends": {"create python": 1}})
        self.assertEqual(1, code)
        self.assertTrue(any(line.startswith("RED: python: codeql database create ended with 1") for line in lines))
        self.assertFalse(any("is not needed" in line for line in lines))
        self.assertFalse(any("the entry for" in line for line in lines))
        self.commit({".github/code-scan.toml": finding_entry({"waits_until": days(-1)}) + elsewhere_entry(wait=-1)})
        said = [line for line in self.start({"ends": {"create python": 1}})[1] if "the entry for" in line]
        self.assertEqual(["RED: .github/code-scan.toml: the entry for swift is not needed. Delete it"], said)

    def test_elsewhere(self):
        self.commit({"a.py": "", "x.swift": ""})
        code, lines = self.start()
        self.assertEqual(1, code)
        self.assertIn(SWIFT, lines)
        self.commit({".github/code-scan.toml": elsewhere_entry()})
        self.assertEqual(0, self.start()[0])
        code, lines = self.start(ref="refs/pull/7/merge")
        self.assertEqual(1, code)
        self.assertIn(SWIFT + NEW_HERE, lines)
        self.commit({"x.swift": None, "x.h": "", ".github/code-scan.toml": elsewhere_entry("c-cpp") + elsewhere_entry("python", wait=0)})
        self.assertEqual(0, self.start()[0])
        self.assertEqual(1, self.start({"findings": {"python": [finding()]}})[0])

    def test_what_stands_first(self):
        self.commit({"a.py": "", "act/action.yml": "", "x.swift": "", "y.c": "", ".github/code-scan.toml": finding_entry()})
        other = finding(rule="py/other-thing")
        code, lines = self.start({"findings": {"python": [other]}, "unread": ["act/action.yml"]})
        self.assertEqual((1, 7), (code, len(lines)))
        self.assertEqual([SWIFT.replace("swift", "c-cpp").replace("x.c-cpp", "y.c"), SWIFT], lines[:2])
        self.assertEqual([FINDING.replace("bad-thing", "other-thing"), "CodeQL has not read act/action.yml"], lines[2:4])
        self.assertEqual(f".github/code-scan.toml: the entry for py/bad-thing a.py 0123456789abcdef:1 waits until {days(10)}", lines[4])
        self.assertEqual(["actions", "python"], [line.split(":")[0] for line in lines[5:]])

    def test_a_list_that_is_not_right(self):
        plan = {"findings": {"python": [finding()]}}
        self.commit({"a.py": ""})
        cases = [
            "rule = ", toml_table("other", {"rule": '"py/bad-thing"'}), finding_entry({"extra": '"x"'}),
            finding_entry(drop=("reason",)), finding_entry({"rule": "5"}), finding_entry({"waits_until": f'"{days(10)}"'}),
            finding_entry({"reason": '"   "'}), finding_entry() + finding_entry({"reason": '"Another reason."'}),
            finding_entry({"waits_until": days(10) + "T00:00:00"}), finding_entry({"extra": '""'}), finding_entry() + "other = []",
            elsewhere_entry() + elsewhere_entry(wait=11), finding_entry().replace("[[", "[").replace("]]", "]"),
        ]
        for text in cases:
            with self.subTest(text=text):
                self.commit({".github/code-scan.toml": text})
                code, lines = self.start(plan)
                self.assertEqual(1, code)
                self.assertTrue(lines[0].startswith("RED: .github/code-scan.toml is not right: "), lines)
                self.assertIn(FINDING, lines)
        self.commit({".github/code-scan.toml": finding_entry()})
        self.assertIn(FINDING + NEW_HERE, self.start(plan, ref="refs/pull/7/merge")[1])
        self.commit({".github/code-scan.toml": None, ".github/code-scan.toml/a-folder": ""})
        self.assertTrue(self.start(plan)[1][0].startswith("RED: .github/code-scan.toml is not right: "))
