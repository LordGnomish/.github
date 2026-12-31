"""Tests for code_scan.py: what counts as a whole answer of CodeQL, and what counts as an exception."""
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
NOT_WHOLE = "RED: python: the answer of CodeQL is not whole: "
CALL = {"executionSuccessful": True, "toolExecutionNotifications": []}
RUN = {"tool": {"driver": {"name": "CodeQL"}}, "invocations": [CALL], "results": []}


class TheAnswer(Played):
    """A file that was not read, and the answer itself."""

    def test_a_file_that_was_not_read(self):
        paths = "a.py", "b c.py", ".github/workflows/x.yml", ".github/workflows/action.yml", "act/action.yml"
        summaries = ["actions: 3 files, 0 findings, 0 seconds", "python: 2 files, 0 findings, 0 seconds"]
        self.commit(dict.fromkeys(paths, ""))
        self.assertEqual(self.start(), summaries)
        for path in paths:
            with self.subTest(path=path):
                red = "" if path == "act/action.yml" else "RED: "
                self.assertEqual(self.start({"unread": [path]}), [f"{red}CodeQL has not read {path}", *summaries])

    def test_a_file_that_could_not_be_analyzed(self):
        self.commit({"a.py": ""})
        for name in "py/diagnostics/syntax-error", "js/parse-error", "js/diagnostics/extraction-errors", "x/extraction-warnings":
            with self.subTest(name=name):
                self.assertEqual(self.start({"notes": [[name, "a.py"]]}), ["RED: CodeQL has not read a.py", PYTHON])
                harmless = [[name, None], ["rust/diagnostics/unresolved-macro-calls", "a.py"]]
                self.assertEqual(self.start({"notes": harmless}), [PYTHON])

    def test_an_answer_that_is_not_whole(self):
        self.commit({"a.py": ""})
        run, call = ["runs", 0], ["runs", 0, "invocations", 0]
        notes = [*call, "toolExecutionNotifications"]
        values = [(["version"], "9.9.9"), (["runs"], []), (["runs"], [RUN, RUN]), ([*run, "tool", "driver", "name"], "Other")]
        values += [([*run, "results"], None), ([*run, "results"], {}), ([*run, "invocations"], []), ([*run, "invocations"], [CALL, CALL])]
        values += [([*call, "executionSuccessful"], False), (notes, None), (notes, {}), ([*notes, 0, "locations"], [{}])]
        plans = [{"raw": raw} for raw in ("this is not json {", "", "{}", "[]", None)] + [{"set": [value]} for value in values]
        for plan in plans:
            with self.subTest(plan=plan):
                [line] = self.start(plan)
                self.assertEqual(line[:len(NOT_WHOLE)], NOT_WHOLE)

    def test_findings(self):
        self.commit({"a.py": "", "b c.py": ""})
        other = finding(path="b c.py", line=5, message="First line\nSecond line", place="abcdef:9")
        lines = [FINDING, "RED: b c.py:5 py/bad-thing: First line Its place is abcdef:9", "python: 2 files, 2 findings, 0 seconds"]
        self.assertEqual(self.start({"findings": {"python": [finding(), other]}}), lines)

    def test_a_finding_with_only_what_it_has_to_have_or_with_more(self):
        self.commit({"a.py": ""})
        short = {"ruleId": "py/x", "message": {"text": "Bad."}, "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}}}]}
        self.assertEqual(self.start({"findings": {"python": [short]}}), ["RED: a.py:1 py/x: Bad. Its place is -", FOUND])
        for change in {"ruleId": ""}, {"message": {"text": ""}}, {"message": {}}, {"locations": []}:
            with self.subTest(change=change):
                [line] = self.start({"findings": {"python": [short | change]}})
                self.assertEqual(line[:len(NOT_WHOLE)], NOT_WHOLE)
        hidden = finding() | {"suppressions": [{"kind": "inSource", "status": "accepted"}]}  # a comment in the code can do that
        self.assertEqual(self.start({"findings": {"python": [hidden]}}), [FINDING, FOUND])

    def test_no_sign_that_begins_a_line_or_hides_one(self):
        name, shown = "a\npython: 1 files\n.py", "a\\npython: 1 files\\n.py"
        self.commit({name: "", "\u00fc.py": ""})
        found = [finding(path=name, message="\x1b[2K\u202eRight.\nMore"), finding(path="%C3%BC.py")]
        lines = [f"RED: CodeQL has not read {shown}", FINDING.replace("a.py", shown).replace("This is bad", "\\x1b[2K\\u202eRight")]
        lines += [FINDING.replace("a.py", "\u00fc.py"), "python: 2 files, 2 findings, 0 seconds"]
        self.assertEqual(self.start({"findings": {"python": found}, "unread": [name]}), lines)


class TheExceptions(Played):
    """When an exception counts, and when the list is not right."""

    def test_an_exception_counts_only_when_the_base_has_it(self):
        self.commit({"a.py": ""})
        self.commit({LIST: entry("finding", *KEY)})
        self.assertEqual(self.start(BAD, ref=PULL), [FINDING + NEW, FOUND])
        self.assertEqual(self.start(BAD), [USED, FOUND])
        self.commit({"a.py": "more"})
        self.assertEqual(self.start(BAD, ref=PULL), [USED, FOUND])
        self.commit({LIST: entry("finding", *KEY, reason="Another one.")})
        self.assertEqual(self.start(BAD, ref=PULL), [FINDING + NEW, FOUND])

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
        old = entry("finding", *KEY, wait=-1) + entry("unread", "a.rs", wait=-1) + entry("runs", "a.rs", wait=-1)
        self.commit({"a.py": "", LIST: old + entry("elsewhere", "swift", wait=-1)})
        failed = ["RED: python: codeql database create ended with 1", "create python is done"]
        gone = f"RED: {LIST}: the entry for swift is not needed. Delete it"
        self.assertEqual(self.start({"ends": {"create python": 1}}), [*failed, gone])
        self.assertEqual(self.start(sha256="0" * 64)[1:], [gone])

    def test_elsewhere(self):
        self.commit({"a.py": "", "x.swift": ""})
        self.assertEqual(self.start(), [SWIFT, PYTHON])
        self.commit({LIST: entry("elsewhere", "swift") + entry("elsewhere", "python")})
        waits = f"{LIST}: the entry for python waits until {days(10)}"
        self.assertEqual(self.start(BAD), [FINDING, f"{LIST}: the entry for swift is used: It has to be.", waits, FOUND])
        self.assertEqual(self.start(ref=PULL), [SWIFT + NEW, waits, PYTHON])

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
        cases += [entry(kind, "a.rs") + entry(kind, "a.rs", wait=11) for kind in ("elsewhere", "unread", "runs")]
        for text in cases:
            with self.subTest(text=text):
                self.commit({LIST: text})
                first, *others = self.start(BAD)
                self.assertEqual((first.split(": ")[1], others), (f"{LIST} is not right", [FINDING, FOUND]))
        self.commit({LIST: good})
        self.assertEqual(self.start(BAD, ref=PULL), [FINDING + NEW, FOUND])  # the list of its base is not right
        self.commit({LIST: None, f"{LIST}/a-folder": ""})
        self.assertEqual(self.start(BAD)[0].split(": ")[1], f"{LIST} is not right")
