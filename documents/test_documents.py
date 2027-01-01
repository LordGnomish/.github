"""Is documents.py red when a page names something that is not there, and only then? Each test makes a small repository."""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Nothing of this computer comes in: no setting of git, and no pull request that these tests run for.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
# A new git tidies up later, on its own, and then the folder is not there any more.
ENVIRONMENT |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false"}
LIST = ".github/documents.toml"
GONE, NO_HEADING = "no such file or folder:", "no such heading:"
OLD, WHY = "# Old\n[a](gone.md)\n", "It says what was there on that day."  # a page of an earlier day, and why it is left out


def entry(path, text=OLD, reason=WHY):
    """The entry for a page with this text."""
    return f'[[record]]\npath = "{path}"\nsha256 = "{hashlib.sha256(text.encode()).hexdigest()}"\nreason = "{reason}"\n\n'


class Repository(unittest.TestCase):
    def setUp(self):
        self.begin()

    def begin(self):
        """A new and empty repository. A test with many cases calls it for each of them."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q", "-b", "main")

    def git(self, *words):
        return subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        """A dict of names and texts in a new commit. None takes a file away, and a Path makes a link."""
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)
            if isinstance(text, Path):
                path.symlink_to(text)
            elif text is not None:
                path.write_bytes(text if isinstance(text, bytes) else text.encode())
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def run_it(self, *words, ref="refs/heads/main"):
        command, environment = [sys.executable, "-I", HERE / "documents.py", *words], ENVIRONMENT | {"GITHUB_REF": ref}
        done = subprocess.run(command, cwd=self.repo, env=environment, capture_output=True, encoding="utf-8", check=False)
        self.assertEqual(done.stderr, "")
        return done.returncode, done.stdout

    def start(self, *words, **more):
        """Starts the check on what lies here. Gives back how it ends, the red sentences, and the other lines but the first."""
        code, said = self.run_it(*words, **more)
        first, *lines = said.splitlines()
        parents = self.git("rev-parse", "HEAD^@").split()
        self.assertEqual(first, f"Looked at: commit {self.git('rev-parse', 'HEAD')}, parents {' and '.join(parents) or 'none'}")
        red = [line.removeprefix("RED: ") for line in lines if line.startswith("RED: ")]
        return code, red, [line for line in lines if not line.startswith("RED: ")]

    def on_main(self, files, *red):
        """These files come to main, and exactly these sentences are red."""
        self.commit(files)
        self.assertEqual(self.start()[:2], (1 if red else 0, [*red]))

    def pull(self, base, change, red, *others):
        """These files on main, and then this change, put together with it as GitHub does it. Exactly these lines come out."""
        self.commit(base)
        self.git("switch", "-q", "-c", "change")
        self.commit(change)
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-ff", "--no-edit", "change")
        self.git("branch", "-q", "-D", "change")
        self.assertEqual(self.start(ref="refs/pull/7/merge"), (1 if red else 0, red, [*others]))


class TheLinks(Repository):
    def test_a_file_or_a_folder(self):
        self.commit({"docs/a b.md": "", "docs/größe.md": "", "src/main.rs": ""})
        self.on_main({
            "README.md": "[a](src/main.rs) [b](src) [c](docs/) ![d](docs/a%20b.md) [e](docs/gr%C3%B6%C3%9Fe.md)\n[f](docs/größe.md) [g](/)",
            "docs/page.md": "[a](../src) [b](a%20b.md) [c](/src/main.rs) [d](.)",
        })
        text = "[a](gone.md) [a](gone.md) ![b](docs/gone/)\n[c](Src/main.rs)\n\n[d]: /docs/a%20c.md"
        self.on_main({"README.md": text, "docs/page.md": "[e](src)"},
                     f"README.md:1: {GONE} docs/gone", f"README.md:1: {GONE} gone.md", f"README.md:2: {GONE} Src/main.rs",
                     f"README.md:4: {GONE} docs/a c.md", f"docs/page.md:1: {GONE} docs/src")

    def test_what_nobody_can_know_here(self):
        self.on_main({"a/b.md": "[a](https://example.com/gone) [b](mailto:a@example.com) [c](//example.com/gone) [d](../../gone)\n"
                                "[e](../../a/gone.md) [f](*.md) [g](<NAME>.md) [h]({a}.md) [i]($a.md) [j](.../a.md)"})

    def test_a_heading(self):
        self.commit({"docs/a.md": "# Some words\n\nSome words\n---\n<a name='Here'></a>", "src/main.rs": "", "link.md": Path("docs/a.md")})
        self.on_main({"README.md": "[a](#top) [b](docs/a.md#some-words) [c](docs/a.md#Some-Words-1) [d](docs/a.md?a#Here)\n# Größe\n"
                                   "[e](#gr%C3%B6%C3%9Fe) [f](docs/a.md#L7) [g](src/main.rs#gone) [h](docs#gone) [i](link.md#gone)"})
        self.on_main({"README.md": "[a](#some-words)\n[b](docs/a.md#some-words-2) [c](docs/a.md#some.words) [d](docs/a.md#L7garbage) [e](docs/a.md#here)"},
                     f"README.md:1: {NO_HEADING} README.md#some-words",
                     f"README.md:2: {NO_HEADING} docs/a.md#L7garbage", f"README.md:2: {NO_HEADING} docs/a.md#here",
                     f"README.md:2: {NO_HEADING} docs/a.md#some-words-2", f"README.md:2: {NO_HEADING} docs/a.md#some.words")

    def test_only_the_commit_counts(self):
        self.commit({"README.md": "[a](a.txt) [b](b.txt)", "a.txt": "", "link.md": Path("[c](gone.md)"), "NOTE.MD": "[d](d.txt)"})
        for name, text in {"b.txt": "", "NOTE.MD": "", "new.md": "[e](gone.md)"}.items():
            (self.repo / name).write_text(text)
        (self.repo / "a.txt").unlink()
        (self.repo / "README.md").chmod(0o755)
        self.git("add", "--all")  # all this lies only on the disk, and in the index
        self.assertEqual(self.start()[1], [f"NOTE.MD:1: {GONE} d.txt", f"README.md:1: {GONE} b.txt"])
        self.git("commit", "-q", "-m", "a change")
        self.git("replace", "HEAD^{tree}", "HEAD^^{tree}")  # git would show the old files now
        self.assertEqual(self.start()[1], [f"README.md:1: {GONE} a.txt", f"new.md:1: {GONE} gone.md"])

    def test_a_page_that_is_no_text(self):
        self.commit({"README.md": b"\xef\xbb\xbf# One\n[a](#one)", "a.md": b"# \xff\n[a](gone.md)"})
        code, red, _ = self.start()
        self.assertEqual((code, len(red), red[1]), (1, 2, f"a.md:2: {GONE} gone.md"))
        self.assertRegex(red[0], "^a.md is no UTF-8, so nobody can read it: .*0xff")

    def test_how_much_it_says(self):
        self.commit({"a.txt": ""})
        self.assertEqual(self.start(), (0, [], ["Pages: 0 read, 0 left out"]))
        self.commit({"README.md": "".join(f"[a]({number}.md)\n" for number in range(1, 103))})
        code, red, others = self.start()
        self.assertEqual((code, len(red), red[-1]), (1, 100, f"README.md:100: {GONE} 100.md"))
        self.assertEqual(others, ["... and 2 more", "Pages: 1 read, 0 left out"])

    def test_a_name_that_brings_something_into_the_log(self):
        self.on_main({"a\n::b.md": "[a](##[c)"}, rf"a\n: :b.md:1: {NO_HEADING} a\n: :b.md## [c")


class TheCode(Repository):
    def test_a_path(self):
        self.commit({"src/main.rs": "", "docs/a.md": "", ".github/workflows/a.yml": ""})
        forms = "{} ./{} {}/ {}. {}/. {}! {}:42-44 {}#L7 {}::name ({}) f('{}')[0] --file={},1 x;{};y a|{}|b a={}&&b".split()
        text = "".join(f"`{form}`\n" for form in forms) + "```\n{}\n``\n  {}\n```\n`a\n{}` {}"
        for path in "src/main.rs", "docs/a.md", "src/", ".github/workflows/a.yml":
            self.on_main({"README.md": text.replace("{}", path)})
        for path in "src/gone.rs", "docs/a.md/b.c", "src/a/b+c_d-e.ü", ".github/workflows/b.yml":
            lines = *range(1, 16), 17, 19, 22
            self.on_main({"README.md": text.replace("{}", path)}, *(f"README.md:{line}: {GONE} {path}" for line in lines))

    def test_no_path(self):
        names = "*.rs <a>.rs {a,b}.rs $a.rs ../b.rs ... a?.rs @a.b a…b.c %s.rs ~a.b a a.b/c".split()
        self.on_main({"src/main.rs": "", ".github/workflows/a.yml": "", "README.md": "\n".join([
            *(f"`src/{name}`" for name in names), "`a/b.md` `/src/a.rs` `src//a.rs` `a.rs` src/a.rs `src a.rs` `main:src/a.rs`",
            "`https://example.com/src/a.rs` `.github/documents.toml` [`src/a.rs`](https://example.com/src/a.rs)"])})

    def test_where_a_path_begins(self):
        self.commit({"src/main.rs": "", "house/src/lib.rs": "", "house/check/a.py": ""})
        self.on_main({"house/docs/page.md": "`house/src/lib.rs` `src/main.rs` `src/lib.rs` `check/a.py` `check/b.py`\n`src/a.py` `lib.rs`"},
                     f"house/docs/page.md:2: {GONE} src/a.py")

    def test_what_a_pull_request_takes_away(self):
        base = {"a.py": "", "tools/b": "", "docs/d/a.py": "", "docs/d/c": ""}
        base |= {"docs/e.md": "`a.py` `tools/b` `d/c`\n`c.py` `tools` a.py `d/a.py`"}
        red, read = [f"docs/e.md:1: {GONE} {path}" for path in ("a.py", "d/c", "tools/b")], "Pages: 1 read, 0 left out"
        self.pull(base, {"a.py": None, "tools/b": None, "docs/d/c": None}, red, read)
        self.assertEqual(self.start("--base", "HEAD^1"), (1, red, [read]))
        self.on_main({})
        self.pull(base, {"a.py": None, "docs/a.py": ""}, [], read)

    def test_another_place(self):
        for go in "cd a", "git clone a", "git checkout a", "git switch a":
            with self.subTest(go):
                self.on_main({"src/main.rs": "", "README.md": f"```\ncat src/a.c\n{go}\ncat src/b.c\n```\n`src/c.c`"},
                             f"README.md:2: {GONE} src/a.c", f"README.md:4: {GONE} src/b.c", f"README.md:6: {GONE} src/c.c")
        self.on_main({"README.md": "```\n(cd a;\ncat src/a.c) && cat src/b.c\n```\n`abcd src/c.c`"},
                     f"README.md:3: {GONE} src/a.c", f"README.md:3: {GONE} src/b.c", f"README.md:5: {GONE} src/c.c")

    def test_a_package(self):
        text = "".join(f"`{command}`\n" for command in (
            "cargo test -p {}", "cargo build --locked --package {}", "cargo run --package={} -- -p x", "cargo tree -p '{}@1.2'",
            "a && cargo +nightly t -p{}", "cargo test \\\n  -p a_1 \\\n  -p {}; mkdir -p x"))
        text += "```\ncargo build\nmkdir -p x\n```\n`cargo test -p $x -p <x> -p x*` `-p x` cargo test -p x"
        self.on_main({"README.md": text})  # without a package here, it is one of another project
        self.commit({"Cargo.toml": '[package]\nname = "a_1"\n', "b/Cargo.toml": "package.name = 'b-1'",
                     "Cargo.lock": '[[package]]\nname = "serde"\n', "c.toml": 'name = "c"'})
        for name in "a_1", "b-1", "serde":
            self.on_main({"README.md": text.replace("{}", name)})
        lines = 1, 2, 3, 4, 5, 8
        self.on_main({"README.md": text.replace("{}", "c")}, *(f"README.md:{line}: no Cargo.toml has the package c" for line in lines))

    def test_cargo_comments_and_unrelated_names_do_not_count(self):
        self.on_main({"Cargo.toml": '[package]\nname = "real"\n# name = "fake"\n[metadata]\nname = "fake"\n',
                      "README.md": '`cargo test -p fake` `cargo test -p real`'},
                     "README.md:1: no Cargo.toml has the package fake")
        self.on_main({"Cargo.toml": '[workspace]\nmembers = []\n',
                      "README.md": '`cargo test -p missing`'},
                     "README.md:1: no Cargo.toml has the package missing")

    def test_invalid_cargo_metadata_is_red(self):
        for body in ('[package\n', '[package]\nname=42\n', '[package]\nname="a"\nname="b"\n'):
            with self.subTest(body=body):
                self.commit({"Cargo.toml": body, "README.md": "plain"})
                code, red, _ = self.start()
                self.assertEqual(code, 1)
                self.assertTrue(red[0].startswith("Cargo.toml: invalid Cargo package metadata:"))

    def test_removed_last_cargo_manifest_is_not_external(self):
        self.pull({"Cargo.toml": '[package]\nname="real"\n',
                   "README.md": '`cargo test -p real`'}, {"Cargo.toml": None},
                  ["README.md:1: no Cargo.toml has the package real"], "Pages: 1 read, 0 left out")


class TheList(Repository):
    RED, LEFT_OUT = f"docs/old.md:2: {GONE} docs/gone.md", f"docs/old.md is left out: {WHY}"
    NEW = f"{LIST}: the entry for docs/old.md is new here. It counts as soon as the base has it"

    def test_first_the_page_and_then_its_entry(self):
        self.pull({"docs/gone.md": ""}, {"docs/old.md": OLD, "README.md": "[a](docs/old.md)"}, [], "Pages: 3 read, 0 left out")
        self.pull({}, {LIST: entry("docs/old.md")}, [], self.NEW, "Pages: 3 read, 0 left out")
        self.pull({}, {"docs/gone.md": None}, [], self.LEFT_OUT, "Pages: 1 read, 1 left out")
        self.assertEqual(self.start(), (0, [], [self.LEFT_OUT, "Pages: 1 read, 1 left out"]))
        self.pull({}, {LIST: entry("docs/old.md", reason="Another one.")}, [self.RED], self.NEW, "Pages: 2 read, 0 left out")

    def test_nobody_excuses_a_page_in_one_step(self):
        good, listed = "# Old\n", entry("docs/old.md")
        for name, base, change in (
            ("both are new", {}, {"docs/old.md": OLD, LIST: listed}),
            ("the page gets old", {"docs/old.md": OLD, "docs/gone.md": ""}, {"docs/gone.md": None, LIST: listed}),
            ("both change", {"docs/old.md": good, LIST: entry("docs/old.md", good)}, {"docs/old.md": OLD, LIST: listed}),
        ):
            with self.subTest(name):
                self.begin()
                self.pull(base | {"a.txt": ""}, change, [self.RED], self.NEW, "Pages: 1 read, 0 left out")

    def test_an_entry_that_nothing_needs(self):
        self.commit({"docs/old.md": "# New", "a.txt": OLD, "docs/other.md": OLD})
        paths = "docs/old.md", "docs/gone.md", "docs/", "docs/*.md", "a.txt"
        why = "is not needed, because there is no page with this content. Delete it"
        self.on_main({LIST: "".join(map(entry, paths))}, *(f"{LIST}: the entry for {path} {why}" for path in paths),
                     f"docs/other.md:2: {GONE} docs/gone.md")

    def test_a_list_that_is_not_right(self):
        good = entry("docs/old.md")
        self.commit({"docs/old.md": OLD, LIST: good})
        for wrong in ("[[record]\n", good.replace("record", "page"), good.replace("[[record]]", "[record]"), "record = [5]\n",
                      "record = 5\n", "a = 1\n" + good, good.replace("reason", "# reason"), good.replace("reason", "more = 'x'\nreason"),
                      good.replace(WHY, "  "), good.replace(f'"{WHY}"', "5"), good * 2, b"\xff"):
            with self.subTest(wrong):
                self.commit({LIST: wrong})
                code, red, _ = self.start()
                self.assertEqual((code, len(red), red[1:]), (1, 2, [self.RED]))
                self.assertRegex(red[0], r"^\.github/documents\.toml is not right: .")
        self.pull({}, {LIST: good}, [self.RED], self.NEW, "Pages: 1 read, 0 left out")  # now the broken one is the list of the base

    def test_a_link_into_a_page_that_is_left_out(self):
        self.on_main({LIST: entry("docs/old.md"), "docs/old.md": OLD, "README.md": "[a](docs/old.md#old) [b](docs/old.md#new)"},
                     f"README.md:1: {NO_HEADING} docs/old.md#new")

    def test_the_example_in_the_text_at_the_top(self):
        text = (HERE / "documents.py").read_text()
        listed = textwrap.dedent(text[text.index("    [[record]]"):text.index("An entry is for")])
        listed = listed.replace("...", hashlib.sha256(OLD.encode()).hexdigest())
        self.on_main({LIST: listed, "docs/records/2026-12-27-status.md": OLD})

    def test_the_entries_that_it_prints(self):
        self.commit({"docs/a/größe.md": OLD, "docs/b.MD": OLD, "docs/c.txt": OLD, "docs-2/d.md": ""})
        code, said = self.run_it("--entries", "docs", 'So "it" was: \U0001d11e')
        self.assertEqual((code, said.count("[[record]]"), self.run_it("--entries", "docs/", 'So "it" was: \U0001d11e')), (0, 2, (0, said)))
        self.on_main({LIST: said})


class TheRun(Repository):
    def test_the_action(self):
        action = (HERE / "action.yml").read_text()
        self.assertEqual(action.count("fetch-depth: 2\n") + action.count("persist-credentials: false\n"), 2)
        command, environment = re.search(r"\n +run: (.*)\n", action)[1], ENVIRONMENT | {"GITHUB_ACTION_PATH": str(HERE)}
        self.commit({"README.md": "[a](gone.md)"})
        done = subprocess.run(["bash", "-c", command], cwd=self.repo, env=environment, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout.splitlines()[1:], [f"RED: README.md:1: {GONE} gone.md", "Pages: 1 read, 0 left out"])

    def test_nothing_is_left_beside_the_program(self):
        names = ["documents.py", "read_pages.py"]
        for name in names:
            shutil.copy(HERE / name, self.repo)
        command = [sys.executable, "-I", "documents.py"]
        done = subprocess.run(command, cwd=self.repo, env=ENVIRONMENT, capture_output=True, text=True, check=False)
        self.assertRegex(done.stdout, "^RED: git rev-parse does not work: ")  # here is no commit
        self.assertEqual((done.returncode, sorted(path.name for path in self.repo.iterdir())), (1, [".git", *names]))


if __name__ == "__main__":
    unittest.main()
