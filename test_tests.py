"""Everything that tests.py has to refuse. Run with: python3 -I -B test_tests.py"""

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.append(str(Path(__file__).resolve().parent))
import tests  # noqa: E402

COMMIT = "a1b2c3d4e5" * 4
USES = f"uses: actions/checkout@{COMMIT}"
RUN = 'run: python3 -I "$GITHUB_ACTION_PATH/check.py"'
ACTION = f"name: A\ndescription: B\nruns:\n  using: composite\n  steps:\n    - {USES} # v1\n    - {RUN}\n      shell: bash\n"
WORKFLOW = f"name: Tests\non:\n  push:\njobs:\n  tests:\n    runs-on: ubuntu-26.04\n    permissions:\n      contents: read\n    steps:\n      - {USES}\n"
TEST = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(True)\n"
GOOD = {
    "checks.toml": '[checks.a]\nfiles = ["action.yml", "check.py", "test_a.py"]\ntests = ["test_a.T.test_a"]\n',
    ".github/actionlint.yaml": "self-hosted-runner:\n  labels:\n    - ubuntu-26.04\n",
    ".github/workflows/tests.yml": WORKFLOW,
    "a/action.yml": ACTION,
    "a/check.py": "",
    "a/test_a.py": TEST,
}


class ARedOne(unittest.TestCase):
    def run_with(self, changed, link=None):
        """Runs tests.py in a folder where all is well except for what is changed. A file with None is not there."""
        with tempfile.TemporaryDirectory() as place:
            root, said = Path(place), io.StringIO()
            for name, text in {**GOOD, **changed}.items():
                if text is not None:
                    (root / name).parent.mkdir(parents=True, exist_ok=True)
                    (root / name).write_text(text)
            if link:
                (root / link).unlink(missing_ok=True)
                (root / link).symlink_to(root / "checks.toml")
            with mock.patch.object(tests, "ROOT", root), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said):
                return tests.main(), said.getvalue()

    def all_red(self, cases):
        for name, (word, changed) in cases.items():
            with self.subTest(name=name):
                red, said = self.run_with(changed)
                self.assertTrue(red)
                self.assertIn(word, said)

    def test_a_good_check_is_green(self):
        self.assertEqual(self.run_with({}), (False, ""))

    def test_nothing_there_yet_is_green(self):
        self.assertEqual(self.run_with({"checks.toml": "[checks]\n", "a/action.yml": None, "a/check.py": None, "a/test_a.py": None}), (False, ""))

    def test_the_list_and_the_folder_have_to_be_the_same(self):
        listing = GOOD["checks.toml"]
        self.all_red(
            {
                "a check that was deleted": ("a is gone", {"a/action.yml": None, "a/check.py": None, "a/test_a.py": None}),
                "a script that was deleted": ("a file gone: ['check.py']", {"a/check.py": None}),
                "a file in the check that nobody has named": ("a file new: ['more.py']", {"a/more.py": ""}),
                "no action.yml": ("it has no action.yml", {"a/action.yml": None}),
                "a test that was renamed": ("a test gone: ['test_a.T.test_a']; a test new: ['test_a.T.test_b']", {"a/test_a.py": TEST.replace("test_a", "test_b")}),
                "no tests": ("it has no tests", {"checks.toml": listing.replace('"test_a.T.test_a"', ""), "a/test_a.py": "import unittest\n"}),
                "a test stands in the list twice": ("names something twice", {"checks.toml": listing.replace('["test_a.T.test_a"', '["test_a.T.test_a", "test_a.T.test_a"')}),
                "a file stands in the list twice": ("names something twice", {"checks.toml": listing.replace('"check.py"', '"check.py", "check.py"')}),
                "a name with a line": ("is not the name of a folder", {"checks.toml": listing.replace("checks.a", 'checks."a/b"')}),
                "a list without the tests": ("must name its files and its tests", {"checks.toml": '[checks.a]\nfiles = ["action.yml"]\n'}),
                "a folder that nobody has named": ("b is something that nobody has named", {"b/action.yml": ACTION}),
                "compiled files, which Python takes in place of the source": ("__pycache__ is something that nobody has named", {"__pycache__/tests.cpython-312.pyc": ""}),
                "compiled files in a check": ("__pycache__ is a folder that nobody has named", {"a/__pycache__/check.cpython-312.pyc": ""}),
                "a hidden folder": (".b is something that nobody has named", {".b/x": ""}),
                "a file that Python takes in place of its own": ("json.py is something that nobody has named", {"json.py": ""}),
                "an action next to the checks": ("action.yml is something that nobody has named", {"action.yml": ACTION}),
                "an action among the workflows": (".github/actions is something that nobody has named", {".github/actions/b/action.yml": ACTION}),
                "another setting for actionlint": (".github/actionlint.yml is something that nobody has named", {".github/actionlint.yml": ""}),
            }
        )

    def test_a_link_is_red(self):
        for name in ("a/check.py", "README.md", "__pycache__", ".github/workflows/tests.yml"):
            with self.subTest(name=name):
                red, said = self.run_with({}, link=name)
                self.assertTrue(red)
                self.assertIn(f"{name.removeprefix('a/')} is a link", said)

    def test_a_test_counts_only_if_it_ran_and_passed(self):
        self.all_red(
            {
                "it does not pass": ("test_a.T.test_a\nTraceback", {"a/test_a.py": TEST.replace("True)", "False)")}),
                "it was left out": ("left out", {"a/test_a.py": TEST.replace("    def", "    @unittest.skip('later')\n    def")}),
                "it is expected to fail": ("expected to fail", {"a/test_a.py": TEST.replace("    def", "    @unittest.expectedFailure\n    def").replace("True)", "False)")}),
                "it was expected to fail": ("expected to fail", {"a/test_a.py": TEST.replace("    def", "    @unittest.expectedFailure\n    def")}),
                "there are two with one name": ("two tests have the same name", {"a/test_a.py": TEST + "    def test_a(self):\n        pass\n"}),
                "somebody takes it away": ("a test that ran gone", {"a/test_a.py": TEST + "def load_tests(loader, tests, pattern):\n    return unittest.TestSuite()\n"}),
                "it ends the program": ("do not pass", {"a/test_a.py": TEST.replace("self.assertTrue(True)", "__import__('os')._exit(0)")}),
                "it cannot be read": ("cannot be read", {"a/test_a.py": "def"}),
            }
        )

    def test_an_action_has_only_the_forms_that_are_allowed(self):
        self.all_red(
            {
                "no steps": ("not an action with steps", {"a/action.yml": "name: a\n"}),
                "docker": ("not an action with steps", {"a/action.yml": "runs:\n  using: docker\n  image: docker://alpine:latest\n"}),
                "node": ("not an action with steps", {"a/action.yml": ACTION.replace("composite", "node24")}),
                "one more name": ("not an action with steps", {"a/action.yml": ACTION + "more: 1\n"}),
                "one more name in runs": ("not an action with steps", {"a/action.yml": ACTION.replace("composite\n", "composite\n  main: a.js\n")}),
                "composite and no steps": ("not an action with steps", {"a/action.yml": "runs:\n  using: composite\n"}),
                "a name twice": ("a form that is not allowed", {"a/action.yml": ACTION + "name: A\n"}),
                "a name twice in a step": ("a form that is not allowed", {"a/action.yml": ACTION.replace("shell: bash", "run: echo")}),
                "a value in quotes": ("a form that is not allowed", {"a/action.yml": ACTION.replace("name: A", 'name: "A"')}),
                "a list on one line": ("a form that is not allowed", {"a/action.yml": ACTION.replace("shell: bash", "env: {A: b}")}),
                "a value that is put together": ("a form that is not allowed", {"a/action.yml": ACTION.replace("name: A", "name: &a A")}),
                "Uses": ("a step with a name that is not allowed", {"a/action.yml": ACTION.replace(USES, "Uses: actions/checkout@v7")}),
                "its script is not called": ("has to run one script", {"a/action.yml": ACTION.replace(RUN, "run: echo good")}),
                "it only says the name of its script": ("has to run one script", {"a/action.yml": ACTION.replace("python3 -I", "echo")}),
                "whatever the script says, it is green": ("has to run one script", {"a/action.yml": ACTION.replace(RUN, f"{RUN} || true")}),
                "one more command in front": ("has to run one script", {"a/action.yml": ACTION.replace(RUN, f"run: |\n        exit 0\n        {RUN[5:]}")}),
                "one more step that runs something": ("has to run one script", {"a/action.yml": f"{ACTION}    - {RUN}\n      shell: bash\n"}),
                "Python looks into the folder of the caller": ("has to run one script", {"a/action.yml": ACTION.replace("python3 -I", "python3")}),
                "a script that is not there": ("has to run one script", {"a/action.yml": ACTION.replace("check.py", "other.py")}),
                "only its tests are run": ("has to run one script", {"a/action.yml": ACTION.replace("check.py", "test_a.py")}),
                "a step that is left out": ("a step with a name that is not allowed", {"a/action.yml": ACTION + "      if: false\n"}),
                "a step with a PATH of its own": ("a step with a name that is not allowed", {"a/action.yml": ACTION + "      env:\n        PATH: here\n"}),
                "a step that does both": ("a step with a name that is not allowed", {"a/action.yml": f"{ACTION}      {USES}\n"}),
                "a shell that goes on after a mistake": ("a shell that is not bash", {"a/action.yml": ACTION.replace("shell: bash", "shell: sh")}),
                "a step that may fail": ("a step with a name that is not allowed", {"a/action.yml": ACTION + "      continue-on-error: true\n"}),
            }
        )

    def test_uses_has_one_form_everywhere(self):
        for file, text in {"a/action.yml": ACTION, ".github/workflows/tests.yml": WORKFLOW}.items():
            for form in (
                "uses: actions/checkout@v7",
                "uses: actions/checkout@0123456",
                f"uses: actions/checkout@{COMMIT}0",
                "uses: ./other",
                f"uses: ./other@{COMMIT}",
                f"uses: docker://alpine@{COMMIT}",
                f"uses: actions/../checkout@{COMMIT}",
                f"uses: ${{{{ inputs.x }}}}/a@{COMMIT}",
                f'uses: "actions/checkout@{COMMIT}"',
                f'"uses": actions/checkout@{COMMIT}',
                '"\\x75ses": actions/checkout@v7',
                "uses : actions/checkout@v7",
                "uses:\tactions/checkout@v7",
                " uses: actions/checkout@v7",
                "!!str uses: actions/checkout@v7",
                "&a uses: actions/checkout@v7",
                "{uses: actions/checkout@v7}",
                "[uses: actions/checkout@v7]",
                f"{USES}\n{' ' * text.index('- ' + USES)}  uses: actions/checkout@v7",
                "uses:\n          actions/checkout@v7",
            ):
                with self.subTest(file=file, form=form):
                    red, said = self.run_with({file: text.replace(USES, form)})
                    self.assertTrue(red)
                    self.assertRegex(said, "without a full commit|that is not allowed")

    def test_a_workflow_has_to_be_there_and_right(self):
        self.all_red(
            {
                "there is none": ("no workflow runs this", {".github/workflows/tests.yml": None}),
                "GitHub does not understand it": ("a workflow is not right", {".github/workflows/tests.yml": WORKFLOW.replace("runs-on", "runs-in")}),
            }
        )

    def test_a_file_that_lies_here_is_never_run(self):
        with tempfile.TemporaryDirectory() as place:
            shutil.copy(tests.__file__, place)
            Path(place, "json.py").write_text("print('taken')\n")
            done = subprocess.run([sys.executable, "-I", "-B", Path(place, "tests.py")], capture_output=True, text=True, check=False)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (1, "", "checks.toml is missing or a link\n"))

    def test_another_actionlint_is_not_taken(self):
        tests.actionlint.cache_clear()
        self.addCleanup(tests.actionlint.cache_clear)
        with mock.patch.object(tests.urllib.request, "urlopen", return_value=contextlib.nullcontext(io.BytesIO(b"another program"))):
            red, said = self.run_with({})
        self.assertTrue(red)
        self.assertIn("actionlint: it does not have its checksum", said)


