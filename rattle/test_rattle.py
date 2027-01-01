"""rattle.py, tried without Rattle and Bazel, on example.rt and its lines in the list, which stand in example.tests.

Played stands in for both of them. test_rattle_files.py tries what is new since this came out of another repository, test_start.py how
it starts.
"""
import contextlib
import io
import json
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import rattle
from rattle import checksum, read

HERE = Path(__file__).resolve().parent
LAMP, DOOR, LIST, LOCK = "src/hue_lamp.rt", "door/src/main.rt", "tests/native.tests", "MODULE.bazel.lock"
SOURCE, WHOLE_LIST, MODULE = ((HERE / name).read_text(encoding="utf-8") for name in ("example.rt", "example.tests", "MODULE.bazel"))
TESTS, CONTRACTS = re.findall(r"#\[test\]\nfn (\w+)", SOURCE), re.findall(r"ensures (\w+) \{", SOURCE)
MISTAKES = re.findall(r'^(\S+) refuses "(.*)" for "(.+)" because of (\w+) in (\w+)$', WHOLE_LIST, re.M)
GOALS = "".join(f"error: `{function}` has goals that its tactic doesn't prove\n  --> {LAMP}:9:1\n"
                f"    goal returns-then-on-clause-{contract}, line 9 : what was asked\n"
                for contract, function in dict.fromkeys(it[3:] for it in MISTAKES if it[0] == LAMP))
UNPACK = rattle.unpack  # in most tests nothing is unpacked
KINDS = {list: "stringListValue", bool: "booleanValue", str: "stringValue", type(None): "nodep"}


