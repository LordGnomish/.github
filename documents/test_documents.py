"""Is documents.py red when it should be, and only then? Every test makes a real repository, and HEAD is its last commit."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import documents

HERE = Path(__file__).resolve().parent
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}

class Repository(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name, "repo")
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit({"base.txt": "nothing to read\n"})

    def git(self, *words):
        return subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        """Commits these files. None takes a file away. Nothing else on the disk is committed."""
        for name, content in files.items():
            file = self.repo / name
            file.parent.mkdir(parents=True, exist_ok=True)
            if content is None:
                file.unlink(missing_ok=True)
                self.git("rm", "-q", "--cached", "--ignore-unmatch", "--", name)
            else:
                file.write_bytes(content if isinstance(content, bytes) else content.encode())
                self.git("add", "--", name)
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def run_documents(self, *words, folder=".", **environment):
        """The exit code of documents.py and what it says. It only reads, so every file has to stay as it was."""
        before = {file: file.lstat().st_mtime_ns for file in self.repo.rglob("*")}
        done = subprocess.run([sys.executable, "-I", "-B", str(HERE / "documents.py"), *words], cwd=self.repo / folder, env=ENVIRONMENT | environment, capture_output=True, encoding="utf-8", check=False)
        self.assertEqual({file: file.lstat().st_mtime_ns for file in self.repo.rglob("*")}, before)
        self.assertNotIn("Traceback", done.stderr)
        return done.returncode, done.stdout + done.stderr

class TheLinks(Repository):
    def test_a_link_to_a_file_or_a_folder_that_is_not_there_is_red(self):
        self.commit({"README.md": "see [the guide](docs/guide.md) and [the docs](docs)\n", "docs/guide.md": "# Guide\n"})
        self.assertEqual(self.run_documents()[0], 0)
        self.commit({"README.md": "see [the guide](docs/nope.md), [x](docs/nope/) and [y](nope.md)\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        for target in ("docs/nope.md", "docs/nope", "nope.md"):
            with self.subTest(target=target):
                self.assertIn(f"README.md:1: no such file or folder: {target}", said)

    def test_a_link_with_a_title_a_link_in_angle_brackets_a_picture_and_an_address_further_down(self):
        self.commit({"README.md": 'a [link with a title](missing.md "the title")\na link in [angle brackets](<also missing.md>)\na picture ![alt](missing.png)\na link whose [address stands further down][later]\nand [Text][Guide]\n\n[later]: missing-too.md\n[guide]: missing-ref.md\n'})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        for number, target in enumerate(("missing.md", "also missing.md", "missing.png", "missing-too.md", "missing-ref.md"), 1):
            with self.subTest(target=target):
                self.assertIn(f"README.md:{number}: no such file or folder: {target}", said)
        self.commit({"missing.md": "", "also missing.md": "", "missing.png": b"\0", "missing-too.md": "", "missing-ref.md": ""})
        self.assertEqual(self.run_documents()[0], 0)

    def test_a_link_inside_a_block_of_code_is_no_link(self):
        self.commit({"docs/keep.md": "", "README.md": "```\n[x](missing.md)\n```\nand ` [y](missing2.md) ` here\n"})
        self.assertEqual(self.run_documents()[0], 0)
        self.commit({"README.md": "```\n[x](missing.md)\n```\n`docs/missing.md`\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertIn("README.md:4: no such file or folder: docs/missing.md", said)
        self.assertNotIn("README.md:2:", said)
        self.assertNotIn("README.md:3:", said)
        self.commit({"README.md": "~~~\n[x](m1.md)\n```\n[y](m2.md)\n~~~\n[z](m3.md)\n"})
        code, said = self.run_documents()
        self.assertEqual((code, "m1.md" in said, "m2.md" in said, "m3.md" in said), (1, False, False, True))

    def test_a_block_of_code_ends_only_with_a_line_of_at_least_as_many_of_the_same_sign(self):
        self.commit({"README.md": "````\n[x](m1.md)\n```\n[y](m2.md)\n````\n[z](m3.md)\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertNotIn("m1.md", said)
        self.assertNotIn("m2.md", said)
        self.assertIn("README.md:6: no such file or folder: m3.md", said)
        self.commit({"README.md": "~~~\n[a](m4.md)\n~~~~\n[b](m5.md)\n~~~ x\n[c](m6.md)\n~~~\n[d](m7.md)\n```\n[e](m8.md)\n~~~\n[f](m9.md)\n```\n[g](m10.md)\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        for number, target in ((4, "m5.md"), (8, "m7.md"), (14, "m10.md")):
            with self.subTest(target=target):
                self.assertIn(f"README.md:{number}: no such file or folder: {target}", said)
        for gone in ("m4.md", "m6.md", "m8.md", "m9.md"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, said)

    def test_a_link_to_a_file_with_another_case(self):
        self.commit({"README.md": "[readme](README.md) and [docs](docs) and [x](docs/a.md)\n", "docs/a.md": ""})
        self.assertEqual(self.run_documents()[0], 0)
        self.commit({"README.md": "[x](Readme.md) and [y](DOCS) and [z](Docs/a.md)\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        for target in ("Readme.md", "DOCS", "Docs/a.md"):
            with self.subTest(target=target):
                self.assertIn(f"README.md:1: no such file or folder: {target}", said)

    def test_a_link_with_percent_20_and_a_name_with_an_umlaut(self):
        self.commit({"my file.md": "", "größe.md": "", "schön.md": "", "README.md": "[a](my%20file.md) [b](gr%C3%B6%C3%9Fe.md) [c](größe.md) [d](<my file.md>) [e](sch%C3%B6n.md)\n"})
        self.assertEqual(self.run_documents()[0], 0)
        self.commit({"README.md": "[a](my%20missing.md) [b](sch%C3%B6n2.md)\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertIn("no such file or folder: my missing.md", said)
        self.assertIn("no such file or folder: schön2.md", said)

    def test_a_link_with_round_brackets_in_its_address_and_a_bracket_with_a_backslash_in_front(self):
        self.commit({"name_(1).md": "", "README.md": "[a](name_(1).md) and [b](name_(2).md)\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertIn("README.md:1: no such file or folder: name_(2).md", said)
        self.assertNotIn("name_(1).md:", said)
        self.commit({"README.md": r"\[x\](missing.md) and \\[y](missing2.md) and [z](name_(1).md)" + "\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertIn("README.md:1: no such file or folder: missing2.md", said)
        self.assertNotIn("missing.md", said)

    def test_a_link_that_leads_out_of_the_repository(self):
        self.commit({"README.md": "[out](../missing.md) and [far](../../missing.md)\n", "docs/a.md": "[out](../../missing.md)\n"})
        self.assertEqual(self.run_documents()[0], 0)
        self.commit({"docs/a.md": "[up](../missing.md)\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertIn("docs/a.md:1: no such file or folder: missing.md", said)

    def test_a_link_to_a_heading_that_is_not_there_is_red(self):
        self.commit({"docs/b.md": "", "docs/a.md": "# Summary\ntext\n# Summary\nmore\n# Using `cargo build` and [the guide](b.md)\n## What's new?\n## The file ``a_b.rs`` \n## Read-only\n## `__init__.py` and _that_\n"})
        self.commit({"README.md": "[a](docs/a.md#summary) [b](docs/a.md#summary-1) [c](docs/a.md#using-cargo-build-and-the-guide) [d](docs/a.md#whats-new) [e](docs/a.md#the-file-a_brs) [f](docs/a.md#read-only) [g](docs/a.md#__init__py-and-that)\n"})
        self.assertEqual(self.run_documents()[0], 0)
        self.commit({"README.md": "[x](docs/a.md#summary-2) [y](docs/a.md#nope) [z](#nope) [w](docs/a.md#the-file-a_b.rs) [v](docs/a.md#readonly)\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        for anchor in ("docs/a.md#summary-2", "docs/a.md#nope", "README.md#nope", "docs/a.md#the-file-a_b.rs", "docs/a.md#readonly"):
            with self.subTest(anchor=anchor):
                self.assertIn(f"no such heading: {anchor}", said)

    def test_a_heading_underlined_with_equals_or_minus_gets_its_name_like_the_others(self):
        self.commit({"docs/b.md": "Beta\n===\n\n# Beta\n\ntwo\nwords\n===\n\ntext\n\n---\n"})
        self.commit({"README.md": "[a](docs/b.md#beta) [b](docs/b.md#beta-1) [c](docs/b.md#two-words)\n"})
        self.assertEqual(self.run_documents()[0], 0)
        self.commit({"README.md": "[x](docs/b.md#beta-2) [y](docs/b.md#text) [z](docs/b.md#two-words-here)\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        for anchor in ("docs/b.md#beta-2", "docs/b.md#text", "docs/b.md#two-words-here"):
            with self.subTest(anchor=anchor):
                self.assertIn(f"no such heading: {anchor}", said)

class ThePaths(Repository):
    def test_a_path_in_backticks_or_in_a_block_of_code_that_is_not_there_is_red(self):
        self.commit({"src/main.rs": "", "docs/a.md": "", "README.md": "see `src/missing.rs`\n\n```\nbuild docs/missing.md now\n```\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertIn("README.md:1: no such file or folder: src/missing.rs", said)
        self.assertIn("README.md:4: no such file or folder: docs/missing.md", said)
        self.commit({"README.md": "see `src/main.rs` and `docs/a.md`\n\n```\ndocs/a.md\n```\n"})
        self.assertEqual(self.run_documents()[0], 0)

    def test_a_path_of_another_project_is_left_alone(self):
        self.commit({"docs/a.md": "", "README.md": "another project has `other-project/src/main.rs` and `github.com/x/y`\n"})
        self.assertEqual(self.run_documents()[0], 0)

    def test_a_path_with_a_star_a_placeholder_braces_or_three_dots_is_left_alone(self):
        self.commit({"docs/a.md": "", "README.md": "see `docs/*.md`, `docs/<NAME>.md`, `docs/{a,b}.md`, `docs/...`, `docs/.../missing.md` and [glob](docs/*.md)\n```\nalso `src/x/y/...` in a block\n```\n"})
        self.assertEqual(self.run_documents()[0], 0)

    def test_a_path_with_a_line_number_at_its_end(self):
        self.commit({"src/main.rs": "", "packaging/build.sh": "", "docs/a.md": "", "README.md": "see `src/main.rs:42`, `src/main.rs#L7`, `docs/a.md:10`, `packaging/build.sh:25-27`, `packaging/build.sh:25-27, 116`, `packaging/build.sh#L10-L20` and [l](docs/a.md#L3)\n"})
        self.assertEqual(self.run_documents()[0], 0)
        self.commit({"README.md": "see `src/missing.rs:42-44`, `packaging/missing.sh:25-27` and [l](docs/missing.md#L3-L9)\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        for target in ("src/missing.rs", "packaging/missing.sh", "docs/missing.md"):
            with self.subTest(target=target):
                self.assertIn(f"README.md:1: no such file or folder: {target}", said)

    def test_a_path_that_git_does_not_know_but_that_lies_on_the_disk(self):
        self.commit({"docs/a.md": "", "README.md": "[x](ghost.md) and `docs/ghost.md`\n"})
        (self.repo / "ghost.md").write_text("only on the disk\n")
        (self.repo / "docs" / "ghost.md").write_text("only on the disk\n")
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertIn("README.md:1: no such file or folder: ghost.md", said)
        self.assertIn("README.md:1: no such file or folder: docs/ghost.md", said)
        self.commit({"gone.md": "git knows this one\n", "README.md": "[y](gone.md)\n"})
        (self.repo / "gone.md").unlink()
        self.assertEqual(self.run_documents()[0], 0)
        self.commit({"README.md": "[x](missing.md)\n"})
        (self.repo / "README.md").write_text("fine\n")
        self.git("add", "--", "README.md")  # on the disk and in the index, but not committed: HEAD counts
        code, said = self.run_documents()
        self.assertEqual((code, "no such file or folder: missing.md" in said), (1, True))

class TheCargo(Repository):
    def test_a_cargo_command_that_names_a_package_no_cargo_toml_has_is_red(self):
        self.commit({
            "Cargo.toml": '[package]\nname = "mycrate"\n',
            "crates/other/Cargo.toml": '[package]\nname = "other-crate"\n',
            "README.md": "```\ncargo build -p mycrate\ncargo test --package other-crate\ncargo run -p=third\n```\nrun `cargo check -p fourth` now\nand cargo test -p fifth in a sentence\n",
        })
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertIn("README.md:4: no Cargo.toml has the package third", said)
        self.assertIn("README.md:6: no Cargo.toml has the package fourth", said)
        for gone in ("mycrate", "other-crate", "fifth"):
            with self.subTest(package=gone):
                self.assertNotIn(f"package {gone}", said)
        self.commit({"README.md": "```\ncargo build -p mycrate\ncargo test --package other-crate\n```\nrun `cargo check -p mycrate` now\nand cargo test -p other-crate in a sentence\n"})
        self.assertEqual(self.run_documents()[0], 0)

class TheRecords(Repository):
    def test_a_record_that_says_its_date_is_not_looked_at(self):
        self.commit({
            "README.md": "all fine, see [the handover](handovers/2024-05-01.md)\n",
            documents.RECORDS: '[[record]]\npath = "handovers/"\nreason = "one handover a day"\n',
            "handovers/2024-05-01.md": "# Handover\n\n[broken](missing.md) and `docs/missing.md`\n",
        })
        self.assertEqual(self.run_documents()[0], 0)

    def test_a_record_that_says_no_date_is_red(self):
        self.commit({
            "README.md": "all fine\n",
            documents.RECORDS: '[[record]]\npath = "handovers/"\nreason = "one handover a day"\n',
            "handovers/morning.md": "# Handover\n\nno date here\n",
            "handovers/2024-05-02.md": "the date is in the name\n",
            "handovers/eighth.md": "# Handover\n" + "".join(f"note {i}\n" for i in range(2, 8)) + "2024-05-08\n",
            "handovers/late.md": "# Handover\n" + "".join(f"note {i}\n" for i in range(2, 11)) + "2024-05-09\n",
        })
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertIn("handovers/morning.md:1: the record of one day says no date", said)
        self.assertIn("handovers/late.md:1: the record of one day says no date", said)
        self.assertNotIn("handovers/2024-05-02.md", said)
        self.assertNotIn("handovers/eighth.md", said)

    def test_a_date_that_is_no_real_day_is_no_date(self):
        self.commit({
            "README.md": "fine\n",
            documents.RECORDS: '[[record]]\npath = "days/"\nreason = "one a day"\n',
            "days/2026-13-45.md": "the name says a day that is none\n",
            "days/2026-02-30.md": "no real day in the name\n",
            "days/bad.md": "# Note\n\n2026-02-29 is no real day, 2026 is no leap year\n",
            "days/good.md": "# Note\n\n2024-02-29 was a real day\n",
        })
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        for name in ("days/2026-13-45.md", "days/2026-02-30.md", "days/bad.md"):
            with self.subTest(name=name):
                self.assertIn(f"{name}:1: the record of one day says no date", said)
        self.assertNotIn("days/good.md", said)

    def test_a_list_with_a_star_without_a_reason_or_a_name_that_is_not_there_is_red(self):
        self.commit({
            "README.md": "fine\n",
            documents.RECORDS: (
                '[[record]]\npath = "docs/star*.md"\nreason = "a record"\n'
                '[[record]]\npath = "docs/noreason.md"\n'
                '[[record]]\npath = "docs/not-there.md"\nreason = "a record"\n'
                '[[record]]\npath = "/abs.md"\nreason = "r"\n[[record]]\npath = "../up.md"\nreason = "r"\n[[record]]\npath = "nope/"\nreason = "r"\n[[record]]\npath = "blank.md"\nreason = "   "\n[[record]]\npath = "README.md"\nreason = "r"\n[[record]]\npath = "README.md"\nreason = "r"\n'
            ),
        })
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertIn(f"{documents.RECORDS}:2: path = 'docs/star*.md'", said)
        self.assertIn("reason and nothing else", said)
        self.assertIn("docs/not-there.md is no file at HEAD", said)
        for word in ("path = '/abs.md'", "path = '../up.md'", "the folder nope/ is not at HEAD", "neither is empty", "'README.md' is named twice"):
            self.assertIn(word, said)

class ThePages(Repository):
    def test_a_page_that_is_no_utf8_is_red(self):
        self.commit({"README.md": "fine\n", "docs/bad.md": b"# \xff\xfe broken\n"})
        code, said = self.run_documents()
        self.assertEqual(code, 1)
        self.assertIn("docs/bad.md:1: the page is no UTF-8", said)

    def test_a_repository_without_any_md_file_is_green_and_says_so(self):
        code, said = self.run_documents()
        self.assertEqual((code, said), (0, "no .md file at HEAD in .\n"))

    def test_the_first_lines_say_which_forms_it_reads_and_which_it_does_not(self):
        head = "\n".join((HERE / "documents.py").read_text().split("\n")[:8])
        self.assertIn("no complete reader of Markdown", head)
        self.assertIn("no table", head)

    def test_the_output_names_the_file_the_line_and_what_and_stops_after_100_lines(self):
        self.commit({"README.md": "".join(f"[x](missing{number}.md)\n" for number in range(150))})
        code, said = self.run_documents()
        lines = said.split("\n")
        self.assertEqual((code, len(lines), lines[0], lines[99], lines[100], lines[101]), (1, 102, "README.md:1: no such file or folder: missing0.md", "README.md:100: no such file or folder: missing99.md", "... and 50 more", ""))

    def test_folder_takes_only_the_md_files_that_git_knows_there(self):
        self.commit({"README.md": "[broken](missing.md)\n", "docs/a.md": "[broken too](missing.md)\n", "docs-old/a.md": "[old](missing.md)\n"})
        for words in (("docs",), ("docs/",)):
            with self.subTest(words=words):
                code, said = self.run_documents(*words)
                self.assertEqual(code, 1)
                self.assertIn("docs/a.md:1: no such file or folder: docs/missing.md", said)
                self.assertNotIn("README.md:1:", said)
                self.assertNotIn("docs-old", said)
        code, said = self.run_documents(folder="docs")  # FOLDER stands from the root, so where the script runs does not matter
        self.assertIn("README.md:1: no such file or folder: missing.md", said)
        self.assertIn("docs/a.md:1: no such file or folder: docs/missing.md", said)

class TheFolder(Repository):
    def test_a_folder_that_is_not_there_is_red_with_one_sentence(self):
        self.commit({"README.md": "fine\n", "docs/a.md": "fine\n"})
        for words, word in ((("nope",), "no folder"), (("nope/",), "no folder"), (("README.md",), "file"), (("docs/a.md",), "file")):
            with self.subTest(words=words):
                code, said = self.run_documents(*words)
                self.assertEqual(code, 1)
                self.assertEqual(len(said.strip().split("\n")), 1)
                self.assertIn(word, said)
        self.assertEqual(self.run_documents("docs")[0], 0)
        (self.repo / "ghost").mkdir()
        (self.repo / "ghost" / "a.md").write_text("only on the disk\n")
        code, said = self.run_documents("ghost")
        self.assertEqual(code, 1)
        self.assertEqual(len(said.strip().split("\n")), 1)
        self.assertIn("no folder", said)

    def test_a_place_that_is_no_git_repository_is_red(self):
        outside = self.repo.parent / "outside"
        outside.mkdir()
        done = subprocess.run([sys.executable, "-I", "-B", str(HERE / "documents.py")], cwd=outside, env=ENVIRONMENT | {"GIT_CEILING_DIRECTORIES": str(self.repo.parent)}, capture_output=True, encoding="utf-8", check=False)
        said = done.stdout + done.stderr
        self.assertEqual(done.returncode, 1)
        self.assertEqual(len(said.strip().split("\n")), 1)
        self.assertIn("no git repository", said)
        self.assertNotIn("Traceback", done.stderr)

    def test_a_repository_without_a_commit_is_red(self):
        empty = self.repo.parent / "empty"
        empty.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=empty, env=ENVIRONMENT, check=True, capture_output=True)
        done = subprocess.run([sys.executable, "-I", "-B", str(HERE / "documents.py")], cwd=empty, env=ENVIRONMENT, capture_output=True, encoding="utf-8", check=False)
        said = done.stdout + done.stderr
        self.assertEqual(done.returncode, 1)
        self.assertEqual(len(said.strip().split("\n")), 1)
        self.assertIn("no commit", said)
        self.assertNotIn("Traceback", done.stderr)

class TheAction(Repository):
    def test_the_action_runs_the_script_and_nothing_else(self):
        action = (HERE / "action.yml").read_text()
        run = re.search(r"^ *run: (.*)$", action, re.MULTILINE).group(1)
        self.assertEqual(run, 'python3 -I "$GITHUB_ACTION_PATH/documents.py"')
        self.assertIn("persist-credentials: false", action)
        self.commit({"README.md": "[broken](missing.md)\n"})
        before = {file: file.lstat().st_mtime_ns for file in self.repo.rglob("*")}
        done = subprocess.run(["bash", "-c", run], cwd=self.repo, env=ENVIRONMENT | {"GITHUB_ACTION_PATH": str(HERE)}, capture_output=True, encoding="utf-8", check=False)
        self.assertEqual({file: file.lstat().st_mtime_ns for file in self.repo.rglob("*")}, before)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(done.returncode, 1)
        self.assertIn("README.md:1: no such file or folder: missing.md", done.stdout + done.stderr)

if __name__ == "__main__":
    unittest.main()
