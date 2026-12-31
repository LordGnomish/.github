"""Is the check red when it has to be? Each test makes a real repository and starts the script like a person does."""

import base64
import functools
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import urllib.request
from pathlib import Path

import check

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "check.py"
LIST = ".github/known-examples.toml"
TOOLS = Path(tempfile.mkdtemp())
ARCHIVE, GITLEAKS = TOOLS / "gitleaks.tar.gz", TOOLS / "gitleaks"
VALUES = set()


def setUpModule():
    unittest.addModuleCleanup(shutil.rmtree, TOOLS)
    urllib.request.urlretrieve(check.URL, ARCHIVE)
    check.unpack(ARCHIVE, TOOLS)


def checksum(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def secret(before, word, after=""):
    """An invented value. It is put together while the test runs, so that no scanner finds one in this file."""
    value = before + base64.b32encode(hashlib.sha256(word.encode()).digest()).decode()[:36] + after
    VALUES.add(value)
    return value


def token(word):
    return secret("ghp" + "_", word)


def private_key(word):
    line = "-" * 5
    return secret(f"{line}BEGIN PRIVATE KEY{line}\n", word, f"\n{'A' * 40}\n{line}END PRIVATE KEY{line}")


def entry(path, value, rule="github-pat"):
    return f'[[example]]\nrule = "{rule}"\npath = "{path}"\nsha256 = "{checksum(value)}"\norigin = "Invented for this test."\n'


KNOWN = entry("example.txt", token("known"))


class Case(unittest.TestCase):
    """A repository with the branch main. A pull request is the branch that git is on."""

    def setUp(self):
        self.place = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo, self.empty = self.place / "repo", self.place / "empty"
        self.repo.mkdir()
        self.empty.mkdir()
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("config", "maintenance.auto", "false")
        self.commit({"README.md": "Hello\n"})

    def git(self, *words):
        who = {f"GIT_{role}_{what}": "a@example.com" for role in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        return subprocess.run(["git", *words], cwd=self.repo, env={"PATH": os.environ["PATH"], **who}, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, files):
        for name, content in files.items():
            file = self.repo / name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(content if isinstance(content, bytes) else content.encode())
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message=x")
        return self.git("rev-parse", "HEAD")

    def pull_request(self, *commits, name="change"):
        self.git("switch", "--quiet", "--create", name, "main")
        return [self.commit(files) for files in commits]

    def known_example(self):
        self.commit({"example.txt": token("known")})
        self.commit({LIST: KNOWN})

    def merge(self, name="change"):
        self.git("switch", "--quiet", "main")
        self.git("merge", "--quiet", "--no-ff", "--message=x", name)

    def merge_that_brings(self, files, meanwhile=None, name="change"):
        self.pull_request({"a.txt": "a\n"}, name=name)
        self.git("switch", "--quiet", "main")
        self.commit(meanwhile or {"b.txt": "b\n"})
        self.git("switch", "--quiet", name)
        self.git("merge", "--quiet", "--no-ff", "--no-commit", "main")
        return self.commit(files)

    def files(self):
        return {file: file.lstat().st_mtime_ns for file in self.repo.rglob("*")}

    def judge(self, is_red, *expected, words=("--commits", "main", "HEAD"), script=SCRIPT, archive=ARCHIVE, folder=None, **variables):
        """Whatever the result is, the script prints no value, changes nothing in the repository and leaves no file."""
        before, words = self.files(), [*words, "--archive", archive] if archive else words
        done = subprocess.run([sys.executable, "-I", script, *words], cwd=folder or self.repo, env={"PATH": os.environ["PATH"], "TMPDIR": str(self.empty), **variables}, capture_output=True, text=True, check=False)
        said = done.stdout + done.stderr
        parts = [value[n:n + 6] for value in VALUES for n in range(len(value) - 5)] + [checksum(value)[:8] for value in VALUES]
        self.assertFalse(any(part in said for part in parts), "a value was printed, or a part of it")
        self.assertTrue(before == self.files(), "the repository was changed")
        self.assertEqual(list(self.empty.iterdir()), [])
        self.assertEqual((done.returncode, "RED: " in said), (int(is_red), is_red), said)
        for text in expected:
            self.assertIn(text, said)

    green = functools.partialmethod(judge, False)
    red = functools.partialmethod(judge, True)


class Found(Case):
    def test_nothing(self):
        self.pull_request({"a.txt": "a\n"}, {"b.txt": "b\n"})
        self.green("gitleaks 8.30.1 has looked at 3 commits, 2 of them new.\nThese entries were used:\nnone")

    def test_a_private_key_in_a_new_file(self):
        [commit] = self.pull_request({"deploy.pem": private_key("a")})
        self.red("RED: New", f"private-key in 'deploy.pem', line 1, commit {commit}")

    def test_a_token_that_the_next_commit_takes_away(self):
        added, _ = self.pull_request({"a.txt": f"one\ntwo\n{token('a')}\n", "b.txt": token("b")}, {"a.txt": "one\ntwo\n", "b.txt": "gone\n"})
        self.red("RED: New", f"github-pat in 'a.txt', line 3, commit {added}", f"github-pat in 'b.txt', line 1, commit {added}")

    def test_every_commit_has_a_token_and_every_one_is_found(self):
        self.red(*self.pull_request(*[{"a.txt": token(f"number {number}")} for number in range(40)]))

    def test_a_token_that_comes_in_with_a_merge_commit(self):
        commit = self.merge_that_brings({"tests/test_c.py": token("merge")})
        self.red("RED: New", f"github-pat in 'tests/test_c.py', line 1, commit {commit}")

    def test_a_token_in_the_history_of_the_base(self):
        self.git("branch", "older")
        added, _ = self.pull_request({"a.txt": token("a")}, {"a.txt": "gone\n"})
        self.merge()
        for branch in ("main", "older"):
            self.git("switch", "--quiet", branch)
            self.red("RED: In the history of the base", f"github-pat in 'a.txt', line 1, commit {added}")

    def test_a_file_name_with_a_space_and_an_umlaut(self):
        self.pull_request({"Größe der Tür.txt": token("a")})
        self.red("github-pat in 'Größe der Tür.txt', line 1, commit")
        self.merge()
        self.pull_request({LIST: entry("Größe der Tür.txt", token("a"))}, name="next")
        self.green("entry 1: 'github-pat' in 'Größe der Tür.txt'")

    def test_a_file_name_brings_no_value_and_no_line_of_its_own_into_the_log(self):
        self.pull_request({f"{token('a')}.txt": token("a"), "b\n::notice::c": token("b"), LIST: entry("d", "e", rule="\\n::notice::f")})
        self.red("github-pat in '***.txt', line 1", "github-pat in 'b\\n::notice::c', line 1", "entry 1: '\\n::notice::f' in 'd'")


class Excused(Case):
    def setUp(self):
        super().setUp()
        self.known_example()

    def test_a_known_value_in_a_file_that_was_moved_and_changed(self):
        (self.repo / "example.txt").rename(self.repo / "moved.txt")
        [moved] = self.pull_request({})
        (self.repo / "moved.txt").rename(self.repo / "again.txt")
        changed = self.commit({"again.txt": f"{token('known')}\n{token('real')}\n"})
        self.red("RED: New", f"github-pat in 'moved.txt', line 1, commit {moved}", f"github-pat in 'again.txt', line 2, commit {changed}")

    def test_a_known_value_that_comes_back(self):
        again, gone = {"example.txt": token("known")}, {"example.txt": "gone\n"}
        self.merge_that_brings(again, meanwhile=gone)  # main has taken it away, and an older branch brings it back
        self.red("RED: New", "github-pat in 'example.txt', line 1, in the whole change")
        for name in ("ordinary", "merge"):
            with self.subTest(name):
                commit = self.pull_request(again, name=name)[0] if name == "ordinary" else self.merge_that_brings(again, name=name)
                self.commit(gone)
                self.red("RED: New", f"github-pat in 'example.txt', line 1, commit {commit}")

    def test_an_entry_that_differs_in_one_thing(self):
        value = checksum(token("known"))
        for old, new in {"github-pat": "private-key", "example.txt": "x.txt", value: value[:-1] + "x"}.items():
            with self.subTest(new[-11:]):
                self.commit({LIST: KNOWN.replace(old, new)})
                self.red("RED: In the history of the base", "RED: Entries that fit no finding")

    def test_an_entry_that_fits_nothing_and_then_the_value_follows(self):
        self.pull_request({LIST: KNOWN + entry("later.txt", token("real"))})
        self.red("RED: Entries that fit no finding in the history of the base:\nentry 2: 'github-pat' in 'later.txt'")
        self.merge()
        self.pull_request({"later.txt": token("real")}, name="next")
        self.red("RED: New", "github-pat in 'later.txt', line 1", "RED: Entries that fit no finding")

    def test_a_file_that_is_known_only_by_its_name_has_its_content_as_the_value(self):
        self.commit({"end.p12": b"\0invented"})
        self.commit({LIST: KNOWN + entry("end.p12", b"\0invented", rule="pkcs12-file")})
        self.green("entry 2: 'pkcs12-file' in 'end.p12'")
        self.pull_request({"end.p12": b"\0another"})
        self.red("RED: New", "pkcs12-file in 'end.p12'")

    def test_a_value_behind_a_name_is_only_the_value(self):
        self.commit({"config.py": f"api_key = '{secret('', 'invented')}'\n"})
        self.red("RED: In the history of the base", "generic-api-key in 'config.py', line 1")
        self.commit({LIST: KNOWN + entry("config.py", secret("", "invented"), rule="generic-api-key")})
        self.green("entry 2: 'generic-api-key' in 'config.py'")

    def test_an_entry_that_is_not_complete_or_has_more(self):
        for name, text in {
            "no sentence": re.sub("origin.*\n", "", KNOWN),
            "an empty sentence": KNOWN.replace("Invented for this test.", "  "),
            "one word": KNOWN.replace("Invented for this test.", "Invented."),
            "a number": KNOWN.replace('"Invented for this test."', "5"),
            "a field more": KNOWN + "line = 1\n",
            "no path": re.sub("path.*\n", "", KNOWN),
            "not an entry": "example = ['a']",
        }.items():
            with self.subTest(name):
                self.commit({LIST: text})
                self.red(f"Entry 1 of {LIST} needs rule, path, sha256 and origin, and nothing else.")

    def test_a_list_that_is_not_clear(self):
        twice = f"[{secret('', 'a')}]\n" * 2  # the error of Python quotes this name
        for name, text in {"a name with a mistake": KNOWN + "[[exampel]]", "no list": KNOWN.replace("[[example]]", "[example]"), "twice": twice, "not utf-8": b"\xff"}.items():
            with self.subTest(name):
                self.commit({LIST: text})
                self.red(f"RED: {LIST} ")
        self.pull_request({LIST: KNOWN})
        self.green("entry 1: 'github-pat' in 'example.txt'")


class NoInfluence(Case):
    def test_files_and_comments_of_the_pull_request(self):
        everything = "[extend]\nuseDefault = true\n[allowlist]\npaths = ['''.*''']\n"
        for name, files in {
            "config": {"a.txt": token("a"), ".gitleaks.toml": everything},
            "ignore": {"a.txt": token("a"), ".gitleaksignore": "a.txt:github-pat:1\n"},
            "comment": {"a.txt": f"{token('a')} # gitleaks:allow\n"},
            "attributes": {"a.txt": token("a"), ".gitattributes": "* -diff\n"},
        }.items():
            with self.subTest(name):
                self.pull_request(files, name=name)
                self.red("RED: New", "github-pat in 'a.txt', line 1")

    def test_variables_and_settings_and_a_list_that_is_not_committed(self):
        everything = self.place / "config.toml"
        everything.write_text("[allowlist]\npaths = ['''.*''']\n")
        (self.place / ".gitconfig").write_text("[log]\nshowRoot = false\n")
        self.git("config", "log.showRoot", "false")
        self.git("switch", "--quiet", "--orphan", "other")
        self.commit({"a.txt": token("a")})
        (self.repo / ".github").mkdir()
        (self.repo / LIST).write_text(entry("a.txt", token("a")))
        for variables in ({}, {"GITLEAKS_CONFIG": str(everything)}, {"GITLEAKS_CONFIG_TOML": everything.read_text()}, {"HOME": str(self.place)}):
            with self.subTest(variables.keys()):
                self.red("RED: In the history of the base", "github-pat in 'a.txt', line 1", words=("--commits", "HEAD", "HEAD"), **variables)

    def test_no_scanner_finds_the_tokens_of_these_tests(self):
        self.pull_request({name: (HERE / name).read_text() for name in ("check.py", "test_check.py", "action.yml")})
        self.green()


class NoAnswer(Case):
    def archive_with(self, text):
        """An archive that has this script in place of gitleaks."""
        (self.place / "gitleaks").write_text(f"#!/bin/sh\n{text}\n")
        with tarfile.open(self.place / "other.tar.gz", "w:gz") as packed:
            packed.add(self.place / "gitleaks", "gitleaks")
        return self.place / "other.tar.gz"

    def check_that_fetches(self, archive, known=None):
        """A copy of the check that gets this archive from its address, and knows its checksum if we say so."""
        copy, text = self.place / "copy.py", re.sub("(?m)^URL = .*", f"URL = {archive.as_uri()!r}", SCRIPT.read_text())
        copy.write_text(text.replace(check.SHA256, known or check.SHA256))
        return {"script": copy, "archive": None}

    def other_gitleaks(self, text):
        archive = self.archive_with(text)
        return self.check_that_fetches(archive, known=checksum(archive.read_bytes()))

    def test_a_history_that_was_cut_off(self):
        self.commit({"a.txt": "a\n"})
        self.git("clone", "--quiet", "--depth=1", self.repo.as_uri(), self.place / "shallow")
        self.red("The history was cut off", "fetch-depth: 0", words=("--commits", "HEAD", "HEAD"), folder=self.place / "shallow")
        self.red("The history was cut off", "fetch-depth: 0", words=(), folder=self.place / "shallow", GITHUB_EVENT_NAME="pull_request", GITHUB_SHA=self.git("rev-parse", "HEAD"))

    def test_an_archive_with_another_checksum_does_not_start(self):
        archive = self.archive_with(f"touch {self.place}/started; exec {GITLEAKS} \"$@\"")
        self.red("another checksum", archive=archive)
        self.red("another checksum", **self.check_that_fetches(archive))
        self.red("another checksum", **self.check_that_fetches(ARCHIVE, known=check.SHA256[:-1] + "0"))
        self.assertFalse((self.place / "started").exists())

    def test_the_archive_is_fetched_if_nobody_names_a_file(self):
        self.assertIn(f"/v{check.VERSION}/gitleaks_{check.VERSION}_", check.URL)
        self.green("gitleaks 8.30.1 has looked at 1 commits", **self.check_that_fetches(ARCHIVE))
        self.red("No such file", **self.check_that_fetches(self.place / "nothing"))

    def test_a_program_that_fails_and_quotes_a_value_or_says_nothing(self):
        for text in (f"echo '[]'; echo {token('a')} >&2; exit 1", f"{GITLEAKS} \"$@\"; exit 1", f"{GITLEAKS} \"$@\"; echo {token('a')} >&2", "echo '[]'", "exit 0"):
            with self.subTest(text):
                self.red("RED: gitleaks ", **self.other_gitleaks(text))
        self.red("RED: git rev-parse ended with the error 7.", **self.other_git(f"echo {token('a')} >&2; exit 7"))

    def test_the_values_never_go_through_a_file(self):
        self.green(**self.other_gitleaks(f"case \"$*\" in *--report-path=-*) exec {GITLEAKS} \"$@\"; esac; exit 1"))

    def test_a_file_that_git_cannot_read(self):
        self.commit({"a.txt": "a\n"})
        name = self.git("rev-parse", "HEAD:a.txt")
        (self.repo / ".git/objects" / name[:2] / name[2:]).unlink()
        self.red("gitleaks has not read everything")

    def other_git(self, text):  # the real one is $GIT
        (self.place / "git").write_text(f"#!/bin/sh\nGIT={shutil.which('git')}\n{text}\n")
        (self.place / "git").chmod(0o700)
        return {"PATH": f"{self.place}:{os.environ['PATH']}"}

    def test_a_git_that_stops_without_a_word_before_the_last_commit(self):
        self.known_example()  # so that something is found, and only the end is missing
        self.red("gitleaks has not read everything", **self.other_git("case \"$*\" in *' log '*) $GIT \"$@\" | sed /end@example.com/Q;; *) $GIT \"$@\"; esac"))

    def test_what_git_3_does_if_nobody_says_otherwise(self):
        self.green(**self.other_git("GIT_DEFAULT_HASH=sha256 $GIT -c safe.bareRepository=explicit \"$@\""))


class AtGitHub(Case):
    def run_of(self, event, ref="refs/heads/main"):
        return {"GITHUB_EVENT_NAME": event, "GITHUB_REF": ref, "GITHUB_SHA": self.git("rev-parse", "HEAD")}

    def test_a_pull_request_that_is_older_than_the_newest_entry(self):
        self.pull_request({"a.txt": "a\n"})
        self.git("switch", "--quiet", "main")
        self.known_example()
        self.merge()
        said = "5 commits, 2 of them new.\nThese entries were used:\nentry 1: 'github-pat' in 'example.txt'\n"
        self.green(said, words=(), **self.run_of("pull_request", "refs/pull/1/merge"))

    def test_a_pull_request_with_a_token_and_its_entry(self):
        self.pull_request({"a.txt": token("a")}, {"a.txt": "gone\n", LIST: entry("a.txt", token("a"))})
        self.merge()
        self.red("RED: New", "RED: Entries that fit no finding", words=(), **self.run_of("pull_request", "refs/pull/1/merge"))

    def test_main(self):
        self.known_example()
        for event in ("push", "schedule", "workflow_dispatch"):
            self.green("3 commits, 0 of them new", "entry 1", words=(), **self.run_of(event))

    def test_anything_else_is_red_because_nobody_knows_the_base(self):
        for event, ref in (("push", "refs/heads/old/main"), ("push", "refs/tags/main"), ("pull_request_target", "refs/heads/main"), ("merge_group", "refs/heads/main"), ("", "")):
            with self.subTest(event=event, ref=ref):
                self.red("only knows a pull request and main", words=(), **self.run_of(event, ref))

    def test_the_action_starts_the_script_and_nothing_of_the_repository(self):
        action = (HERE / "action.yml").read_text()
        self.assertEqual(re.findall(r"(?m)^ +(?:- )?([\w-]+):", action), ["using", "steps", "name", "run", "shell"])
        [line] = re.findall("run: (.*)", action)
        self.commit({"a.txt": token("a"), "json.py": "raise SystemExit(0)\n"})
        variables = {"PATH": os.environ["PATH"], "GITHUB_ACTION_PATH": str(HERE), "PYTHONPATH": str(self.repo), **self.run_of("push")}
        done = subprocess.run(["bash", "-c", f"{line} --archive {ARCHIVE}"], cwd=self.repo, env=variables, capture_output=True, text=True, check=False)
        self.assertEqual((done.returncode, "github-pat in 'a.txt'" in done.stdout), (1, True))