class Played(unittest.TestCase):
    """A repository with one library in LAMP and one program in DOOR. All of it is right, and each test changes one thing."""

    ALL = "query", "test", "run", "run", "run"  # two for the files that are compiled, and one for the first planted mistake

    def setUp(self):
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.repo = Path(place.name, "repo")
        lines = ["# src/old.rt refuses nothing", "", *re.findall(f"(?m)^{LAMP} .*", WHOLE_LIST),
                 f"{DOOR} has 0 ensures, 0 requires, 0 #[total]", ""]
        for file, text in {LAMP: SOURCE, LIST: "\n".join(lines), DOOR: "fn main() {}\n", LOCK: (HERE / LOCK).read_text(encoding="utf-8"),
                           "MODULE.bazel": MODULE.replace("NAME", "a_home"), "../compiler": "one", "../bazel": "two",
                           "bazel-testlogs/hue_lamp_test/test.log": "ok      hue_lamp::nobody_reads_this\n"}.items():
            self.write(file, text)
        crates = {"//:hue_lamp": ("_library", "//:" + LAMP), "//:hue_lamp.dev": ("_dev", "//:" + LAMP),
                  "//:hue_lamp.tests": ("_library", "//:" + LAMP), "//:hue_lamp.tests.dev": ("_dev", "//:" + LAMP),
                  "//door:door": ("_binary", "//door:src/main.rt"), "//door:door.tests.dev": ("_dev", "//door:src/main.rt"),
                  "//:harness": ("_binary", "@rattle//bazel:plain.rt"), "//:harness.tests.dev": ("_dev", "@rattle//bazel:plain.rt")}
        self.rules = {label: {"kind": kind, "root": file, "srcs": [file], **rattle.COMPLETE}
                      for label, (kind, file) in crates.items()}
        self.rules["//:hue_lamp_files"] = {"kind": "filegroup", "srcs": ["//:src/more.rt"]}
        self.rules["//:hue_lamp_test"] = {"kind": "_crate_test", "crate": "//:hue_lamp.tests"}
        self.commit, self.changes, self.ran, self.exit = "a1b2c3", "", TESTS[:], 0
        # The tests that run in another target than that of the library, and what somebody writes into the log beside the runner.
        self.others, self.printed = {}, ""
        # The commit of the repository, and what git says is not as in it.
        self.head, self.beside = "0123456789" * 4, ""
        # What the prover says of the file as it is, and of a file with a mistake.
        self.looks = {SOURCE: ("", 0), "changed": (GOALS, 1)}
        self.asked, self.planted = [], []
        # Which files were not as they were, each time when the prover looked at a crate with its tests. And which files nobody compiles.
        self.looked, self.not_compiled = [], []
        patch = mock.patch.multiple(
            rattle, ROOT=self.repo, RATTLE=Path(place.name), COMPILER=self.repo / "../compiler", run_program=self.run_program,
            unpack=mock.Mock(), RIGHT={**rattle.RIGHT, "Rattle": self.commit, "compiler": checksum(self.repo / "../compiler"),
                   "Bazel": checksum(self.repo / "../bazel")})
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, file, text):
        (self.repo / file).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / file).write_text(text, encoding="utf-8")

    def run_program(self, command, cwd=None, **_):
        """Stands in for git, for Bazel, and for the program that has the prover look at a crate."""
        states = {"HEAD": f"{self.head}\n", "--porcelain": self.beside} if str(self.repo) in command else {}
        said, code = ({"HEAD": self.commit, "--porcelain": self.changes} | states).get(command[-1], ""), 0
        if len(command) == 1:
            if self.asked[-1][-1].endswith(".tests.dev"):  # it refuses every file that it compiles and that is not as it was
                files = [str(file.relative_to(self.repo)) for kind in ("rt", "rs", "json") for file in self.repo.rglob(f"*.{kind}")]
                self.looked.append([file for file in files if (self.copy / file).read_text(encoding="utf-8") != read(file)])
                lines = {file: read(file).count("\n") + 2 for file in self.looked[-1] if file not in self.not_compiled}
                errors = "".join(f"error: expected an item\n   --> {file}:{line}:1\n" for file, line in lines.items())
                return SimpleNamespace(returncode=len(lines), stdout="", stderr=errors)
            self.planted.append((self.copy / LAMP).read_text(encoding="utf-8"))
            said, code = self.looks.get(self.planted[-1], self.looks["changed"])
        elif command[0].endswith("/bazel"):
            place = f"{self.repo}/../proved"
            self.assertEqual(command[1:5] + command[6:7], ["--batch", "--ignore_all_rc_files", f"--output_user_root={place}",
                                                           f"--output_base={place}/base", "--lockfile_mode=error"])
            self.asked.append(command[5:6] + command[7:])
            if command[5] == "query":
                said = "\n".join(json.dumps({"rule": {"name": label, "ruleClass": rule["kind"], "attribute": [
                    {"name": fact, KINDS[type(it)]: it} for fact, it in rule.items()]}}) for label, rule in self.rules.items())
            elif command[5] == "test":
                code = self.exit
                for label in (word for word in command if word.endswith("_test")):
                    names = self.others.get(label, self.ran)
                    log = "".join(f"ok      hue_lamp::{name}\n" for name in names) + "ignored hue_lamp::more\n"
                    log += f"{self.printed}{len(names)} passed, 0 failed\n"
                    self.write(f"{place}/base/execroot/_main/bazel-out/k8-fastbuild/testlogs/{label.strip('/:')}/test.log", log)
            else:
                self.copy = Path(cwd)
                self.assertFalse((self.copy / "bazel-testlogs").exists())
        return SimpleNamespace(returncode=code, stdout=said, stderr=said)

    def prove(self):
        self.asked.clear()
        shutil.rmtree(self.repo / "../proved", ignore_errors=True)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            rattle.prove(self.repo / "../release", self.repo / "../bazel", self.repo / "../proved")
        return said.getvalue()

    def assert_red(self, reason, *asked):
        """It ends for this reason, and before that Bazel was only asked for this."""
        with self.assertRaisesRegex(SystemExit, "(?s)^red: .*" + reason):
            self.prove()
        self.assertEqual([words[0] for words in self.asked], list(asked))


