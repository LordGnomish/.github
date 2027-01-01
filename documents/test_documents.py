"""Is documents.py red when a page names something that is not there, and only then? Each test makes a small repository."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Nothing of this computer comes in: no setting of git, and no pull request that these tests run for.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
# A new git tidies up later, on its own, and then the folder is not there any more.
ENVIRONMENT |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false"}
GONE, NO_HEADING = "no such file or folder:", "no such heading:"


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

    def start(self):
        """Starts the check on what lies here. Gives back how it ends, the red sentences, and the other lines but the first."""
        command = [sys.executable, "-I", HERE / "documents.py"]
        done = subprocess.run(command, cwd=self.repo, env=ENVIRONMENT, capture_output=True, encoding="utf-8", check=False)
        self.assertEqual(done.stderr, "")
        first, *lines = done.stdout.splitlines()
        parents = self.git("rev-parse", "HEAD^@").split()
        self.assertEqual(first, f"Looked at: commit {self.git('rev-parse', 'HEAD')}, parents {' and '.join(parents) or 'none'}")
        red = [line.removeprefix("RED: ") for line in lines if line.startswith("RED: ")]
        return done.returncode, red, [line for line in lines if not line.startswith("RED: ")]

    def on_main(self, files, *red):
        """These files come to main, and exactly these sentences are red."""
        self.commit(files)
        self.assertEqual(self.start()[:2], (1 if red else 0, [*red]))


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
        self.on_main({"README.md": "[a](#top) [b](docs/a.md#some-words) [c](docs/a.md#Some-Words-1) [d](docs/a.md?a#here)\n# Größe\n"
                                   "[e](#gr%C3%B6%C3%9Fe) [f](docs/a.md#L7) [g](src/main.rs#gone) [h](docs#gone) [i](link.md#gone)"})
        self.on_main({"README.md": "[a](#some-words)\n[b](docs/a.md#some-words-2) [c](docs/a.md#some.words)"},
                     f"README.md:1: {NO_HEADING} README.md#some-words",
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
        self.assertEqual(self.start(), (0, [], ["Pages: 0 read"]))
        self.commit({"README.md": "".join(f"[a]({number}.md)\n" for number in range(1, 103))})
        code, red, others = self.start()
        self.assertEqual((code, len(red), red[-1]), (1, 100, f"README.md:100: {GONE} 100.md"))
        self.assertEqual(others, ["... and 2 more", "Pages: 1 read"])

    def test_a_name_that_brings_something_into_the_log(self):
        self.on_main({"a\n::b.md": "[a](##[c)"}, rf"a\n: :b.md:1: {NO_HEADING} a\n: :b.md## [c")


class TheRun(Repository):
    def test_the_action(self):
        action = (HERE / "action.yml").read_text()
        self.assertEqual(action.count("fetch-depth: 2\n") + action.count("persist-credentials: false\n"), 2)
        command, environment = re.search(r"\n +run: (.*)\n", action)[1], ENVIRONMENT | {"GITHUB_ACTION_PATH": str(HERE)}
        self.commit({"README.md": "[a](gone.md)"})
        done = subprocess.run(["bash", "-c", command], cwd=self.repo, env=environment, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout.splitlines()[1:], [f"RED: README.md:1: {GONE} gone.md", "Pages: 1 read"])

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
