"""Is tests.py red when it should be?"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests

COMMIT = "0123456789" * 4
ACTION = f"runs:\n  using: composite\n  steps:\n    - uses: actions/checkout@{COMMIT} # v1\n    - run: python3 check.py\n      shell: bash\n"
GOOD = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(True)\n"
LIST = 'files = ["action.yml", "test_a.py"]\ntests = ["test_a.T.test_a"]\n'


class ARedOne(unittest.TestCase):
    def run_with(self, listing=None, links=None, folders=None, hidden=None, **files):
        with tempfile.TemporaryDirectory() as place:
            root = Path(place)
            if listing == "":
                checks = "[checks]\n"
            elif listing is None and not files and not folders and not hidden:
                checks = "[checks]\n"
            else:
                checks = "[checks.a]\n" + (listing or LIST)
            (root / "checks.toml").write_text(checks)
            if files or links:
                (root / "a").mkdir()
            for name, text in files.items():
                file = root / "a" / name.replace("_yml", ".yml").replace("_py", ".py")
                file.write_text(text)
            for name, target in (links or {}).items():
                (root / "a" / name).symlink_to(target)
            for name in folders or []:
                (root / name).mkdir()
            for name in hidden or []:
                (root / name).mkdir()
            said = io.StringIO()
            with mock.patch.object(tests, "ROOT", root), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said):
                return tests.main(), said.getvalue()

    def test_a_good_check_is_green(self):
        self.assertEqual(self.run_with(action_yml=ACTION, test_a_py=GOOD), (False, ""))

    def test_nothing_there_yet_is_green(self):
        self.assertEqual(self.run_with(listing=""), (False, ""))

    def test_everything_else_is_red(self):
        for word, kwargs in {
            "no action.yml": {"test_a_py": GOOD, "listing": 'files = ["test_a.py"]\ntests = ["test_a.T.test_a"]\n'},
            "no tests": {"action_yml": ACTION, "check_py": "", "listing": 'files = ["action.yml", "check.py"]\ntests = []\n'},
            "do not pass": {"action_yml": ACTION, "test_a_py": GOOD.replace("True)", "False)")},
            "left out": {"action_yml": ACTION, "test_a_py": GOOD.replace("    def", "    @unittest.skip('later')\n    def")},
            "without a full commit": {"action_yml": ACTION.replace(COMMIT, "v7").replace(" # v1", ""), "test_a_py": GOOD},
        }.items():
            with self.subTest(word=word):
                red, said = self.run_with(**kwargs)
                self.assertTrue(red)
                self.assertIn(word, said)

    def test_a_check_that_was_deleted_is_red(self):
        red, said = self.run_with(listing=LIST)
        self.assertTrue(red)
        self.assertIn("gone", said)

    def test_a_test_that_was_renamed_is_red(self):
        red, said = self.run_with(action_yml=ACTION, test_a_py=GOOD.replace("test_a", "test_b"))
        self.assertTrue(red)
        self.assertIn("gone", said)
        self.assertIn("new", said)

    def test_a_test_with_expected_failure_is_red(self):
        text = GOOD.replace("    def", "    @unittest.expectedFailure\n    def").replace("True)", "False)")
        red, said = self.run_with(action_yml=ACTION, test_a_py=text)
        self.assertTrue(red)
        self.assertIn("expected to fail", said)

    def test_a_uses_in_quotes_is_red(self):
        action = ACTION.replace(f"actions/checkout@{COMMIT}", f'"actions/checkout@{COMMIT}"')
        red, said = self.run_with(action_yml=action, test_a_py=GOOD)
        self.assertTrue(red)
        self.assertIn("quotes", said)

    def test_a_local_uses_is_red(self):
        action = ACTION.replace(f"actions/checkout@{COMMIT}", "./other")
        red, said = self.run_with(action_yml=action, test_a_py=GOOD)
        self.assertTrue(red)
        self.assertIn("./", said)

    def test_a_link_instead_of_a_script_is_red(self):
        listing = 'files = ["action.yml", "check.py", "test_a.py"]\ntests = ["test_a.T.test_a"]\n'
        red, said = self.run_with(listing=listing, action_yml=ACTION, test_a_py=GOOD, links={"check.py": "action.yml"})
        self.assertTrue(red)
        self.assertIn("link", said)

    def test_a_folder_nobody_named_is_red(self):
        red, said = self.run_with(listing="", folders=["stray"])
        self.assertTrue(red)
        self.assertIn("nobody has named", said)

    def test_a_hidden_folder_is_red(self):
        red, said = self.run_with(listing="", hidden=[".secret"])
        self.assertTrue(red)
        self.assertIn("hidden", said)


if __name__ == "__main__":
    unittest.main()
