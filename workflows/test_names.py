"""Which names do the jobs of a matrix get, and which of them can be the same?

The names in the tables are the ones that GitHub has written on 31 December 2026 in pull request 41 of LordGnomish/.github.
"""
import json
import time
import unittest
from collections import Counter
from unittest import mock
import test_workflows
import workflows

ANY = workflows.ANY
YML = test_workflows.YML
OTHER = ".github/workflows/other.yml"
CALLED = ".github/workflows/called.yml"
USES = "$/" + CALLED
STEP = "    runs-on: ubuntu-24.04\n    steps:\n      - run: echo hi\n"


class Names(unittest.TestCase):

    def names(self, key, job, want):
        """The names of the job are the wanted ones, in any order, as often as wanted. A tuple stands for a name that is not all known."""
        self.assertEqual(Counter(workflows.names_of(key, job)), Counter(name if isinstance(name, tuple) else (name,) for name in want))

    def test_github_table(self):
        self.names("two-keys", {"strategy": {"matrix": {
            "b": ["x", "y"], "a": [1, 2], "exclude": [{"a": 2, "b": "y"}]}}},
            ["two-keys (x, 1)", "two-keys (x, 2)", "two-keys (y, 1)"])
        self.names("includes", {"strategy": {"matrix": {"arch": ["arm64", "amd64"], "include": [
            {"arch": "arm64", "extra": "one"}, {"arch": "riscv64"}, {"all": "everywhere"},
            {"arch": "s390x", "other": "2", "extra": "three"}]}}},
            ["includes (arm64)", "includes (amd64)", "includes (riscv64)", "includes (s390x, 2, three)"])
        self.names("only-include", {"strategy": {"matrix": {"include": [
            {"arch": "arm64", "runner": "r1"}, {"arch": "amd64"}, {"runner": "r1", "arch": "arm64"}]}}},
            ["only-include (arm64, r1)", "only-include (amd64)", "only-include (r1, arm64)"])
        self.names("things", {"strategy": {"matrix": {
            "thing": [{"one": 1, "two": {"three": 3}}, ["a", "b"], {}, []]}}},
            ["things (1, 3)", "things (a, b)", "things", "things"])
        self.names("nested", {"strategy": {"matrix": {
            "thing": [{"one": "", "two": "x"}, [None, "y", ""], {"a": {"b": ""}, "c": "z"}, [["", None], "v"]]}}},
            ["nested (x)", "nested (y)", "nested (z)", "nested (v)"])
        self.names("named", {"name": "named ${{ matrix.arch }}",
                             "strategy": {"matrix": {"arch": ["arm64"], "more": [1, 2]}}},
            ["named arm64", "named arm64"])
        self.names("missing", {"name": "missing (${{ matrix.other }})", "strategy": {"matrix": {"include": [
            {"arch": "arm64", "other": "here"}, {"arch": "amd64"}]}}},
            ["missing (here)", "missing ()"])
        self.names("same", {"strategy": {"matrix": {"v": ["x", "x"]}}}, ["same (x)", "same (x)"])
        self.names("empties", {"strategy": {"matrix": {"v": ["", "x"], "w": [None, "y"]}}},
            ["empties", "empties (y)", "empties (x)", "empties (x, y)"])
        self.names("long-values", {"strategy": {"matrix": {
            "v": ["a" * 95, "a" * 95 + "b", "a" * 95 + "c"]}}},
            ["long-values (" + "a" * 84 + "..."] * 3)
        self.names("hundred", {"name": "h" * 100}, ["h" * 100])
        self.names("hundred-values", {"strategy": {"matrix": {"v": ["v" * 83, "w" * 84]}}},
            ["hundred-values (" + "v" * 83 + ")", "hundred-values (" + "w" * 81 + "..."])
        self.names("spaces", {"name": "  two  spaces ${{ matrix.v }}  ",
                             "strategy": {"matrix": {"v": ["x", None, " y "]}}},
            ["two  spaces x", "two  spaces", "two  spaces  y"])
        self.names("calls", {"uses": USES, "strategy": {"matrix": {"v": ["x", None]}}},
            [("calls (x) / ", ANY), ("calls / ", ANY)])
        self.names("called", {"name": "called for ${{ matrix.v }}", "uses": USES,
                              "strategy": {"matrix": {"v": ["x"]}}},
            [("called for x / ", ANY)])

    def test_value_table(self):
        values = [1, 1.0, 1.5, 3.1, -0.5, 1000.0, 31, 15, 12345678901234567890, True, False, None, None,
                  "", " ", "3.10", "yes", "2026-12-31", {"one": 1, "two": {"three": 3}}, ["a", "b"], {}, []]
        want = ["values (1)", "values (1)", "values (1.5)", "values (3.1)", "values (-0.5)", "values (1000)",
                "values (31)", "values (15)", "values (1.23456789012346E+19)", "values (true)", "values (false)",
                "values", "values", "values", "values ( )", "values (3.10)", "values (yes)", "values (2026-12-31)",
                "values (1, 3)", "values (a, b)", "values", "values"]
        self.names("values", {"strategy": {"matrix": {"v": values}}}, want)

    def test_include_exclude(self):
        self.names("j", {"strategy": {"matrix": {"a": [1, 2], "include": [{"a": 1, "x": "p"}]}}}, ["j (1)", "j (2)"])
        self.names("j", {"strategy": {"matrix": {"a": [1, 2], "include": [{"x": "p"}]}}}, ["j (1)", "j (2)"])
        self.names("j", {"strategy": {"matrix": {"a": [1], "include": [{"a": 3, "x": "p"}]}}}, ["j (1)", "j (3, p)"])
        self.names("j", {"strategy": {"matrix": {"a": [1], "include": [{"a": 2, "b": "x"}, {"a": 2, "c": "y"}]}}},
            ["j (1)", "j (2, x)", "j (2, y)"])
        self.names("j", {"strategy": {"matrix": {"a": [1, 2], "b": ["x", "y"], "exclude": [{"a": 2}]}}},
            ["j (1, x)", "j (1, y)"])
        self.names("j", {"strategy": {"matrix": {"a": [True, False], "exclude": [{"a": True}]}}}, ["j (false)"])
        self.names("j", {"strategy": {"matrix": {"a": [1, 1.5], "exclude": [{"a": 1.0}]}}}, ["j (1.5)"])
        # Small and capital letters are the same, and what a list says is never written over.
        self.names("j", {"strategy": {"matrix": {"a": ["x", "y"], "exclude": [{"a": "X"}]}}}, ["j (y)"])
        self.names("j", {"name": "${{ matrix.a }} ${{ matrix.b }}",
                         "strategy": {"matrix": {"a": ["x", "x "], "include": [{"a": "X", "b": 1}]}}}, ["x 1", "x"])
        self.names("j", {"name": "${{ matrix.b }}", "strategy": {"matrix": {"a": [1], "include": [{"b": 1}, {"b": 2}]}}}, ["2"])

    def test_none(self):
        cases = [
            {"strategy": {"matrix": "${{ inputs.m }}"}},
            {"strategy": "${{ inputs.s }}"},
            {"strategy": {"matrix": {"v": "${{ inputs.v }}"}}},
            {"strategy": {"matrix": {"v": [1], "include": "${{ inputs.i }}"}}},
            {"strategy": {"matrix": {"v": [1], "exclude": "${{ inputs.e }}"}}},
            {"strategy": {"matrix": {"v": [1], "include": ["${{ inputs.i }}"]}}},
            {"strategy": {"matrix": {"v": [1], "exclude": ["${{ inputs.e }}"]}}},
            {"strategy": {"matrix": [1]}},
            {"strategy": [1]},
            {"strategy": {"matrix": {"v": {"a": 1}}}},
            {"strategy": {"matrix": {"v": 1}}},
            {"strategy": {"matrix": {"v": [1], "include": {"a": 1}}}},
            {"strategy": {"matrix": {"v": [1], "exclude": {"a": 1}}}},
            {"strategy": {"matrix": {"v": [1], "include": [1]}}},
            {"strategy": {"matrix": {"v": [1], "exclude": [["a"]]}}},
            {"strategy": {"matrix": {"v": [1], "exclude": [{"v": "${{ inputs.v }}"}]}}},
            # Nobody knows to which combination such an entry belongs.
            {"strategy": {"matrix": {"v": [1], "include": [{"v": "${{ inputs.v }}", "more": 1}]}}},
            {"strategy": {"matrix": {"v": ["${{ inputs.v }}"], "include": [{"v": "x", "more": 1}]}}},
            {"strategy": {"matrix": {"v": ["${{ inputs.v }}"], "exclude": [{"v": "x"}]}}},
            # Two kinds: GitHub takes 1, true and "1" for the same, and null, 0 and "" too.
            {"strategy": {"matrix": {"v": [1, 2], "exclude": [{"v": "1"}]}}},
            {"strategy": {"matrix": {"v": ["1", 2], "exclude": [{"v": "1"}]}}},
            {"strategy": {"matrix": {"v": [1, True], "include": [{"v": True, "w": "x"}]}}},
            {"strategy": {"matrix": {"v": [None, "x"], "exclude": [{"v": None}]}}},
            {"strategy": {"matrix": {"v": [{"a": 1, "b": 2}, {"a": 2}], "exclude": [{"v": {"a": 1}}]}}},
            # "Matrix exclude key 'w' does not match any key within the matrix", says GitHub, and no job runs.
            {"strategy": {"matrix": {"v": [1, 2], "exclude": [{"v": 2, "w": "x"}]}}},
            # Nobody knows which key that is.
            {"strategy": {"matrix": {"v": [1], "${{ inputs.k }}": [1]}}},
            {"strategy": {"matrix": {"v": [1], "include": [{"${{ inputs.k }}": 1}]}}},
            {"strategy": {"matrix": {"v": [1], "exclude": [{"${{ inputs.k }}": 1}]}}},
            # V is the key v, so these are two kinds as well.
            {"strategy": {"matrix": {"v": [1, 2], "include": [{"V": "1", "w": "x"}]}}},
        ]
        for job in cases:
            with self.subTest(job=job):
                self.assertIsNone(workflows.names_of("j", job))
        self.assertEqual(len(workflows.names_of("j", {"strategy": {"matrix": {"v": list(range(256))}}})), 256)
        self.assertIsNone(workflows.names_of("j", {"strategy": {"matrix": {"v": list(range(257))}}}))

    def test_no_matrix(self):
        self.assertEqual(workflows.names_of("build", {"runs-on": "x"}), [("build",)])
        self.assertEqual(workflows.names_of("build", {"name": "Build"}), [("Build",)])

    def test_any(self):
        expr = "${{ inputs.a }}"
        self.assertEqual(workflows.names_of("c", {"name": "Check", "strategy": {"matrix": {"v": [expr]}}}), [("Check", ANY)])
        self.assertEqual(workflows.names_of("c", {"name": "x ${{ matrix.v }}", "strategy": {"matrix": {"v": [expr]}}}), [("x", ANY)])
        self.assertEqual(workflows.names_of("c", {"name": "  a ${{ github.sha }} b  "}), [("a ", ANY, " b")])
        job = {"uses": USES, "strategy": {"matrix": {"v": ["x", None]}}}
        self.assertEqual(workflows.names_of("calls", job), [("calls (x) / ", ANY), ("calls / ", ANY)])

    def test_what_nobody_knows_can_be_everything(self):
        """Also empty, blank or long. Every name that GitHub writes then has to fit the one that is only partly known."""
        def names(name, value):
            return workflows.names_of("key", {"name": name, "strategy": {"matrix": {"w": ["known"], "v": [value]}}})
        for name in ("Check", " Check ", "", "C" * 97, "C" * 96 + " x", "C" * 100, "C" * 101,
                     "x ${{ matrix.v }}", "${{ matrix.v }} x", "x ${{ matrix.v }} ${{matrix.V}} ", "${{ matrix.v }} - ${{ matrix.v }}",
                     "${{ matrix.v }}", "${{ matrix.v }} ${{ matrix.v }}"):
            (partly,) = names(name, "${{ inputs.a }}")
            self.assertIn(ANY, partly)
            for value in ("", " ", None, "v", " v ", "v" * 101, 1.5, True):
                with self.subTest(name=name, value=value):
                    self.assertTrue(workflows.same_name(partly, *names(name, value)))
        self.assertEqual(names("C" * 101, "${{ inputs.a }}"), [("C" * 97, ANY)])
        self.assertEqual(names(" ${{ inputs.a }}  b ${{ matrix.w }}  ${{ inputs.a }}", 1), [(ANY, "b known", ANY)])
        self.assertEqual(names("a ${{ inputs.a }}${{ inputs.b }} b", 1), [("a ", ANY, " b")])

    def test_blanks_beside_an_empty_value(self):
        """The job `written` of the same pull request, and its names as GitHub has written them."""
        name = "written ${{ matrix.v }} ${{ matrix.V }} ${{ matrix['v'] }} ${{ format('{0}', matrix.v) }}"
        forms = workflows.names_of("written", {"name": name, "strategy": {"matrix": {"v": [1.0, True, None]}}})
        self.assertEqual(forms, [("written 1 1", ANY), ("written true true", ANY), ("written", ANY)])
        for form, written in zip(forms, ("written 1 1 1 1", "written true true true true", "written")):
            self.assertTrue(workflows.same_name(form, (written,)))

    def test_a_name_that_is_empty_or_no_text(self):
        """No name is empty: the key takes its place. That, and Object for a table, stands in the source of actions/runner."""
        matrix = {"strategy": {"matrix": {"v": ["", "x"], "w": ["y"]}}}
        for name, want in ((None, "key"), ("", "key"), (5, "5"), (1.0, "1"), (True, "true")):
            self.names("key", {"name": name} | matrix, [f"{want} (y)", f"{want} (x, y)"])
        self.names("key", {"name": "${{ matrix.v }}"} | matrix, ["key (y)", "x"])
        values = [{"os": "linux"}, ["a"], "b"]
        self.names("key", {"name": "on ${{ matrix.v }}", "strategy": {"matrix": {"v": values}}}, [("on", ANY), ("on", ANY), "on b"])

    def test_skipped_table(self):
        """Jobs that did not run, and the one name that GitHub has written for each, in the same pull request at commit 6b385a18."""
        two = {"strategy": {"matrix": {"v": [1, 2]}}}
        for key, job, want in (
                ("s1", two | {"name": "Image", "if": False}, "Image"),
                ("s2", two | {"name": "Build ${{ matrix.v }} end", "if": False}, "Build ${{ matrix.v }} end"),
                ("s3", two | {"if": False}, "s3"),
                ("s4", two | {"name": "called ${{ matrix.v }}", "if": False, "uses": USES}, "called ${{ matrix.v }}"),
                ("s5", two | {"name": "some ${{ matrix.v }}", "if": "${{ github.event_name == 'push' }}"}, "some ${{ matrix.v }}"),
                ("s6", {"name": "plain ${{ github.event_name }} with an expression", "if": False},
                 "plain ${{ github.event_name }} with an expression"),
                ("s7", {"name": "called without a matrix", "if": False, "uses": USES}, "called without a matrix"),
                ("after", two | {"name": "after ${{ matrix.v }}", "needs": "s1"}, "after ${{ matrix.v }}")):
            with self.subTest(key=key):
                skipped = [check for check in workflows.checks_of(YML, key, job) if check.which == workflows.SKIPPED]
                self.assertEqual(skipped, [(YML, key, workflows.SKIPPED, (want,))])
                ran = workflows.checks_of(YML, key, {field: value for field, value in job.items() if field not in ("if", "needs")})
                self.assertNotIn(workflows.SKIPPED, [check.which for check in ran])

    def test_a_skipped_name_that_nobody_has_seen(self):
        """Is a long one cut, and does GitHub show more than the first line of the text? Only the beginning is sure."""
        for name, want in (("C" * 100, ("C" * 100,)), ("C" * 101, ("C" * 97, ANY)),
                           ("Tests \nand more", ("Tests", ANY)), (" Tests\n", ("Tests",))):
            with self.subTest(name=name):
                (check,) = [one for one in workflows.checks_of(YML, "key", {"name": name, "if": False}) if one.which == workflows.SKIPPED]
                self.assertEqual(check.name, want)

    def test_letters_table(self):
        """The three combinations of the job `letters`, as GitHub has written them in the same pull request at commit 6b385a18."""
        job = {"strategy": {"matrix": {"v": ["x", "y"], "include": [{"V": "y", "w": "hit"}, {"V": "z"}]}}}
        combinations = [check.which for check in workflows.checks_of(YML, "letters", job)]
        self.assertEqual(combinations, ['{"v":"x"}', '{"v":"y","w":"hit"}', '{"V":"z"}'])
        self.names("letters", job, ["letters (x)", "letters (y)", "letters (z)"])
        self.assertEqual(workflows.matrix_values(job, "${{ matrix.v }}"), ["x", "y", "z"])

    def test_letters_of_other_keys(self):
        """The same for exclude, and for a key that only include has."""
        self.names("j", {"strategy": {"matrix": {"Arch": ["x", "y"], "exclude": [{"aRCH": "x"}]}}}, ["j (y)"])
        job = {"name": "${{ matrix.w }}", "strategy": {"matrix": {"v": ["x"], "include": [{"w": 1}, {"W": 2}]}}}
        self.assertEqual(workflows.checks_of(YML, "j", job), [(YML, "j", '{"v":"x","w":2}', ("2",))])

    def test_too_many_combinations(self):
        """What exclude takes away counts, too, and such a work is never begun."""
        def names(more, sizes, left):
            matrix = {key: list(range(size)) for key, size in zip("abcdefgh", sizes)} | more
            return workflows.names_of("j", {"strategy": {"matrix": matrix | {"exclude": [{"a": one} for one in range(left, sizes[0])]}}})
        self.assertEqual(len(names({}, (100, 10), 5)), 50)
        self.assertIsNone(names({}, (7, 11, 13), 1))
        with mock.patch.object(workflows.itertools, "product") as product:
            self.assertIsNone(names({"include": [{"a": 1, "z": 1}]}, (100,) * 8, 0))
        product.assert_not_called()

    def test_matrix_values(self):
        job = {"strategy": {"matrix": {"v": ["x", "y"]}}}
        self.assertEqual(workflows.matrix_values(job, "${{ matrix.v }}"), ["x", "y"])
        self.assertEqual(workflows.matrix_values(job, "${{ matrix.V }}"), ["x", "y"])
        self.assertEqual(workflows.matrix_values(job, "${{matrix.v}}"), ["x", "y"])
        self.assertIsNone(workflows.matrix_values({"strategy": {"matrix": {"include": [{"a": 1}, {"b": 2}]}}}, "${{ matrix.a }}"))
        self.assertIsNone(workflows.matrix_values({"strategy": {"matrix": {"v": [["a", "b"]]}}}, "${{ matrix.v }}"))
        self.assertIsNone(workflows.matrix_values(job, "${{ github.sha }}"))
        self.assertIsNone(workflows.matrix_values(job, "v"))
        node = {"strategy": {"matrix": {"node-version": [18, 20]}}}
        self.assertEqual(workflows.matrix_values(node, "${{ matrix.node-version }}"), [18, 20])
        self.assertIsNone(workflows.matrix_values({"strategy": {"matrix": {"v": [True]}}}, "${{ matrix.v }}"))
        self.assertIsNone(workflows.matrix_values({"runs-on": "x"}, "${{ matrix.v }}"))

    def test_same_name(self):
        self.assertTrue(workflows.same_name(("a",), ("a",)))
        self.assertFalse(workflows.same_name(("a",), ("b",)))
        self.assertTrue(workflows.same_name(("a", ANY), ("ab",)))
        self.assertTrue(workflows.same_name(("a", ANY), ("a",)))
        self.assertFalse(workflows.same_name(("a", ANY), ("b",)))
        self.assertTrue(workflows.same_name(("a", ANY, "c"), ("axc",)))
        self.assertTrue(workflows.same_name(("calls (x) / ", ANY), ("calls (x) / another one",)))
        for one, two, can in ((("a", ANY), ("ab", ANY), True), (("a", ANY), ("b", ANY), False), ((ANY, "a"), (ANY, "ba"), True),
                              ((ANY, "a"), (ANY, "b"), False), (("a", ANY), (ANY, "b"), True), (("a", ANY, "c"), ("a", ANY, "b"), False),
                              ((ANY, "a", ANY), (ANY, "b", ANY), True), ((ANY, "a", ANY, "b", ANY), ("b a",), False),
                              ((ANY, "a", ANY, "b", ANY), ("a\nb",), True), (("ab", ANY, "bc"), ("abc",), False),
                              (("ab", ANY, "bc"), ("abbc",), True), (("*", ANY), ("x",), False), (("a?", ANY), ("ab",), False),
                              (("[a]", ANY), ("a",), False), (("[a]", ANY), ("[a]*",), True)):
            with self.subTest(one=one, two=two):
                self.assertEqual((workflows.same_name(one, two), workflows.same_name(two, one)), (can, can))

    def test_a_partly_known_name_is_compared_with_every_other(self):
        """Also when the job with the other name comes first."""
        known, partly, other = "Build x", "Build ${{ github.ref }}", "Check"
        for names, want in (((known, partly), 1), ((partly, known), 1), ((partly, partly), 1), ((partly, other), 0), ((other, partly), 0)):
            with self.subTest(names=names):
                checks = [check for key, name in zip("ab", names) for check in workflows.checks_of(YML, key, {"name": name})]
                self.assertEqual(len(workflows.pairs_with_same_name(checks)), want)

    def test_large_matrices_are_compared_fast(self):
        """Two times 256 names are 65536 pairs. One that is all known is looked up, and not compared at all."""
        def problems(name):
            job = {"name": name, "strategy": {"matrix": {"a": list(range(16)), "b": list(range(16))}}}
            return workflows.pairs_with_same_name(workflows.checks_of(OTHER, "one", job) + workflows.checks_of(YML, "two", job))
        name = "the program ${{ matrix.a }} for a machine with a long name " * 3 + "${{ matrix.b }}"
        with mock.patch.object(workflows, "same_name", side_effect=AssertionError("it was compared")):
            known = problems(name)
        start = time.process_time()
        partly = problems("${{ github.ref }} " + name)
        self.assertLess(time.process_time() - start, 5)
        rest = ("workflows", f"{OTHER},{YML}", "same-name", f"{workflows.MORE}: 236 of job one ({OTHER}) and job two ({YML})")
        for found in known, partly:
            self.assertEqual((len(found), found[-1]), (21, rest))


