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


class ARedOne(unittest.TestCase):
    def run_with(self, **files):
        with tempfile.TemporaryDirectory() as place:
            for name, text in files.items():
                file = Path(place, "a", name.replace("_yml", ".yml").replace("_py", ".py"))
                file.parent.mkdir(exist_ok=True)
                file.write_text(text)
            said = io.StringIO()
            with mock.patch.object(tests, "ROOT", Path(place)), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said):
                return tests.main(), said.getvalue()

    def test_a_good_check_is_green(self):
        self.assertEqual(self.run_with(action_yml=ACTION, test_a_py=GOOD), (False, ""))

    def test_nothing_there_yet_is_green(self):
        self.assertEqual(self.run_with(), (False, ""))

    def test_everything_else_is_red(self):
        for word, files in {
            "no action.yml": {"test_a_py": GOOD},
            "no tests": {"action_yml": ACTION, "check_py": ""},
            "do not pass": {"action_yml": ACTION, "test_a_py": GOOD.replace("True)", "False)")},
            "or there are none": {"action_yml": ACTION, "test_a_py": "import unittest\n"},
            "left out": {"action_yml": ACTION, "test_a_py": GOOD.replace("    def", "    @unittest.skip('later')\n    def")},
            "without a full commit: ['- uses: actions/checkout@v7']": {"action_yml": ACTION.replace(COMMIT, "v7").replace(" # v1", ""), "test_a_py": GOOD},
        }.items():
            with self.subTest(word=word):
                red, said = self.run_with(**files)
                self.assertTrue(red)
                self.assertIn(word, said)


if __name__ == "__main__":
    unittest.main()
