"""The first half of the tests for code-scan: the languages it scans, the words of its two commands, and when nothing may start."""
import os
import re
import select
import subprocess

from played import CHECK
from played import ENVIRONMENT
from played import HERE
from played import Played

ELSEWHERE = '[[elsewhere]]\nlanguage = "c-cpp"\nreason = "The board has its own scan."\nwaits_until = 2001-01-01\n'


class TheRun(Played):
    def test_each_language(self):
        names = ("a.py", "src/lib.rs", "web/x.tsx", ".github/workflows/x.yml", "act/action.yml", "notes.txt", "Makefile")
        self.commit({name: "x\n" for name in names})
        code, lines = self.start()
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 4)
        for line, head in zip(lines, ("actions: 2", "javascript: 1", "python: 1", "rust: 1")):
            self.assertRegex(line, rf"^{head} files, 0 findings, \d+ seconds$")

    def test_every_ending_counts(self):
        last = {}
        for ending in ("js", "mjs", "cjs", "jsx", "ts", "mts", "cts", "tsx"):
            with self.subTest(ending=ending):
                path = "web/x." + ending
                self.commit(last | {path: "let x = 1;\n"})
                last = {path: None}
                code, lines = self.start()
                self.assertEqual(code, 0, lines)
                self.assertEqual({(one["language"], *one["files"]) for one in self.asked()}, {("javascript", path)})

    def test_the_words_of_both_commands(self):
        self.commit({"a.py": "x\n"})
        code, _lines = self.start()
        self.assertEqual(code, 0)
        asked = self.asked()
        self.assertEqual(len(asked), 2)
        create, analyze = asked[0]["words"], asked[1]["words"]
        suite = "codeql/python-queries:codeql-suites/python-security-extended.qls"
        self.assertEqual(create, ["database", "create", create[2], "--language=python", "--build-mode=none", create[5], "--threads=0"])
        self.assertEqual(analyze, ["database", "analyze", create[2], suite, "--format=sarif-latest", analyze[5], "--threads=0"])
        self.assertTrue(create[5].startswith(f"--source-root={self.outside}/tmp/"))
        self.assertTrue(analyze[5].startswith(f"--output={self.outside}/tmp/"))
        for one in asked:
            self.assertEqual(one["LC_ALL"], "C.UTF-8")
            self.assertEqual(one["environment"]["CODEQL_EXTRACTOR_JAVASCRIPT_ALLOW_MINIFIED_FILES"], "true")
            self.assertEqual(one["environment"]["GITHUB_REF"], "refs/heads/main")
            self.assertEqual(one["files"], ["a.py"])

    def test_only_what_is_committed(self):
        self.commit({"a.py": "one\n"})
        for name in ("a.py", "b.py"):
            with open(os.path.join(self.repo, name), "w") as handle:
                handle.write("changed\n")
        code, _lines = self.start()
        self.assertEqual(code, 0)
        self.assertEqual(self.asked()[0]["files"], ["a.py"])
        self.commit({"b.py": "committed\n"})
        os.remove(os.path.join(self.repo, "b.py"))
        code, _lines = self.start()
        self.assertEqual(code, 0)
        self.assertEqual(self.asked()[0]["files"], ["a.py", "b.py"])

    def test_a_language_that_is_not_scanned(self):
        self.commit({"a.py": "x\n"})
        not_scanned = {"c-cpp": "a.c", "csharp": "a.cs", "go": "a.go", "java-kotlin": "a.java", "ruby": "a.rb", "swift": "a.swift"}
        last = None
        for language, path in not_scanned.items():
            with self.subTest(language=language):
                now = {path: "x\n"}
                if last is not None:
                    now[last] = None
                self.commit(now)
                code, lines = self.start()
                self.assertEqual(code, 1)
                self.assertEqual(lines[0], f"RED: {language}: this check does not scan it, for example {path}")
                self.assertEqual({a["language"] for a in self.asked()}, {"python"})
                last = path
        with self.subTest(language="go", two_files=True):
            self.commit({last: None, "x.go": "x\n", "y.go": "y\n"})
            code, lines = self.start()
            self.assertEqual(code, 1)
            said = [line for line in lines if "does not scan it" in line]
            self.assertEqual(len(said), 1)
            self.assertEqual(said[0], "RED: go: this check does not scan it, for example x.go")

    def test_nothing_to_scan(self):
        self.commit({"README.md": "hello\n"})
        code, lines = self.start()
        self.assertEqual(code, 1)
        self.assertEqual(lines, ["RED: there is nothing to scan"])
        self.assertEqual(self.asked(), [])

    def test_not_public(self):
        self.commit({"a.py": "x\n"})
        events = ('{"repository": {"private": true}}', "{}", "not json", None)
        for event in events:
            with self.subTest(event=event):
                code, lines = self.start(event=event)
                self.assertEqual(code, 1)
                self.assertEqual(lines, ["RED: CodeQL may only look at public code"])
                self.assertEqual(self.asked(), [])

    def test_another_checksum(self):
        self.commit({"a.py": "x\n"})
        code, lines = self.start(sha256="0" * 64)
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("RED: CodeQL does not start, because its checksum is "))
        self.assertEqual(self.asked(), [])

    def test_a_command_that_fails(self):
        self.commit({"a.py": "x\n", "src/lib.rs": "fn f() {}\n"})
        for way in ("create", "analyze"):
            with self.subTest(way=way):
                code, lines = self.start({"ends": {way + " python": 2}})
                self.assertEqual(code, 1)
                self.assertEqual(lines[0], f"RED: python: codeql database {way} ended with 2")
                self.assertEqual(lines[1], f"{way} python is done")
                self.assertRegex(lines[-1], r"^rust: 1 files, 0 findings, \d+ seconds$")
                self.assertFalse(any(line.startswith("python:") for line in lines))
                self.assertIn("rust", {a["language"] for a in self.asked()})

    def test_every_ending_that_is_not_scanned(self):
        languages = dict.fromkeys(("c", "cc", "cpp", "cxx", "h", "hh", "hpp", "hxx"), "c-cpp")
        languages |= {"cs": "csharp", "go": "go", "java": "java-kotlin", "kt": "java-kotlin", "rb": "ruby", "swift": "swift"}
        last = {}
        for ending, language in languages.items():
            with self.subTest(ending=ending):
                self.commit(last | {f"x.{ending}": ""})
                last = {f"x.{ending}": None}
                self.assertEqual(self.start(), (1, [f"RED: {language}: this check does not scan it, for example x.{ending}"]))

    def test_names_that_are_almost_code(self):
        names = [".github/workflows/deep/x.yml", ".github/workflows/x.yml.txt", ".github/x.yml", "workflows/x.yml", "my-action.yml"]
        self.commit(dict.fromkeys([*names, "x.pyc", "py", "x.py/README"], ""))
        self.assertEqual(self.start(), (1, ["RED: there is nothing to scan"]))
        self.commit({"deep/.py": "", ".github/workflows/x.yaml": "", "act/action.yaml": ""})
        code, lines = self.start()
        self.assertEqual((code, [line.split(",")[0] for line in lines]), (0, ["actions: 2 files", "python: 1 files"]))

    def test_a_link_is_no_code_and_leads_nowhere(self):
        for name, goal in {"in.rs": "a.py", "out.rs": "/etc/hostname", "up.rs": "../../../plan.json"}.items():
            os.symlink(goal, self.repo / name)
        (self.repo / "a.py").write_text("")
        (self.repo / "a.py").chmod(0o755)
        self.commit({})
        code, lines = self.start()
        self.assertEqual((code, len(lines), lines[0].split(",")[0]), (0, 1, "python: 1 files"))
        self.assertEqual(self.asked()[0]["files"], ["a.py", "in.rs"])

    def test_attributes_in_the_repository_change_nothing(self):
        texts = {"gone.py": "gone\n", "subst.py": "# $Format:%n$\n", "id.py": "# $Id$\n"}
        texts |= {".gitattributes": "gone.py export-ignore\nsubst.py export-subst\nid.py ident\n"}
        self.commit(texts)
        self.assertEqual(self.start()[0], 0)
        self.assertEqual(self.asked()[0]["texts"], texts)

    def test_nothing_is_fetched_without_need(self):
        self.archive.unlink()
        self.commit({"a.py": ""})
        self.assertEqual(self.start(event="{}", sha256="0" * 64), (1, ["RED: CodeQL may only look at public code"]))
        self.commit({"a.py": None, "main/boot.c": "", "README.md": "", ".github/code-scan.toml": ELSEWHERE})
        self.assertEqual(self.start(sha256="0" * 64), (0, []))

    def test_an_address_with_nothing_there(self):
        self.archive.unlink()
        self.commit({"a.py": ""})
        code, lines = self.start(sha256="0" * 64)
        self.assertEqual((code, len(lines)), (1, 1))
        self.assertTrue(lines[0].startswith(f"RED: {self.archive.as_uri()} could not be fetched: "), lines)

    def test_an_archive_that_leads_out_of_its_folder(self):
        self.pack("codeql/codeql", "../escaped")  # start looks whether anything stays in the folder above
        self.commit({"a.py": ""})
        code, lines = self.start()
        self.assertEqual((code, len(lines), self.asked()), (1, 1, []))
        self.assertTrue(lines[0].startswith(f"RED: {self.archive.as_uri()} could not be fetched: "), lines)

    def test_an_archive_without_the_program(self):
        self.pack("codeql/another")
        self.commit({"a.py": ""})
        code, lines = self.start()
        self.assertEqual((code, len(lines)), (1, 1))
        self.assertTrue(lines[0].startswith("RED: python: the answer of CodeQL is not whole: FileNotFoundError"), lines)

    def test_a_command_that_takes_too_long(self):
        text = CHECK.read_text()
        self.assertEqual(text.count("30 * 60"), 1)
        hasty = self.outside / "code_scan.py"
        hasty.write_text(text.replace("30 * 60", "4"))
        os.mkfifo(self.outside / "alive")
        alive = os.open(self.outside / "alive", os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, alive)
        self.commit({"a.py": "", "b.rs": ""})
        code, lines = self.start({"hangs": ["create python"]}, check=hasty)
        self.assertEqual((code, len(lines), lines[0]), (1, 2, "RED: python: codeql database create took longer than 30 minutes"))
        self.assertTrue(lines[1].startswith("rust: 1 files, "))
        self.assertTrue(select.select([alive], [], [], 20)[0], "what this command has started is still there")

    def test_the_last_20_lines_and_no_sign_that_hides_one(self):
        self.commit({"a.py": ""})
        said = "".join(f"line {number}\n" for number in range(30)) + "\x1b[2K\r::error::\udcff\n"
        code, lines = self.start({"says": {"analyze python": said}, "ends": {"analyze python": 2}})
        self.assertEqual(code, 1)
        self.assertEqual(lines[:2], ["RED: python: codeql database analyze ended with 2", "line 13"])
        self.assertEqual(lines[17:], ["line 29", "\\x1b[2K", "::error::\ufffd", "analyze python is done"])

    def test_the_action_in_github(self):
        action = (HERE / "action.yml").read_text()
        words = dict(re.findall(r"(?m)^ +(run|path|working-directory|fetch-depth|persist-credentials): (.*?)(?: #.*)?$", action))
        self.commit({"a.py": "", "main.c": "", ".github/code-scan.toml": ELSEWHERE})
        self.commit({"a.py": "more"})
        clone = ["git", "clone", "-q", f"--depth={words['fetch-depth']}", self.repo.as_uri(), self.outside / words["path"]]
        subprocess.run(clone, env=ENVIRONMENT, check=True)
        self.assertEqual((words["run"], words["persist-credentials"]), ('python3 -I "$GITHUB_ACTION_PATH/code_scan.py"', "false"))
        code, lines = self.start(ref="refs/pull/1/merge", repo=words["working-directory"])
        self.assertEqual((code, len(lines), lines[0].split(",")[0]), (0, 1, "python: 1 files"))