def workflow(*jobs, name="Tests", on="pull_request"):
    """The text of a workflow file out of the texts of its jobs."""
    return f"name: {name}\non:\n  {on}:\npermissions:\n  contents: read\njobs:\n" + "".join(jobs)


def named(key, name):
    return f"  {key}:\n    name: {name}\n" + STEP


def with_matrix(key, name, matrix_text):
    return f"  {key}:\n    name: {name}\n    strategy:\n{matrix_text}" + STEP


def calls(key, uses, matrix_text=""):
    text = f"  {key}:\n    uses: {uses}\n"
    if matrix_text:
        text += f"    strategy:\n{matrix_text}"
    return text


def lists(**values):
    """The matrix with these lists."""
    return "      matrix:\n" + "".join(f"        {key}: {json.dumps(value)}\n" for key, value in values.items())


def skippable(job):
    return job.replace("    runs-on:", "    if: github.event_name == 'push'\n    runs-on:")


def about_names(said):
    """The findings about names that no exception has covered."""
    return [line for line in said.splitlines() if ":same-name:" in line and not line.startswith("used: ")]


def exceptions(findings):
    listed = (f'[[finding]]\nid = {json.dumps(one)}\nreason = "one"\nuntil = "{test_workflows.UNTIL}"\n' for one in findings)
    return {".github/workflow-exceptions.toml": "".join(listed)}


