"""Is workflows.py red when it should be, and only then? Every test makes a real repository."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import workflows

HERE = Path(__file__).resolve().parent
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
CHECKOUT = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
GOOD = f"""name: Tests
on:
  pull_request:
permissions:
  contents: read
jobs:
  tests:
    name: Tests
    runs-on: ubuntu-24.04
    permissions:
      contents: read
    steps:
      - uses: {CHECKOUT}
        with:
          persist-credentials: false
      - run: python3 -I -B tests.py
"""


class Repository(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name, "repo")
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit({".github/workflows/tests.yml": GOOD, "README.md": "ok\n"})
        self.commit({"README.md": "ok\n\n"})

    def git(self, *words):
        return subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        for name, content in files.items():
            file = self.repo / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.unlink(missing_ok=True)
            if content is not None:
                file.write_text(content)
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def run_check(self, *words, **environment):
        env = ENVIRONMENT | {"WORKFLOWS_PUBLIC": "public"} | environment
        done = subprocess.run([sys.executable, "-I", "-B", HERE / "workflows.py", *words], cwd=self.repo, env=env, capture_output=True, text=True, check=False)
        self.assertNotIn("Traceback", done.stderr)
        return done.returncode, done.stdout + done.stderr

    def red(self, word, files, **environment):
        self.commit(files)
        code, said = self.run_check("HEAD^1", "HEAD", **environment)
        self.assertTrue(code, said)
        self.assertIn(word, said)
        return said


class TheCheck(Repository):
    def test_a_good_workflow_is_green(self):
        code, said = self.run_check("HEAD^1", "HEAD")
        self.assertEqual(code, 0, said)
        self.assertIn("Looked at 1 workflow files", said)
        self.assertIn("actionlint 1.7.12", said)

    def test_an_action_by_its_tag(self):
        self.red("without a full commit", {".github/workflows/tests.yml": GOOD.replace(CHECKOUT, "actions/checkout@v7")})

    def test_an_action_whose_own_steps_call_another_by_its_tag(self):
        nested = """name: Nested
description: calls another action
runs:
  using: composite
  steps:
    - uses: actions/checkout@v7
