"""Tests for code_scan.py: which languages, the words of its commands, when nothing may start, and what counts as a whole answer."""
import os
import select
import shutil

from played import CHECK
from played import HERE
from played import Played
from played import finding

PYTHON, WEB = (f"{language}: 1 files, 0 findings, 0 seconds" for language in ("python", "javascript"))
FINDING, FOUND = "RED: a.py:3 py/bad-thing: This is bad. Its place is 0123456789abcdef:1", PYTHON.replace("0 findings", "1 findings")
NOT_WHOLE = "RED: python: the answer of CodeQL is not whole: "
CALL = {"executionSuccessful": True, "toolExecutionNotifications": []}
RUN = {"tool": {"driver": {"name": "CodeQL"}}, "invocations": [CALL], "results": []}


class TheRun(Played):
    def test_each_language(self):
        names = "a.py", "src/lib.rs", "web/x.tsx", ".github/workflows/x.yml", "act/action.yml", "notes.txt", "Makefile"
        self.commit(dict.fromkeys(names, ""))
        heads = "actions: 2", "javascript: 1", "python: 1", "rust: 1"
        self.assertEqual(self.start(), [f"{head} files, 0 findings, 0 seconds" for head in heads])

    def test_every_ending_counts(self):
        languages = dict.fromkeys("js mjs cjs jsx ts mts cts tsx".split(), "javascript")
        languages |= dict.fromkeys("c cc cpp cxx c++ h hh hpp hxx h++".split(), "cpp")
        for ending, language in languages.items():
            with self.subTest(ending=ending):
                self.commit({f"web/x.{ending}": ""})
                self.assertEqual(self.start(), [f"{language}: 1 files, 0 findings, 0 seconds"])
                self.assertEqual([one["files"] for one in self.asked()], [[f"web/x.{ending}"]] * 2)
                self.commit({f"web/x.{ending}": None})

    def test_a_language_that_is_not_scanned(self):
        languages = {"cs": "csharp", "go": "go", "java": "java-kotlin", "kt": "java-kotlin", "rb": "ruby", "swift": "swift"}
        for ending, language in languages.items():
            with self.subTest(ending=ending):
                self.commit({"a.py": "", f"x.{ending}": "", f"y.{ending}": ""})
                self.assertEqual(self.start(), [f"RED: {language}: this check does not scan it, for example x.{ending}", PYTHON])
                self.commit({f"x.{ending}": None, f"y.{ending}": None})

    def test_c_that_codeql_does_not_read(self):
        paths = sorted(f"x.{ending}" for ending in "C Cpp inl ipp tpp tcc ino ixx cppm".split())
        self.commit(dict.fromkeys(paths, ""))
        self.assertEqual(self.start(), [f"RED: CodeQL has not read {path}" for path in paths] + ["cpp: 9 files, 0 findings, 0 seconds"])

    def test_names_that_are_almost_code(self):
        names = ".github/workflows/deep/x.yml", ".github/workflows/x.yml.txt", ".github/x.yml", "workflows/x.yml", "my-action.yml"
        self.commit(dict.fromkeys([*names, "x.pyc", "py", "x.py/README.md"], ""))
        self.assertEqual(self.start(sha256="0" * 64), ["RED: there is nothing to scan"])  # if it was fetched, that would be red, too
        self.commit({"deep/.py": "", ".github/workflows/x.yaml": "", "act/action.yaml": ""})
        self.assertEqual(self.start(), ["actions: 2 files, 0 findings, 0 seconds", PYTHON])

    def test_the_words_of_both_commands(self):
        self.commit({"a.py": ""})
        self.start()
        create, analyze = (one["words"] for one in self.asked())
        base, suite = create[2], "codeql/python-queries:codeql-suites/python-security-extended.qls"
        self.assertEqual(create, ["database", "create", base, "--language=python", "--build-mode=none", create[5], "--threads=0"])
        self.assertEqual(analyze, ["database", "analyze", base, suite, "--format=sarif-latest", analyze[5], "--threads=0"])
        for word, before in (base, ""), (create[5], "--source-root="), (analyze[5], "--output="):
            self.assertTrue(word.startswith(f"{before}{self.outside}/tmp/"), word)
        wanted = {"LC_ALL": "C.UTF-8", "CODEQL_EXTRACTOR_JAVASCRIPT_ALLOW_MINIFIED_FILES": "true", "GITHUB_REF": "refs/heads/main"}
        for one in self.asked():
            self.assertEqual(one["environment"] | wanted, one["environment"])

    def test_only_what_is_committed(self):
        self.commit({"a.py": "one", "b.py": "two"})
        (self.repo / "a.py").write_text("changed")
        (self.repo / "b.py").unlink()
        (self.repo / "c.py").write_text("")
        self.start()
        self.assertEqual(self.asked()[0]["texts"], {"a.py": "one", "b.py": "two"})

    def test_a_link_is_no_code_and_nobody_follows_it(self):
        for name, goal in {"in.rs": "a.py", "out.rs": "/etc/hostname", "up.rs": "../../../plan.json"}.items():
            os.symlink(goal, self.repo / name)
        self.commit({"a.py": ""})
        (self.repo / "a.py").chmod(0o755)
        self.commit({})
        self.assertEqual((self.start(), self.asked()[0]["files"]), ([PYTHON], ["a.py"]))

    def test_attributes_and_git_replace_change_nothing(self):
        texts = {"gone.py": "gone\n", "subst.py": "# $Format:%n$\n", "id.py": "# $Id$\n"}
        texts |= {".gitattributes": "gone.py export-ignore\nsubst.py export-subst\nid.py ident\n"}
        self.commit(texts)
        self.git("replace", "HEAD:gone.py", "HEAD:id.py")
        self.start()
        self.assertEqual(self.asked()[0]["texts"], texts)

    def test_a_file_with_the_name_of_a_module_of_python_does_not_run(self):
        self.commit({"gzip.py": f"open({str(self.outside / 'ran')!r}, 'w')"})
        self.assertEqual((self.start(), (self.outside / "ran").exists()), ([PYTHON], False))
        self.assertTrue(self.asked()[0]["environment"]["PYTHONPATH"].endswith("/codeql/python/tools"))

    def test_nobody_knows_whether_it_is_public(self):
        self.archive.unlink()  # if it was fetched, one more line would say that it is gone
        self.commit({"a.py": ""})
        for event in "{}", "not json", '{"repository": {"private": 0}}', None:
            with self.subTest(event=event):
                self.assertEqual(self.start(event=event, sha256="0" * 64), ["RED: CodeQL may only look at public code"])

    def test_a_codeql_that_does_not_start(self):
        self.commit({"a.py": ""})
        gone, other = f"RED: {self.archive.as_uri()} could not be fetched: ", "0" * 64
        [line] = self.start(sha256=other)
        self.assertRegex(line, rf"^RED: CodeQL does not start, because its checksum is [0-9a-f]{{64}} and not {other}$")
        empty = "RED: python: the answer of CodeQL is not whole: FileNotFoundError"
        for names, begin in (["codeql/codeql", "../escaped"], gone), (["codeql/another"], empty):
            self.pack(*names)  # start looks whether anything has come into the folder above
            [line] = self.start()
            self.assertEqual((line[:len(begin)], self.asked()), (begin, []))
        self.archive.unlink()
        [line] = self.start(sha256=other)
        self.assertEqual(line[:len(gone)], gone)

    def test_a_command_that_fails(self):
        self.commit({"a.py": "", "b.js": ""})
        for way in "create", "analyze":
            with self.subTest(way=way):
                failed = f"RED: javascript: codeql database {way} ended with 2"
                self.assertEqual(self.start({"ends": {f"{way} javascript": 2}}), [failed, f"{way} javascript is done", PYTHON])

    def test_a_command_that_takes_too_long(self):
        text, hasty = CHECK.read_text(), self.outside / "hasty" / "code_scan.py"
        self.assertEqual(text.count("30 * 60"), 1)
        shutil.copytree(HERE, hasty.parent)
        hasty.write_text(text.replace("30 * 60", "4"))
        os.mkfifo(self.outside / "alive")
        alive = os.open(self.outside / "alive", os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, alive)
        self.commit({"a.py": "", "b.ts": ""})
        late = "RED: javascript: codeql database create took longer than 30 minutes"
        self.assertEqual(self.start({"hangs": ["create javascript"]}, check=hasty), [late, PYTHON])
        self.assertTrue(select.select([alive], [], [], 20)[0], "what this command has started is still there")

    def test_the_last_20_lines_and_no_sign_that_hides_one(self):
        self.commit({"a.py": ""})
        said = "".join(f"line {number}\n" for number in range(30)) + "\x1b[2K\r::error::\udcff\n"
        lines = self.start({"says": {"analyze python": said}, "ends": {"analyze python": 2}})
        last = [*(f"line {number}" for number in range(13, 30)), "\\x1b[2K", "::error::\ufffd", "analyze python is done"]
        self.assertEqual(lines, ["RED: python: codeql database analyze ended with 2", *last])


class TheAnswer(Played):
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
        red, said = "RED: CodeQL has not read a.py", "Extraction warning in /tmp/x/a.py with message no such word"
        for name in "py/diagnostics/syntax-error", "js/parse-error", "js/diagnostics/extraction-errors", "x/extraction-warnings":
            with self.subTest(name=name):
                self.assertEqual(self.start({"notes": [[name, "a.py"]]}), [red, PYTHON])
                self.assertEqual(self.start({"notes": [[name, "a.py", said]]}), [f"{red}: no such word", PYTHON])
                harmless = [[name, None], ["rust/diagnostics/unresolved-macro-calls", "a.py"]]
                self.assertEqual(self.start({"notes": harmless}), [PYTHON])
        both = [["x/syntax-error", "a.py", "a mistake"], ["x/extraction-warnings", "a.py", "a half"]]
        self.assertEqual(self.start({"notes": both}), [f"{red}: a mistake", PYTHON])
        silent = ["runs", 0, "invocations", 0, "toolExecutionNotifications", 0, "message"], {}
        self.assertEqual(self.start({"set": [silent]}), [PYTHON])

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