TWO = "        v:\n          - x\n          - x\n"
BAD = "      matrix: ${{ inputs.m }}\n"
ONE = "two checks with the same name: Same ("
CANT = f"the names of the checks of this matrix cannot be known, and {workflows.NEVER}: Same ("
SAME = "Same ${{ matrix.a }}"  # each value of another list is one more check with the same name


class Findings(unittest.TestCase):

    def setUp(self):
        self.case = test_workflows.TheCheck()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_two_jobs_one_file(self):
        word = ONE + ".github/workflows/tests.yml, job a) and Same (.github/workflows/tests.yml, job b)"
        self.case.red(word, {YML: workflow(named("a", "Same"), named("b", "Same"))})

    def test_two_jobs_two_files(self):
        word = ONE + ".github/workflows/other.yml, job tests) and Same (.github/workflows/tests.yml, job a)"
        self.case.red(word, {YML: workflow(named("a", "Same")), OTHER: test_workflows.other("Same")})

    def test_three_jobs(self):
        said = self.case.red(ONE, {YML: workflow(named("a", "Same"), named("b", "Same"), named("c", "Same"))})
        for first, second in (("a", "b"), ("a", "c"), ("b", "c")):
            self.assertIn(f"Same (.github/workflows/tests.yml, job {first}) and Same (.github/workflows/tests.yml, job {second})", said)
        self.assertEqual(said.count(ONE), 3)

    def test_moved_jobs(self):
        word = ONE + ".github/workflows/tests.yml, job a) and Same (.github/workflows/tests.yml, job b)"
        self.case.red(word, {YML: workflow(named("a", "Same"), named("b", "Same"))})
        self.case.red(word, {YML: workflow(named("b", "Same"), named("a", "Same"))})

    def test_one_matrix(self):
        one = 'Same (x) (.github/workflows/tests.yml, job m, {"v":"x"})'
        said = self.case.red(one, {YML: workflow(with_matrix("m", "Same", "      matrix:\n" + TWO))})
        self.assertEqual(about_names(said), [f"workflows:{YML}:same-name:two checks with the same name: {one} and {one}"])

    def test_both_exact_jobs(self):
        """File, key, the whole combination, and the name that GitHub writes, with one sign for what nobody knows."""
        job = with_matrix("m", "Build", lists(b=["x"], a=[1], include=[{"c": ""}]))
        said = self.case.red("Build", {YML: workflow(job), OTHER: test_workflows.other("Build ${{ github.ref }}")})
        self.assertEqual(about_names(said), [
            f"workflows:{OTHER},{YML}:same-name:two checks with the same name: "
            f'Build… ({OTHER}, job tests) and Build (x, 1) ({YML}, job m, {{"a":1,"b":"x","c":""}})'])

    def test_a_skipped_job_has_the_name_of_another(self):
        """It counts as passed, so its name is said, also when nobody knows its matrix. Without an `if` there is no such name."""
        other = {OTHER: test_workflows.other("Image")}
        self.case.green(other | {YML: workflow(with_matrix("m", "Image", lists(v=[1, 2])))})
        both = (f"workflows:{OTHER},{YML}:same-name:two checks with the same name: "
                f"Image ({OTHER}, job tests) and Image ({YML}, job m, skipped)")
        said = self.case.red(both, {YML: workflow(skippable(with_matrix("m", "Image", lists(v=[1, 2]))))})
        self.assertEqual(about_names(said), [both])
        said = self.case.red(both, {YML: workflow(skippable(with_matrix("m", "Image", BAD)))})
        self.assertEqual(len(about_names(said)), 2)

    def test_a_job_and_the_same_job_skipped_are_no_pair(self):
        jobs = named("a", "Same"), with_matrix("m", "Other", lists(v=["", "x"])), with_matrix("n", "Third ${{ github.ref }}", lists(v=[1]))
        self.case.green({YML: workflow(*map(skippable, jobs))})

    def test_the_order_in_the_file_changes_nothing(self):
        """Also not which pairs are the first 20 of the 32 that both jobs have."""
        said = [about_names(self.case.red("same-name", {YML: workflow(*(with_matrix(key, SAME, lists(a=a, b=b)) for key in keys))}))
                for keys, a, b in (("mn", [1, 2], [1, 2, 3, 4]), ("nm", [2, 1], [3, 1, 4, 2]))]
        self.assertEqual(*said)
        self.assertEqual(len(said[0]), 12 + 12 + 21)
        self.assertEqual(said[0][-1], f"workflows:{YML}:same-name:{workflows.MORE}: 12 of job m ({YML}) and job n ({YML})")

    def test_what_is_more_than_20_pairs_has_no_exception(self):
        """20 pairs are 20 findings. 21 are one more, for the rest, and it stays when all of them have an exception."""
        four, five = ({"name": "Same", "strategy": {"matrix": {"include": [{"a": "x"}] * size}}} for size in (4, 5))
        found = workflows.pairs_with_same_name(workflows.checks_of(YML, "m", four) + workflows.checks_of(YML, "n", five))
        self.assertEqual((len(found), workflows.MORE in str(found)), (6 + 10 + 20, False))
        said = about_names(self.case.red(workflows.MORE, {YML: workflow(with_matrix("m", SAME, lists(a=["x"], b=list(range(7)))))}))
        rest = f"workflows:{YML}:same-name:{workflows.MORE}: 1 of job m ({YML}) and job m ({YML})"
        self.assertEqual((len(said), said[-1]), (21, rest))
        self.assertEqual(about_names(self.case.red("that were used: 20", exceptions(said))), [rest])

    def one_more_pair(self, before, after, new, times=1):
        """The only pair of before has an exception. After the change just the new one is red."""
        said = about_names(self.case.red("same-name", {YML: workflow(*before)}))
        self.assertEqual(len(said), 1)
        self.case.green(exceptions(said))
        said = about_names(self.case.red(new, {YML: workflow(*after)}))
        self.assertEqual(said, [f"workflows:{YML}:same-name:two checks with the same name: {new}"] * times)

    def test_an_exception_for_one_pair_of_a_matrix_covers_no_other(self):
        first, entry = [{"a": "x", "b": 1}, {"a": "x", "b": 2}, {"a": "y", "b": 1}], {"a": "y", "b": 2}
        self.one_more_pair([with_matrix("m", SAME, lists(include=first))], [with_matrix("m", SAME, lists(include=[entry, *first]))],
                           f'Same y ({YML}, job m, {{"a":"y","b":1}}) and Same y ({YML}, job m, {{"a":"y","b":2}})')

    def test_an_exception_for_one_pair_covers_no_other_with_the_same_words(self):
        entry, one = {"a": "x"}, f'Same x ({YML}, job m, {{"a":"x"}})'
        self.one_more_pair([with_matrix("m", SAME, lists(include=[entry] * 2))], [with_matrix("m", SAME, lists(include=[entry] * 3))],
                           f"{one} and {one}", times=2)

    def test_an_exception_for_two_jobs_covers_no_other_pair_of_them(self):
        first = with_matrix("m", SAME, lists(a=["x", "y"]))
        self.one_more_pair([first, with_matrix("n", SAME, lists(a=["x", "z"]))], [first, with_matrix("n", SAME, lists(a=["y", "x"]))],
                           f'Same y ({YML}, job m, {{"a":"y"}}) and Same y ({YML}, job n, {{"a":"y"}})')

    def test_an_exception_for_two_jobs_covers_no_skipped_one(self):
        both = named("a", "Same"), named("b", "Same")
        self.one_more_pair(both, [both[0], skippable(both[1])], f"Same ({YML}, job a) and Same ({YML}, job b, skipped)")

    def test_matrix_cannot_be_known(self):
        word = CANT + ".github/workflows/tests.yml, job m)"
        said = self.case.red(word, {YML: workflow(with_matrix("m", "Same", BAD), named("n", "Same"))})
        self.assertEqual(said.count(CANT), 1)
        self.assertNotIn(ONE, said)

    def test_a_matrix_that_nobody_knows_has_no_exception(self):
        """The words would be the same for every other matrix that somebody puts in its place."""
        said = about_names(self.case.red(CANT, {YML: workflow(with_matrix("m", "Same", BAD))}))
        self.assertEqual(about_names(self.case.red("that were used: 0", exceptions(said))), said)

    def test_called_workflow_two_jobs(self):
        word = ONE + ".github/workflows/called.yml, job p) and Same (.github/workflows/called.yml, job q)"
        called = workflow(named("p", "Same"), named("q", "Same"), name="Called", on="workflow_call")
        self.case.red(word, {YML: workflow(named("main", "Main"), calls("call", USES)), CALLED: called})

    def test_called_workflow_green_with_others(self):
        called = workflow(named("p", "Main"), name="Called", on="workflow_call")
        self.case.green({YML: workflow(named("main", "Main"), calls("call", USES)), CALLED: called})

    def test_an_old_exception_covers_nothing_new(self):
        word = ONE + ".github/workflows/tests.yml, job a) and Same (.github/workflows/tests.yml, job b)"
        self.case.commit({YML: workflow(named("a", "Same"), named("b", "Same"))})
        self.case.green(exceptions([f"workflows:{YML}:same-name:{word}"]))
        self.case.green({YML: workflow(named("b", "Same"), named("a", "Same"))})
        base = self.case.git("rev-parse", "HEAD")
        self.case.red("job b) and Same (.github/workflows/tests.yml, job c)", {YML: workflow(*(named(key, "Same") for key in "abc"))})
        self.case.git("reset", "-q", "--hard", base)
        self.case.red("an exception is for a finding that is gone", {YML: workflow(named("b", "Same"), named("c", "Same"))})
