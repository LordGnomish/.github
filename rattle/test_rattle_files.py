"""rattle.py: every file is compiled and comes out of the commit, every library has a test that ran, something is proved, and the module
files are the right ones."""
import re
from types import SimpleNamespace
import unittest
from unittest import mock

import rattle
from test_rattle import DOOR, GOALS, LAMP, LIST, LOCK, MODULE, SOURCE, Played


class EveryFile(Played):
    def test_file_in_no_crate(self):
        self.write("src/more.rt", SOURCE)
        self.write("old/a.rt", SOURCE)
        for listed in "", "src/more.rt is not proved\n":
            with self.subTest(listed=listed):
                self.write(LIST, rattle.read(LIST) + listed)
                self.assert_red(r"these files are in no crate, so nobody proves them\n    old/a\.rt\n    src/more\.rt$", "query")

    def test_nobody_compiles(self):
        for file, label, asked in ((LAMP, "//:hue_lamp", ["run"]), (DOOR, "//door:door", ["run", "run"])):
            with self.subTest(file=file):
                self.not_compiled = [file]
                self.assert_red(rf"nobody compiles {file}, although it stands in {label}\.tests\.dev$", "query", "test", *asked)

    def test_file_with_only_tests(self):
        for label in ("//:hue_lamp", "//:hue_lamp.tests", "//:hue_lamp.dev", "//:hue_lamp.tests.dev"):
            self.rules[label]["srcs"] += ["//:src/tests.rs", "//:src/words.json"]
        self.write("src/tests.rs", "// nothing yet\n")
        self.write("src/words.json", "{}\n")
        more = "".join(f"{file} has 0 ensures, 0 requires, 0 #[total]\n" for file in ("src/tests.rs", "src/words.json"))
        self.write(LIST, rattle.read(LIST) + more)
        self.prove()
        self.assertEqual(self.looked, [[], [LAMP], ["src/tests.rs"], [], [DOOR]])
        self.not_compiled = ["src/tests.rs"]
        self.assert_red(r"nobody compiles src/tests\.rs, although it stands in //:hue_lamp\.tests\.dev$", "query", "test", "run")

    def prover_says(self, code, said, label, changed):
        """The prover says this of a crate with its tests, before or after a file of it is changed."""
        real = rattle.run_program

        def other(command, **options):
            done = real(command, **options)
            if len(command) == 1 and self.asked[-1][-1] == label and bool(self.looked[-1]) == changed:
                return SimpleNamespace(returncode=code, stdout="", stderr=said)
            return done

        return mock.patch.object(rattle, "run_program", other)

    def test_refused_before_anything_is_changed(self):
        for code, said in ((1, ""), (0, "error: something else\n")):
            with self.subTest(said=said), self.prover_says(code, said, "//door:door.tests.dev", changed=False):
                self.assert_red(r"the prover refuses //door:door\.tests\.dev before anything is changed$", "query", "test", "run", "run")

    def test_refused_for_another_reason_than_the_bracket(self):
        line = SOURCE.count("\n") + 2
        right, other = f"error: expected an item --> {LAMP}:{line}:1", f"error: expected an item --> {DOOR}:{line}:1"
        place, text = right.replace(f":{line}:", ":9:"), right.replace("an item", "it")
        for code, errors, more in ((137, [], "Killed\n"), (1, [], GOALS), (1, [right], GOALS), (0, [right], ""),
                                   (1, [other], ""), (1, [right, other], ""), (1, [place], ""), (1, [text], "")):
            said = "".join(error.replace(" -->", "\n  -->") + "\n" for error in errors) + more
            with self.subTest(said=said), self.prover_says(code, said, "//:hue_lamp.tests.dev", changed=True):
                below = re.escape("".join(f"\n    {error}" for error in errors))
                self.assert_red(rf"nobody compiles {LAMP}, although it stands in //:hue_lamp\.tests\.dev{below}$", "query", "test", "run")

    def test_crate_with_a_dot_in_its_name(self):
        for label in ("//:hue_lamp", "//:hue_lamp.tests"):
            self.rules[label.replace("lamp", "lamp.2")] = self.rules.pop(label)
        del self.rules["//:hue_lamp.dev"], self.rules["//:hue_lamp.tests.dev"]
        self.rules["//:hue_lamp_test"]["crate"] = "//:hue_lamp.2.tests"
        self.assert_red(rf"has a dot, so nobody can see whether these files are compiled\n    {LAMP}$", "query", "test", "run")


