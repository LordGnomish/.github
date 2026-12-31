"""Which names do the jobs of a matrix get, and which of them can be the same?

The names in the two tables are the ones that GitHub has written on 31 December 2026 in pull request 41 of LordGnomish/.github.
"""
import json
import unittest
from collections import Counter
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
        self.assertEqual(workflows.names_of("c", {"name": "Check", "strategy": {"matrix": {"v": [expr]}}}), [("Check (", ANY)])
        self.assertEqual(workflows.names_of("c", {"name": "x ${{ matrix.v }}", "strategy": {"matrix": {"v": [expr]}}}), [("x ", ANY)])
        self.assertEqual(workflows.names_of("c", {"name": "  a ${{ github.sha }} b  "}), [("a ", ANY, " b")])
        job = {"uses": USES, "strategy": {"matrix": {"v": ["x", None]}}}
        self.assertEqual(workflows.names_of("calls", job), [("calls (x) / ", ANY), ("calls / ", ANY)])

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


TWO = "        v:\n          - x\n          - x\n"
BAD = "      matrix: ${{ inputs.m }}\n"
ONE = "two checks with the same name: Same ("
IN_ONE = "two checks with the same name in one matrix: Same ("
CANT = "the names of the checks of this matrix cannot be known: Same ("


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
        word = IN_ONE + ".github/workflows/tests.yml, job m)"
        said = self.case.red(word, {YML: workflow(with_matrix("m", "Same", "      matrix:\n" + TWO))})
        self.assertEqual(said.count(IN_ONE), 1)

    def test_matrix_cannot_be_known(self):
        word = CANT + ".github/workflows/tests.yml, job m)"
        said = self.case.red(word, {YML: workflow(with_matrix("m", "Same", BAD), named("n", "Same"))})
        self.assertEqual(said.count(CANT), 1)
        self.assertNotIn(ONE, said)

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
        finding = json.dumps(f"workflows:{YML}:same-name:{word}")
        listing = f"[[finding]]\nid = {finding}\nreason = \"one\"\nuntil = \"{test_workflows.UNTIL}\"\n"
        self.case.green({".github/workflow-exceptions.toml": listing})
        self.case.green({YML: workflow(named("b", "Same"), named("a", "Same"))})
        base = self.case.git("rev-parse", "HEAD")
        self.case.red("job b) and Same (.github/workflows/tests.yml, job c)", {YML: workflow(*(named(key, "Same") for key in "abc"))})
        self.case.git("reset", "-q", "--hard", base)
        self.case.red("an exception is for a finding that is gone", {YML: workflow(named("b", "Same"), named("c", "Same"))})