"""
        with mock.patch.object(workflows, "remote_action", return_value=nested):
            self.commit({".github/workflows/tests.yml": GOOD})
            os.chdir(self.repo)
            with self.assertRaises(workflows.Bad) as caught:
                workflows.check_uses(Path("."), CHECKOUT, set())
            self.assertIn("without a full commit", str(caught.exception))

    def test_a_workflow_without_permissions(self):
        bare = GOOD.replace("permissions:\n  contents: read\njobs:", "jobs:")
        self.red("without permissions", {".github/workflows/tests.yml": bare})

    def test_a_workflow_that_may_write_without_a_word_why(self):
        written = GOOD.replace("contents: read", "contents: write")
        self.red("without a word why", {".github/workflows/tests.yml": written})

    def test_a_title_of_a_pull_request_inside_of_a_script(self):
        injected = GOOD.replace("python3 -I -B tests.py", 'echo "${{ github.event.pull_request.title }}"')
        self.red("template-injection", {".github/workflows/tests.yml": injected})

    def test_a_public_repository_with_self_hosted(self):
        hosted = GOOD.replace("ubuntu-24.04", "self-hosted")
        self.red("machine of our own", {".github/workflows/tests.yml": hosted})

    def test_a_matrix_of_github_hosted_machines_is_green(self):
        matrix = GOOD.replace(
            "    runs-on: ubuntu-24.04\n",
            "    runs-on: ${{ matrix.machine }}\n    strategy:\n      matrix:\n        machine:\n          - ubuntu-24.04\n          - ubuntu-26.04\n",
        )
        config = "self-hosted-runner:\n  labels:\n    - ubuntu-26.04\n"
        self.commit({".github/workflows/tests.yml": matrix, ".github/actionlint.yaml": config})
        code, said = self.run_check("HEAD^1", "HEAD")
        self.assertEqual(code, 0, said)

    def test_a_workflow_with_pull_request_target(self):
        target = GOOD.replace("pull_request:", "pull_request_target:")
        self.red("pull_request_target", {".github/workflows/tests.yml": target})

    def test_two_jobs_in_two_workflows_with_the_same_name(self):
        other = GOOD.replace("name: Tests\non:", "name: Other\non:")
        self.red("same name", {".github/workflows/other.yml": other})

    def test_a_workflow_that_cannot_be_read(self):
        self.red("cannot be read", {".github/workflows/tests.yml": "jobs: [\n"})

    def test_continue_on_error_on_a_job(self):
        soft = GOOD.replace("runs-on: ubuntu-24.04\n", "runs-on: ubuntu-24.04\n    continue-on-error: true\n")
        self.red("continue-on-error", {".github/workflows/tests.yml": soft})

    def test_actionlint_with_another_checksum_does_not_start(self):
        workflows.tool.cache_clear()
        self.addCleanup(workflows.tool.cache_clear)
        archives = dict(workflows.TOOLS["actionlint"][2])
        url, _, inner = archives[("Linux", os.uname().machine)]
        archives[("Linux", os.uname().machine)] = (url, "0" * 64, inner)
        with mock.patch.dict(workflows.TOOLS, {"actionlint": ("1.7.12", True, archives)}):
            with self.assertRaises(workflows.Bad) as caught:
                workflows.tool("actionlint")
        self.assertIn("checksum", str(caught.exception))

    def test_zizmor_with_another_checksum_does_not_start(self):
        workflows.tool.cache_clear()
        self.addCleanup(workflows.tool.cache_clear)
        archives = dict(workflows.TOOLS["zizmor"][2])
        url, _, inner = archives[("Linux", os.uname().machine)]
        archives[("Linux", os.uname().machine)] = (url, "0" * 64, inner)
        with mock.patch.dict(workflows.TOOLS, {"zizmor": ("1.33.1", True, archives)}):
            with self.assertRaises(workflows.Bad) as caught:
                workflows.tool("zizmor")
        self.assertIn("checksum", str(caught.exception))

    def test_a_broken_lock_is_red(self):
        self.red("lock", {".github/workflows/actions.lock": "this is not a lock\n"})

    def test_an_expired_exception_is_red(self):
        listing = '[[finding]]\nid = "x"\nreason = "old"\nuntil = "2020-01-01"\n'
        self.red("expired", {".github/workflow-exceptions.toml": listing})

    def test_a_stale_exception_is_red(self):
        listing = '[[finding]]\nid = "x"\nreason = "later"\nuntil = "2099-01-01"\n'
        self.red("stale", {".github/workflow-exceptions.toml": listing})

    def test_an_exception_that_the_base_does_not_have_excuses_nothing(self):
        injected = GOOD.replace("python3 -I -B tests.py", 'echo "${{ github.event.pull_request.title }}"')
        self.commit({".github/workflows/tests.yml": injected})
        listing = '[[finding]]\nid = "zizmor:.github/workflows/tests.yml:template-injection:code injection via template expansion"\nreason = "later"\nuntil = "2027-02-01"\n'
        self.red("template-injection", {".github/workflow-exceptions.toml": listing})

    def test_a_required_job_that_is_skipped_by_paths(self):
        filtered = GOOD.replace("  pull_request:\n", "  pull_request:\n    paths:\n      - src/**\n")
        self.commit({".github/workflows/tests.yml": filtered, ".github/required-jobs.toml": 'jobs = ["Tests"]\n'})
        self.red("skipped", {".github/required-jobs.toml": 'jobs = ["Tests"]\n'})

    def test_this_shared_repository_cannot_lose_a_check_unnoticed(self):
        self.commit({
            "checks.toml": '[checks.gone]\nfiles = ["action.yml"]\ntests = ["test_a.T.test_a"]\n',
            "tests.py": "print(1)\n",
            "test_tests.py": "print(1)\n",
            "gone/action.yml": "name: Gone\n",
        })
        self.red("gone", {"checks.toml": "[checks]\n", "gone/action.yml": None})

    def test_this_shared_repository_cannot_change_tests_py_unnoticed(self):
        self.commit({"checks.toml": "[checks]\n", "tests.py": "print(1)\n", "test_tests.py": "print(1)\n"})
        self.red("tests.py changed", {"tests.py": "print(2)\n"})


if __name__ == "__main__":
    unittest.main()