class TheCommit(Played):
    def test_something_that_is_not_in_the_commit(self):
        self.beside = f" M {LAMP}\n?? src/more.rt\n"
        self.assert_red(rf"something here is not as in this commit\n     M {LAMP}\n    \?\? src/more\.rt$")

    def test_link_in_a_crate(self):
        cases = {LAMP: LAMP, "door/src": DOOR, "proofs/Lib.antt": "proofs/Lib.antt", "specs/Lamp.antt": "specs/Lamp.antt"}
        for file, named in cases.items():
            with self.subTest(file=file):
                self.setUp()
                self.rules["//:hue_lamp"] |= {"proofs": ["//:proofs/Lib.antt", "@rattle//:a"], "specs": ["//:specs/Lamp.antt"]}
                self.write("proofs/Lib.antt", "")
                self.write("specs/Lamp.antt", "")
                (self.repo / file).rename(self.repo / "../elsewhere")
                (self.repo / file).symlink_to(self.repo / "../elsewhere")
                self.assert_red(rf"these files of a crate are links, so this commit does not say what is in them\n    {named}$", "query")
        self.setUp()
        self.rules["//:papers"] = {"kind": "filegroup", "srcs": ["//:a.md"]}
        (self.repo / "a.md").symlink_to(self.repo / "MODULE.bazel")
        self.prove()  # no crate has this one

    def test_files_in_rust_that_no_crate_has(self):
        self.write("web/src/main.rs", "fn main() {}\n")
        self.write("app/lib.rs", "")
        green, last = self.prove().splitlines()[-2:]
        self.assertTrue(green.startswith("green: "))
        self.assertEqual(last, ".rs files in no crate, so nobody looks at them here: 2, the first one is app/lib.rs")


class EveryLibrary(Played):
    def test_test_for_another_crate(self):
        self.rules["//:hue_lamp_test"]["crate"] = "//:another.tests"
        self.assert_red(r"no test of these libraries ran\n    //:hue_lamp$", "query", "test")

    def test_library_without_a_test(self):
        for label in ("//door:rooms", "//door:rooms.tests"):  # the second one only has the name of something that Bazel makes
            with self.subTest(label=label), mock.patch.dict(self.rules, {label: {**self.rules["//door:door"], "kind": "_library"}}):
                self.assert_red(rf"no test of these libraries ran\n    {label}$", "query", "test")
        self.rules["//:borrowed"] = {**self.rules["//:harness"], "kind": "_library"}
        self.prove()  # it has no file of this repository

    def test_all_tests_passed_over(self):
        self.ran = []
        self.assert_red(r"no test of these libraries ran\n    //:hue_lamp$", "query", "test")


class NothingProved(Played):
    def test_list_without_a_planted_mistake(self):
        self.write(LAMP, "#[test]\nfn hue_on_full() {}\n")
        lines = [f"{file} has 0 ensures, 0 requires, 0 #[total]\n" for file in (DOOR, LAMP)]
        self.write(LIST, "".join([*lines, f"{LAMP} tests hue_on_full\n"]))
        self.assert_red("tests/native.tests has no planted mistake, so nothing shows that the prover refuses anything$", "query")

    def test_no_crate_and_an_empty_list(self):
        self.rules.clear()
        self.write(LIST, "# Nothing yet\n")
        for file in (LAMP, DOOR):
            (self.repo / file).unlink()
        self.assert_red("tests/native.tests has no planted mistake, .*$", "query")


class TheModule(Played):
    RED = r"nothing starts\n    another {} than the one of this check$"

    def test_only_the_name_and_comments_may_differ(self):
        right = MODULE.replace("NAME", "another_home_2")
        self.write("MODULE.bazel", "# one\n\n" + right.replace("# Rattle lies", "# It lies"))
        self.prove()
        name, _, rest = right.partition("\n")
        last = right.splitlines(True)[-1]
        for text in (MODULE, right.replace("another_home_2", "a-home"), right.replace("another_home_2", "2_homes"), right + last,
                     right.replace("../rattle/rattle", "../rattle"), right.removesuffix(last), rest, name, "", right + right):
            with self.subTest(text=text):
                self.write("MODULE.bazel", text)
                self.assert_red(self.RED.format("MODULE.bazel"))

    def test_the_lock_file(self):
        self.write(LOCK, rattle.read(LOCK) + "\n")
        self.assert_red(self.RED.format(LOCK))
        for file in ("MODULE.bazel", LOCK):
            (self.repo / file).unlink()
        self.assert_red(r"nothing starts\n    another MODULE.bazel than .*\n    another MODULE.bazel.lock than the one of this check$")


if __name__ == "__main__":
    unittest.main()
