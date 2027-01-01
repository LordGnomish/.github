"""When something about the input is not right, nobody is asked and nothing is changed."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = {"a.txt": b"alpha", "bom.json": b'{"a":2,"b":1}', "main.bin": b"main"}
GOOD = {
    "PUBLISH_MAIN": "main.bin",
    "PUBLISH_LIST": "bom.json",
    "GITHUB_REPOSITORY": "owner/name",
    "GITHUB_SHA": "a" * 40,
    "GITHUB_WORKFLOW_REF": "owner/name/.github/workflows/release.yml@refs/heads/main",
}


class Inputs(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.files, self.asked = self.root / "files", self.root / "asked"
        self.files.mkdir()
        for name, data in FILES.items():
            (self.files / name).write_bytes(data)
        gh = self.root / "gh"
        gh.write_text(f'#!/bin/sh\necho "$@" >> {self.asked}\nexit 1\n')
        gh.chmod(0o755)

    def asks(self, **env):
        """Whether somebody was asked. It always ends with a 1, because this gh never answers."""
        path = f"{self.root}{os.pathsep}{os.environ['PATH']}"
        env = os.environ | GOOD | {"PATH": path, "PUBLISH_FOLDER": str(self.files)} | env
        done = subprocess.run([sys.executable, "-I", "publish.py"], cwd=HERE, env=env, capture_output=True, text=True,
                              timeout=30, stdin=subprocess.DEVNULL, check=False)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(len(done.stderr.splitlines()), 1, done.stderr)
        asked = self.asked.exists()
        self.assertEqual(done.stderr != "the input is not right\n", asked)
        self.asked.unlink(missing_ok=True)
        return asked

    def test_good_input_goes_on(self):
        self.assertTrue(self.asks())
        self.assertTrue(self.asks(PUBLISH_MAIN="a.txt"))

    def test_a_name_that_is_not_right(self):
        ref = GOOD["GITHUB_WORKFLOW_REF"]
        cases = [
            ("GITHUB_SHA", ["", "a" * 39, "a" * 41, "A" * 40, "main"]),
            ("GITHUB_REPOSITORY", ["", "owner", "owner/name/extra", "owner/other"]),
            ("GITHUB_WORKFLOW_REF", ["", "any text", ref.replace("main", "other"), ref.replace("heads/main", "tags/main"),
                                     ref.replace("owner/name", "owner/other"), ref + "x", ref.replace("release.yml", "a/b.yml"),
                                     ref.replace("release.yml", "release.txt")]),
            ("PUBLISH_FOLDER", ["", str(self.root / "nowhere"), str(self.root)]),
            ("PUBLISH_MAIN", ["", "nope.bin", "../files/main.bin"]),
            ("PUBLISH_LIST", ["", "nope.json", "a.txt"]),
        ]
        for name, values in cases:
            for value in values:
                with self.subTest(name=name, value=value):
                    self.assertFalse(self.asks(**{name: value}))

    def test_a_folder_that_is_not_right(self):
        cases = {
            "a link": ("link", lambda path: path.symlink_to("a.txt")),
            "a folder": ("folder", Path.mkdir),
            "a pipe": ("pipe", os.mkfifo),
        }
        cases |= {f"the name {name}": (name, Path.touch) for name in ("a b.txt", ".hidden", "end.", "\u00e4.txt", "-x")}
        for case, (name, makes) in cases.items():
            with self.subTest(case=case):
                path = self.files / name
                makes(path)
                self.assertFalse(self.asks())
                path.rmdir() if case == "a folder" else path.unlink()
        self.assertTrue(self.asks())

    def test_how_many_files(self):
        for number in range(17):
            (self.files / f"more-{number}.txt").touch()
        self.assertTrue(self.asks())
        (self.files / "one-too-many.txt").touch()
        self.assertFalse(self.asks())

    def test_a_list_of_packages_that_is_none(self):
        for text in (b"[1, 2, 3]", b"{", b"", b"\xff"):
            with self.subTest(text=text):
                (self.files / "bom.json").write_bytes(text)
                self.assertFalse(self.asks())


if __name__ == "__main__":
    unittest.main()