class TheList(Played):
    def test_everything_is_right(self):
        changes = [change for file, *change in MISTAKES if file == LAMP]
        first, *mistakes, end = self.prove().splitlines()
        self.assertEqual(first, f"commit {self.head}")
        self.assertEqual(end, f"green: all crates are proved, {len(TESTS)} tests ran, "
                              f"and the prover refused {len(changes)} planted mistakes")
        self.assertEqual([line.partition(". Also open: ")[0] for line in mistakes], re.findall(f"(?m)^{LAMP} refuses .*", WHOLE_LIST))
        query, test, *brackets, run = self.asked
        self.assertEqual(query, ["query", "--output=streamed_jsonproto", "//..."])
        self.assertEqual(test, ["test", "--jobs=1", "--keep_going", "--nocache_test_results", "--test_output=errors",
                                *(label for label in self.rules if not label.endswith(".dev"))])
        self.assertEqual([words[-1] for words in brackets], ["//:hue_lamp.tests.dev", "//door:door.tests.dev"])
        self.assertEqual(self.looked, [[], [LAMP], [], [DOOR]])
        self.assertEqual(run[2:], ["//:hue_lamp.dev"])
        self.assertEqual(self.planted, [SOURCE, *(SOURCE.replace(right, wrong) for wrong, right, *_ in changes)])

    def test_a_test_that_is_lost(self):
        self.write(LAMP, SOURCE.replace("#[test]\nfn hue_on_full", "fn hue_on_full"))
        self.assert_red("only in tests/native.tests: src/hue_lamp.rt tests hue_on_full$", "query")

    def test_a_test_with_another_name(self):
        self.write(LAMP, SOURCE.replace("fn hue_on_full", "fn hue_on_fill"))
        self.assert_red("only in tests/native.tests: .* hue_on_full\n .*only in the sources: .* hue_on_fill$", "query")

    def test_one_more_test_that_is_not_in_the_list(self):
        self.write(LAMP, SOURCE + "#[test]\n#[should_panic(expected = \"x\")]\nfn more() {}\n")
        self.assert_red("only in the sources: src/hue_lamp.rt tests more$", "query")

    def test_the_same_name_of_a_test_in_two_crates(self):
        self.write(DOOR, "#[test]\nfn hue_on_full() {}\n")
        self.write(LIST, read(LIST) + f"{DOOR} tests hue_on_full")
        self.assert_red("the name of a test stands only once in the whole repository\n    hue_on_full\n    hue_on_full$", "query")

    def test_a_test_that_stands_in_the_sources_and_does_not_run(self):
        self.ran.remove("hue_on_full")
        self.assert_red("only in tests/native.tests: src/hue_lamp.rt tests hue_on_full$", "query", "test")
        for end in "", f"{len(TESTS)} passed, 0 failed\n":
            self.printed = f"ok      hue_lamp::hue_on_full\n{end}"  # another test says so, and not the runner
            self.assert_red("the log of //:hue_lamp_test names other tests than it has counted$", "query", "test")

    def test_a_test_that_only_runs_in_another_crate(self):
        self.ran.remove("hue_on_full")
        self.others["//:more_test"] = ["hue_on_full"]
        for crate in "@rattle//library/core:core.tests", "//door:door.tests":
            with self.subTest(crate=crate):
                self.rules["//:more_test"] = {"kind": "_crate_test", "crate": crate}
                self.rules["//door:door.tests"] = self.rules["//door:door"] | {"kind": "_library"}
                self.assert_red("only in tests/native.tests: src/hue_lamp.rt tests hue_on_full\n"
                                "    only in the run: //:more_test tests hue_on_full$", "query", "test")

    def test_a_test_target_that_no_step_runs(self):
        self.rules["//:more_test"] = {"kind": "_crate_test", "tags": ["manual"]}
        self.assert_red("only in the run: //:more_test tests hue_on_full", "query", "test")
        self.assertIn("//:more_test", self.asked[1])
        del self.rules["//:more_test"], self.rules["//:hue_lamp_test"]
        self.assert_red("no test of these libraries ran\n    //:hue_lamp$", "query", "test")

    def test_nothing_starts_with_another_tool(self):
        for file, name in (("../compiler", "compiler"), ("../bazel", "Bazel")):
            with self.subTest(name=name):
                right = read(file)
                self.write(file, right + "\n")
                self.assert_red(f"nothing starts\n    another {name}: [0-9a-f]{{64}}$")
                self.write(file, right)
        for self.commit, self.changes in (("a1b2c4", ""), ("a1b2c3", "\n M rattle/library/core/src/lib.rt")):
            with self.subTest(commit=self.commit):
                self.assert_red(f"nothing starts\n    another Rattle: {self.commit}{self.changes}$")

    def test_a_proof_that_fails_although_all_tests_pass(self):
        self.exit = 1
        self.assert_red("bazel test failed", "query", "test")

    def test_a_crate_whose_proof_would_not_be_complete(self):
        wrong = {"proved": False, "proves_on_build": False, "unproved": ["a"], "axioms": ["a"], "shims": "//:a"}
        for fact, it in wrong.items():
            with self.subTest(fact=fact), mock.patch.dict(self.rules["//:hue_lamp"], {fact: it}):
                self.assert_red("not be complete\n    //:hue_lamp$", "query")

    def test_a_crate_that_does_not_say_whether_its_proof_is_complete(self):
        for fact in rattle.COMPLETE:
            with self.subTest(fact=fact), mock.patch.dict(self.rules["//:hue_lamp"]):
                del self.rules["//:hue_lamp"][fact]
                self.assert_red("not be complete\n    //:hue_lamp$", "query")

    def test_a_contract_that_is_taken_out(self):
        line = "    ensures never_another_number { result ≤ 2 }\n"
        for old, new, numbers in ((line, "", "17 ensures, 0 requires, 3"), (line, "//" + line, "17 ensures, 0 requires, 3"),
                                  (line, f"/*{line}*/", "17 ensures, 0 requires, 3"), ("#[total]\n", "", "18 ensures, 0 requires, 2"),
                                  (line, line + "    requires { ⊥ }\n", "18 ensures, 1 requires, 3"),
                                  (line, line + "    requires{ ⊥ }\n", "18 ensures, 1 requires, 3"),
                                  ("\npub fn hue_power", "#[ total ]pub fn hue_power", "18 ensures, 0 requires, 4")):
            with self.subTest(new=new, numbers=numbers):
                self.write(LAMP, SOURCE.replace(old, new, 1))
                self.assert_red(f"only in the sources: src/hue_lamp.rt has {numbers} #", "query")

    def test_words_in_a_text_or_a_comment(self):
        said = "fn a() ensures b { #[test] fn c() requires {} #[total]"
        self.write(LAMP, f'{SOURCE}const A: &str = "{said} // /*"; // {said} "\n/* /* */ {said} */ const B: &str = r#"" {said}"#;\n')
        self.looks[read(LAMP)] = "", 0
        self.prove()
        self.write(LAMP, SOURCE + 'const C: &str = "https://example.com"; fn more() ensures never_more { ⊤ } {}\n')
        self.assert_red("only in the sources: .* has 19 ensures, .*\n .* because of never_more in more$", "query")

    def test_a_planted_mistake_that_is_not_refused_because_of_its_contract(self):
        for looks in ((GOALS, 0), (GOALS.replace(", line", "_2, line"), 1), (GOALS.replace("clause-", "clause-not_"), 1),
                      (GOALS.replace("    goal ", "    known "), 1), (GOALS.replace("returns-then-on", "other-requires"), 1),
                      (GOALS.replace("` has", "_2` has"), 1), (GOALS.replace(LAMP, DOOR), 1), ("", 1)):
            with self.subTest(looks=looks):
                self.looks["changed"] = looks
                self.assert_red('not refuse this mistake because of this contract\n    src/hue_lamp.rt refuses "', *self.ALL)

    def test_a_planted_mistake_that_does_not_even_compile(self):
        broken = f"error[E0308]: mismatched types\n  --> {LAMP}:9:1\n"
        for looks in (broken + GOALS, GOALS + broken, "error: this file cannot be read\n" + GOALS):
            self.looks["changed"] = looks, 1
            self.assert_red(r'not even compile, so it says nothing about the contract\n    src/hue_lamp.rt refuses "', *self.ALL)

    def test_a_goal_belongs_to_the_error_right_above_it(self):
        self.looks["changed"] = GOALS.replace("    goal ", f"warning: something else\n  --> {LAMP}:9:1\n    goal "), 1
        self.assert_red('not refuse this mistake because of this contract\n    src/hue_lamp.rt refuses "', *self.ALL)

    def test_what_else_stays_open_is_shown_and_not_red(self):
        first, *others = [" in ".join(it) for it in dict.fromkeys(it[3:] for it in MISTAKES if it[0] == LAMP)]
        self.assertIn(f"because of {first}. Also open: {', '.join(sorted(others))}\n", self.prove())
        self.looks["changed"] = GOALS + "    goal overflow_add-result, line 9 : a sum\n", 1
        self.assertIn(f", overflow_add-result in {others[-1].split()[-1]}\n", self.prove())

    def test_a_contract_without_a_planted_mistake(self):
        for word, number in (("because of never_another_number ", 1), (" refuses ", len(CONTRACTS))):
            with self.subTest(word=word):
                self.write(LIST, "".join(line for line in read(LIST).splitlines(True) if word not in line or line[0] == "#"))
                needed = r"\n    only in the sources: src/hue_lamp.rt needs a mistake because of never_\w+ in \w+"
                self.assert_red(f"same({needed}){{{number}}}$", "query")

    def test_a_contract_that_nobody_can_name(self):
        for new in ("ensures {", "ensures{", "ensures\n    {"):
            self.write(LAMP, SOURCE.replace("ensures never_another_number {", new))
            self.assert_red("in the sources: .* needs a mistake because of a contract without a name in hue_power_class$", "query")
        self.write(LAMP, SOURCE + "impl Door { fn hue_power_class() ensures never_another_number { ⊤ } {} }\n")
        self.write(LIST, read(LIST).replace("has 18 ensures", "has 19 ensures"))
        self.assert_red("only in the sources: src/hue_lamp.rt needs a mistake because of never_another_number in hue_power_class$", "query")
        # Nobody can see the name of a function that a macro makes. So its contract belongs to the one above, and no mistake fits.
        self.write(LAMP, SOURCE + "macro_rules! more { ($name:ident) => { fn $name() ensures never_more { ⊤ } {} } }\nmore!(one);\n")
        self.assert_red(f"only in the sources: src/hue_lamp.rt needs a mistake because of never_more in {TESTS[-1]}$", "query")

    def test_a_text_that_does_not_stand_exactly_once_in_its_file(self):
        self.write(LAMP, SOURCE.replace("return 2;", "return 1 + 1;") + "// if on {\n")
        self.assert_red("stands exactly once in its file(\n    src/hue_lamp.rt refuses .* for \"(return 2;|if on {)\" .*){3}$", "query")

    def test_a_crate_that_is_refused_before_a_mistake_is_planted(self):
        for self.looks[SOURCE] in ((GOALS, 1), (GOALS, 0), ("", 1)):
            self.assert_red("the prover refuses src/hue_lamp.rt before a mistake is planted$", *self.ALL)

    def test_the_names_that_a_macro_makes(self):
        text = "#[test]\nfn one() {}\nmacro_rules! m { () => { $(#[test]\nfn $name() {})+ } }\nm! {\n    two:\n        a: 1;\n    three:\n}"
        self.assertEqual(rattle.tests_in(text), ["one", "two", "three"])

    def test_the_compiler_comes_out_of_the_right_release_only(self):
        release, compiler, place = self.repo / "release", "rattle-0.2.0-linux-x86_64/rattle/build/rattle", self.repo / "build/rattle"
        with tarfile.open(release, "w:gz") as files:
            for file, name in ((LAMP, "rattle"), ("../bazel", compiler), (LAMP, compiler + "2")):
                files.add(self.repo / file, name)
        with mock.patch.object(rattle, "COMPILER", place):
            with self.assertRaisesRegex(SystemExit, "red: this is another release"):
                UNPACK(release)
            self.assertFalse(place.exists())
            with mock.patch.object(rattle, "RELEASE", checksum(release)):
                UNPACK(release)
        self.assertEqual((place.read_text(), place.stat().st_mode & 0o777), ("two", 0o700))


class TheExample(unittest.TestCase):
    def test_each_contract_has_a_planted_mistake_that_fits_the_example(self):
        self.assertEqual({contract for *_, contract, _ in MISTAKES}, set(CONTRACTS))
        self.assertEqual([right for _, _, right, *_ in MISTAKES if SOURCE.count(right) != 1], [])


if __name__ == "__main__":
    unittest.main()
