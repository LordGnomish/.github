"""Tests for code_scan.py: which languages, the words of its commands, when nothing may start, and what Rust brings along."""
import os
import re
import select
import subprocess

from played import CHECK
from played import ENVIRONMENT
from played import HERE
from played import LIST
from played import Played
from played import days
from played import entry

PYTHON, RUST = "python: 1 files, 0 findings, 0 seconds", "rust: 1 files, 0 findings, 0 seconds"
NEW = ". The entry for it is new here. It counts as soon as the base has it"
PULL = "refs/pull/7/merge"


def used(what):
    return f"{LIST}: the entry for {what} is used: It has to be."


class TheRun(Played):
    def test_each_language(self):
        names = "a.py", "src/lib.rs", "web/x.tsx", ".github/workflows/x.yml", "act/action.yml", "notes.txt", "Makefile"
        self.commit(dict.fromkeys(names, ""))
        heads = "actions: 2", "javascript: 1", "python: 1", "rust: 1"
        self.assertEqual(self.start(), [f"{head} files, 0 findings, 0 seconds" for head in heads])

    def test_every_ending_counts(self):
        for ending in "js", "mjs", "cjs", "jsx", "ts", "mts", "cts", "tsx":
            with self.subTest(ending=ending):
                self.commit({f"web/x.{ending}": ""})
                self.assertEqual(self.start(), ["javascript: 1 files, 0 findings, 0 seconds"])
                self.assertEqual([one["files"] for one in self.asked()], [[f"web/x.{ending}"]] * 2)
                self.commit({f"web/x.{ending}": None})

    def test_a_language_that_is_not_scanned(self):
        languages = dict.fromkeys(("c", "cc", "cpp", "cxx", "h", "hh", "hpp", "hxx"), "c-cpp")
        languages |= {"cs": "csharp", "go": "go", "java": "java-kotlin", "kt": "java-kotlin", "rb": "ruby", "swift": "swift"}
        for ending, language in languages.items():
            with self.subTest(ending=ending):
                self.commit({"a.py": "", f"x.{ending}": "", f"y.{ending}": ""})
                self.assertEqual(self.start(), [f"RED: {language}: this check does not scan it, for example x.{ending}", PYTHON])
                self.commit({f"x.{ending}": None, f"y.{ending}": None})

    def test_names_that_are_almost_code(self):
        names = ".github/workflows/deep/x.yml", ".github/workflows/x.yml.txt", ".github/x.yml", "workflows/x.yml", "my-action.yml"
        self.commit(dict.fromkeys([*names, "x.pyc", "py", "x.py/README.md"], ""))
        self.assertEqual((self.start(), self.asked()), (["RED: there is nothing to scan"], []))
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
        self.commit({"a.py": "one"})
        (self.repo / "a.py").write_text("changed")
        (self.repo / "b.py").write_text("")
        self.start()
        self.assertEqual(self.asked()[0]["texts"], {"a.py": "one"})
        self.commit({"a.py": "one", "b.py": "two"})
        (self.repo / "b.py").unlink()
        self.start()
        self.assertEqual(self.asked()[0]["texts"], {"a.py": "one", "b.py": "two"})

    def test_a_link_is_no_code_and_nobody_follows_it(self):
        for name, goal in {"in.rs": "a.py", "out.rs": "/etc/hostname", "up.rs": "../../../plan.json"}.items():
            os.symlink(goal, self.repo / name)
        self.commit({"a.py": ""})
        (self.repo / "a.py").chmod(0o755)
        self.commit({})
        self.assertEqual((self.start(), self.asked()[0]["files"]), ([PYTHON], ["a.py"]))

    def test_attributes_in_the_repository_change_nothing(self):
        texts = {"gone.py": "gone\n", "subst.py": "# $Format:%n$\n", "id.py": "# $Id$\n"}
        texts |= {".gitattributes": "gone.py export-ignore\nsubst.py export-subst\nid.py ident\n"}
        self.commit(texts)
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

    def test_a_private_repository(self):
        self.archive.unlink()
        private = {"event": '{"repository": {"private": true}}', "sha256": "0" * 64}
        why = "CodeQL did not look, because this repository is private, and it may only look at public code"
        files = {"actions": ".github/workflows/x.yml", "c-cpp": "x.c", "python": "a.py", "rust": "build.rs"}
        red = [f"RED: {language}: this check does not scan it, for example {path}" for language, path in files.items()]
        old = "".join(entry(kind, "x", *more, wait=-1) for kind, more in (("finding", "yz"), ("unread", ""), ("runs", "")))
        self.commit(dict.fromkeys([*files.values(), "Cargo.toml"], "") | {LIST: entry("elsewhere", "python") + old})
        self.assertEqual(self.start(**private), [*red[:2], red[3], used("python"), why])
        self.commit({LIST: "".join(entry("elsewhere", language) for language in files)})
        self.assertEqual(self.start(**private), [*map(used, files), why])
        self.assertEqual(self.start(**private, ref=PULL), [one + NEW for one in (*red[:2], red[3])] + [used("python"), why])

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
        self.commit({"a.py": "", "src/lib.rs": ""})
        for way in "create", "analyze":
            with self.subTest(way=way):
                failed = f"RED: python: codeql database {way} ended with 2"
                self.assertEqual(self.start({"ends": {f"{way} python": 2}}), [failed, f"{way} python is done", RUST])

    def test_a_command_that_takes_too_long(self):
        text, hasty = CHECK.read_text(), self.outside / "code_scan.py"
        self.assertEqual(text.count("30 * 60"), 1)
        hasty.write_text(text.replace("30 * 60", "4"))
        os.mkfifo(self.outside / "alive")
        alive = os.open(self.outside / "alive", os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, alive)
        self.commit({"a.py": "", "b.rs": ""})
        late = "RED: python: codeql database create took longer than 30 minutes"
        self.assertEqual(self.start({"hangs": ["create python"]}, check=hasty), [late, RUST])
        self.assertTrue(select.select([alive], [], [], 20)[0], "what this command has started is still there")

    def test_the_last_20_lines_and_no_sign_that_hides_one(self):
        self.commit({"a.py": ""})
        said = "".join(f"line {number}\n" for number in range(30)) + "\x1b[2K\r::error::\udcff\n"
        lines = self.start({"says": {"analyze python": said}, "ends": {"analyze python": 2}})
        last = [*(f"line {number}" for number in range(13, 30)), "\\x1b[2K", "::error::\ufffd", "analyze python is done"]
        self.assertEqual(lines, ["RED: python: codeql database analyze ended with 2", *last])

    def test_the_action_in_github(self):
        words = r"(?m)^ +(run|path|working-directory|fetch-depth|persist-credentials): (.*?)(?: #.*)?$"
        words = dict(re.findall(words, (HERE / "action.yml").read_text()))
        self.assertEqual((words["run"], words["persist-credentials"]), ('python3 -I "$GITHUB_ACTION_PATH/code_scan.py"', "false"))
        self.commit({"a.py": "", "main.c": "", LIST: entry("elsewhere", "c-cpp")})
        self.commit({"a.py": "more"})
        clone = ["git", "clone", "-q", f"--depth={words['fetch-depth']}", self.repo.as_uri(), self.outside / words["path"]]
        subprocess.run(clone, env=ENVIRONMENT, check=True)
        self.assertEqual(self.start(ref=PULL, repo=words["working-directory"]), [used("c-cpp"), PYTHON])


