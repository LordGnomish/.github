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
WORKFLOW = f"name: Tests\non:\n  push:\njobs:\n  tests:\n    runs-on: ubuntu-24.04\n    permissions:\n      contents: read\n    steps:\n      - uses: actions/checkout@{COMMIT}\n"
CONFIG = "self-hosted-runner:\n  labels:\n    - ubuntu-26.04\n"


class ARedOne(unittest.TestCase):
    def run_with(self, listing=None, links=None, folders=None, hidden=None, workflows=WORKFLOW, checks=None, root_links=None, **files):
        with tempfile.TemporaryDirectory() as place:
            root = Path(place)
            if checks is not None:
                text = checks
            elif listing == "":
                text = "[checks]\n"
            elif listing is None and not files and not folders and not hidden:
                text = "[checks]\n"
            else:
                text = "[checks.a]\n" + (listing or LIST)
            (root / "checks.toml").write_text(text)
            if workflows is not None:
                folder = root / ".github" / "workflows"
                folder.mkdir(parents=True)
                (folder / "tests.yml").write_text(workflows)
                (root / ".github" / "actionlint.yaml").write_text(CONFIG)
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
            for name, target in (root_links or {}).items():
                (root / name).symlink_to(target)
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

    def test_a_noncanonical_uses_key_is_red(self):
        for action in (
            ACTION.replace("    - uses:", "    - uses :").replace(COMMIT, "v4").replace(" # v1", ""),
            ACTION.replace("    - uses:", "    -  uses:").replace(COMMIT, "v4").replace(" # v1", ""),
        ):
            with self.subTest(action=action):
                red, said = self.run_with(action_yml=action, test_a_py=GOOD)
                self.assertTrue(red)
                self.assertIn("not allowed", said)

    def test_a_uses_that_is_put_together_is_red(self):
        action = ACTION.replace(f"actions/checkout@{COMMIT}", f"${{{{ inputs.x }}}}/a@{COMMIT}")
        red, said = self.run_with(action_yml=action, test_a_py=GOOD)
        self.assertTrue(red)
        self.assertIn("full commit", said)

    def test_an_action_without_runs_is_red(self):
        red, said = self.run_with(action_yml="name: x\n", test_a_py=GOOD)
        self.assertTrue(red)
        self.assertIn("real action", said)

    def test_workflow_uses_must_be_pinned_and_present(self):
        unpinned = WORKFLOW.replace(COMMIT, "v4")
        local = WORKFLOW.replace(f"actions/checkout@{COMMIT}", "./other")
        quoted = WORKFLOW.replace(f"- uses: actions/checkout@{COMMIT}", f'- "uses": actions/checkout@v4')
        flow = WORKFLOW.replace(f"steps:\n      - uses: actions/checkout@{COMMIT}\n", "steps: [{uses: actions/checkout@v4}]\n")
        for word, kwargs in {
            "full commit": {"listing": "", "workflows": unpinned},
            "./": {"listing": "", "workflows": local},
            "full commit quoted": {"listing": "", "workflows": quoted},
            "full commit flow": {"listing": "", "workflows": flow},
            "missing": {"listing": "", "workflows": None},
        }.items():
            with self.subTest(word=word):
                red, said = self.run_with(**kwargs)
                self.assertTrue(red)
                self.assertTrue(said)

    def test_a_cached_actionlint_is_not_trusted(self):
        cache = Path(tempfile.gettempdir()) / "actionlint-1.7.12-linux_amd64"
        cache.mkdir(exist_ok=True)
        planted = cache / "actionlint"
        planted.write_text("#!/bin/sh\necho planted\nexit 0\n")
        planted.chmod(0o755)
        marker = cache / "ran"
        planted.write_text(f"#!/bin/sh\ntouch {marker}\nexit 0\n")
        red, said = self.run_with(listing="")
        self.assertEqual((red, marker.exists()), (False, False))

    def test_a_pycache_link_is_red(self):
        red, said = self.run_with(listing="", root_links={"__pycache__": "checks.toml"})
        self.assertTrue(red)
        self.assertIn("link", said)

    def test_a_check_name_must_be_one_plain_folder(self):
        red, said = self.run_with(checks='[checks."foo/bar"]\nfiles = ["action.yml"]\ntests = ["test_a.T.test_a"]\n')
        self.assertTrue(red)
        self.assertIn("plain folder", said)

    def test_the_workflow_keeps_ubuntu_26_04(self):
        text = Path(__file__).resolve().parent.joinpath(".github/workflows/tests.yml").read_text()
        self.assertIn("ubuntu-26.04", text)
        self.assertNotIn("ubuntu-latest", text)
        config = Path(__file__).resolve().parent.joinpath(".github/actionlint.yaml").read_text()
        self.assertIn("ubuntu-26.04", config)

    def test_hidden_uses_forms_are_red_and_do_not_loop(self):
        pin = f"actions/checkout@{COMMIT}"
        cases = [
            f'jobs:\n  tests:\n    steps:\n      - "\\x75ses": {pin}\n',
            f"jobs:\n  tests:\n    steps:\n      - !!str uses: {pin}\n",
            f"jobs:\n  tests:\n    steps:\n      - &k uses: {pin}\n",
            f"jobs:\n  tests:\n    steps:\n      - uses:\tactions/checkout@v4\n",
            "jobs:\n  tests:\n    steps:\n      - with: {a: 1, a: 2, uses: actions/checkout@v4}\n",
            "jobs:\n  tests:\n    steps:\n      -  run: |\n         uses: actions/checkout@v4\n",
            "jobs:\n  tests:\n    steps: [uses: actions/checkout@v4]\n",
        ]
        for workflow in cases:
            with self.subTest(workflow=workflow):
                red, said = self.run_with(listing="", workflows=workflow)
                self.assertTrue(red)
                self.assertTrue(said)

    def test_another_actionlint_config_is_red(self):
        with tempfile.TemporaryDirectory() as place:
            root = Path(place)
            (root / "checks.toml").write_text("[checks]\n")
            (root / ".github" / "workflows").mkdir(parents=True)
            (root / ".github" / "workflows" / "tests.yml").write_text(WORKFLOW)
            (root / ".github" / "actionlint.yaml").write_text(CONFIG)
            (root / ".github" / "actionlint.yml").write_text(CONFIG)
            said = io.StringIO()
            with mock.patch.object(tests, "ROOT", root), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said):
                self.assertTrue(tests.main())
            self.assertIn("another actionlint config", said.getvalue())


if __name__ == "__main__":
    unittest.main()