CALLER = (Path(__file__).resolve().parent / "gates" / "caller.yml").read_text().replace("MACHINE", "ubuntu-24.04").replace("COMMIT", "a1b2c3d4e5" * 4)
PROTECTED = "# These files decide whether a check is green.\nfiles = [\".github/workflows/gates.yml\"]\n"
LOCK = "# This file is machine-generated by `gh actions-lock`.\nversion: 'v0.0.3'\n"
NL = "\n"


class TheSharedRepositoryTakesItsOwnCaller(unittest.TestCase):
    """The shared repository adopts its own caller, its protected list and its lock of the actions."""

    run_with = ARedOne.run_with

    def adopted(self, changed=None):
        return {".github/workflows/gates.yml": CALLER, ".github/protected.toml": PROTECTED, ".github/workflows/actions.lock": LOCK, **(changed or {})}

    def test_the_caller_with_the_list_and_the_lock_is_green(self):
        self.assertIn("branches: [main]", CALLER)
        self.assertIn("types: [opened, synchronize, reopened, edited]", CALLER)
        self.assertEqual(self.run_with(self.adopted()), (False, ""))

    def test_the_list_and_the_lock_alone_are_green(self):
        self.assertEqual(self.run_with({".github/protected.toml": PROTECTED, ".github/workflows/actions.lock": LOCK}), (False, ""))

    def test_the_caller_in_blocks_is_green_too(self):
        blocks = CALLER.replace("branches: [main]", "branches:" + NL + "      - main").replace(
            "types: [opened, synchronize, reopened, edited]",
            "types:" + NL + "      - opened" + NL + "      - synchronize" + NL + "      - reopened" + NL + "      - edited")
        self.assertEqual(self.run_with(self.adopted({".github/workflows/gates.yml": blocks})), (False, ""))

    def test_another_file_under_github_is_still_red(self):
        for name in (".github/protected.yml", ".github/protected.toml.bak", ".github/workflows/actions.lock.txt",
                     ".github/workflows/Actions.lock", ".github/actions.lock", ".github/other.toml"):
            with self.subTest(name=name):
                red, said = self.run_with(self.adopted({name: ""}))
                self.assertTrue(red)
                self.assertIn(f"{name} is something that nobody has named", said)

    def test_a_list_or_a_lock_that_is_no_ordinary_file_is_red(self):
        for name in (".github/protected.toml", ".github/workflows/actions.lock"):
            with self.subTest(name=name, kind="link"):
                red, said = self.run_with(self.adopted(), link=name)
                self.assertTrue(red)
                self.assertIn(f"{name} is a link", said)
            with self.subTest(name=name, kind="folder"):
                red, said = self.run_with(self.adopted({name: None, f"{name}/inside": ""}))
                self.assertTrue(red)
                self.assertIn(f"{name} is something that nobody has named", said)
            with self.subTest(name=name, kind="executable"):
                with tempfile.TemporaryDirectory() as place:
                    root, said = Path(place), io.StringIO()
                    for file, text in {**GOOD, **self.adopted()}.items():
                        (root / file).parent.mkdir(parents=True, exist_ok=True)
                        (root / file).write_text(text)
                    (root / name).chmod(0o755)
                    with mock.patch.object(tests, "ROOT", root), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said):
                        red = tests.main()
                self.assertTrue(red)
                self.assertIn(f"{name} is something that nobody has named", said.getvalue())

    def changed_caller(self, form):
        """The caller with the line of the same key replaced by form, or with form added under pull_request."""
        key = form.partition(":")[0]
        lines = CALLER.split(NL)
        if key in ("branches", "types"):
            index = next(i for i, line in enumerate(lines) if line.strip().startswith(key + ": ["))
            lines[index] = " " * (len(lines[index]) - len(lines[index].lstrip(" "))) + form
        else:
            lines.insert(7, "    " + form)
        return NL.join(lines)

    def test_only_the_two_lists_of_the_caller_may_stand_on_one_line(self):
        for form in (
            "branches: [main, develop]", "branches: [develop]", "branches: [ main ]", "branches: [main,]", "branches: []",
            "branches: [[main]]", "branches: [main", "branches: main]", "branches: ['main']", 'branches: ["main"]',
            "Branches: [main]", "branches:  [main]",
            "types: [opened, synchronize, reopened]", "types: [edited, reopened, synchronize, opened]",
            "types: [opened, synchronize, reopened, edited, closed]", "types: [opened, opened, reopened, edited]",
            "paths: [main]", "paths: [src/**]", "branches-ignore: [main]",
        ):
            with self.subTest(form=form):
                red, said = self.run_with(self.adopted({".github/workflows/gates.yml": self.changed_caller(form)}))
                self.assertTrue(red, form)
                self.assertIn("a form that is not allowed", said)

    def test_a_list_on_one_line_twice_is_red(self):
        twice = CALLER.replace("    branches: [main]", "    branches: [main]" + NL + "    branches: [main]")
        red, said = self.run_with(self.adopted({".github/workflows/gates.yml": twice}))
        self.assertTrue(red)
        self.assertIn("a form that is not allowed", said)

    def test_a_filter_for_paths_beside_the_list_is_read_and_not_hidden(self):
        filtered = CALLER.replace("    branches: [main]", "    branches: [main]" + NL + "    paths:" + NL + "      - src/**")
        workflow = tests.read_yaml(filtered)
        self.assertEqual(workflow["on"]["pull_request"]["paths"], ["src/**"])
        self.assertEqual(workflow["on"]["pull_request"]["branches"], ["main"])


if __name__ == "__main__":
    unittest.main()