class TheRust(Played):
    def test_code_that_hides(self):
        files = {"a.rs": "#[cfg(not(rust_analyzer))]", "in/Cargo.toml": "# rust_analyzer", "b.rs": "my_rust_analyzer"}
        self.commit(files | {"x.md": "rust_analyzer", LIST: entry("unread", "a.rs") + entry("runs", "a.rs")})
        hidden = [f"RED: {path} hides code from CodeQL (rust_analyzer)" for path in ("a.rs", "in/Cargo.toml")]
        waits = f"{LIST}: the entry for a.rs waits until {days(10)}"
        self.assertEqual(self.start(), [*hidden, waits, waits, "rust: 2 files, 0 findings, 0 seconds"])

    def test_code_that_runs_while_codeql_looks(self):
        manifests = "[lib]\nproc-macro = true", "[lib]\nproc_macro = true", '[lib]\ncrate-type = ["proc-macro"]'
        manifests += '[package]\nbuild = "x.rs"', '[project]\nbuild = "x.rs"', "no toml", "lib = 1\npackage = 1", "[lib]\nx = 2027-01-20"
        names = "build.rs", "in/.cargo/config.toml", ".cargo/config", "rust-project.json"
        for path, text in [*(("Cargo.toml", text) for text in manifests), *((name, "") for name in names)]:
            with self.subTest(path=path, text=text):
                self.commit({"Cargo.toml": "", "a.py": "", "src/build.rs": "", LIST: None} | {path: text})
                red = f"RED: {path} runs while CodeQL looks, so its answer proves nothing"
                self.assertEqual((self.start(), {one["language"] for one in self.asked()}), ([red, PYTHON], {"python"}))
                self.commit({LIST: entry("runs", path)})
                self.assertEqual(self.start(ref=PULL), [red + NEW, PYTHON])
                self.assertEqual(self.start()[:2], [used(path), PYTHON])
                self.commit({path: None})

    def test_code_that_does_not_run(self):
        macros = '[lib]\nproc-macro = false\n[dependencies]\nproc-macro2 = "1"'
        for text in "[package]\nbuild = false", '[package]\nbuild = "build.rs"', macros, "[workspace]":
            with self.subTest(text=text):
                self.commit({"Cargo.toml": text, "src/build.rs": ""})
                self.assertEqual(self.start(), [RUST])
        self.commit({"src/build.rs": None, "build.rs/README.md": "", ".cargo/config.toml": "", "a.py": ""})
        self.assertEqual(self.start(), [PYTHON])  # without Rust nobody starts cargo

    def test_a_file_that_was_read_only_by_half_or_not_at_all(self):
        self.commit({"a.rs": ""})
        half, unread = ["rust/diagnostics/extraction-warnings", "a.rs"], "RED: CodeQL has not read a.rs"
        plans = {"notes": [half]}, {"unread": ["a.rs"]}
        self.assertEqual([self.start(plan) for plan in plans], [[unread, RUST]] * 2)
        self.commit({LIST: entry("unread", "a.rs")})
        self.assertEqual([self.start(plan) for plan in plans], [[used("a.rs"), RUST]] * 2)
        self.assertEqual(self.start(plans[0], ref=PULL), [unread + NEW, RUST])
        worse = {"notes": [half, ["rust/diagnostics/extraction-errors", "a.rs"]]}
        self.assertEqual(self.start(worse), [unread, f"{LIST}: the entry for a.rs waits until {days(10)}", RUST])
