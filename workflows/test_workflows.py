"""Is workflows.py red when it should be, and only then?"""

import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
import workflows

HERE = Path(__file__).resolve().parent
ENVIRONMENT = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
CHECKOUT = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
GOOD = f"name: Tests\non:\n  pull_request:\npermissions:\n  contents: read\njobs:\n  tests:\n    name: Tests\n    runs-on: ubuntu-24.04\n    permissions:\n      contents: read\n    steps:\n      - uses: {CHECKOUT}\n        with:\n          persist-credentials: false\n      - run: python3 -I -B tests.py\n"
INJECT = GOOD.replace("python3 -I -B tests.py", 'echo "${{ github.event.pull_request.title }}"')
UNTIL = "2027-02-01"


class TheCheck(unittest.TestCase):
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
        done = subprocess.run([sys.executable, "-I", "-B", HERE / "workflows.py", *words], cwd=self.repo, env=ENVIRONMENT | {"WORKFLOWS_PUBLIC": "public"} | environment, capture_output=True, text=True, check=False)
        self.assertNotIn("Traceback", done.stderr)
        return done.returncode, done.stdout + done.stderr

    def red(self, word, files, **environment):
        self.commit(files)
        code, said = self.run_check("HEAD^1", "HEAD", **environment)
        self.assertTrue(code, said)
        self.assertIn(word, said)
        return said

    def green(self, files=None, **environment):
        if files:
            self.commit(files)
        code, said = self.run_check("HEAD^1", "HEAD", **environment)
        self.assertEqual(code, 0, said)
        return said

    def test_a_good_workflow_is_green(self):
        self.assertIn("Looked at 1 workflow files", self.green())

    def test_an_action_by_its_tag(self):
        self.red("without a full commit", {".github/workflows/tests.yml": GOOD.replace(CHECKOUT, "actions/checkout@v7")})

    def test_an_action_whose_own_steps_call_another_by_its_tag(self):
        with mock.patch.object(workflows, "remote_text", return_value="name: Nested\nruns:\n  using: composite\n  steps:\n    - uses: actions/checkout@v7\n"):
            os.chdir(self.repo)
            with self.assertRaises(workflows.Bad) as caught:
                workflows.check_uses(Path("."), CHECKOUT, set())
            self.assertIn("without a full commit", str(caught.exception))

    def test_a_workflow_without_permissions(self):
        self.red("without permissions", {".github/workflows/tests.yml": GOOD.replace("permissions:\n  contents: read\njobs:", "jobs:")})

    def test_a_workflow_that_may_write_without_a_word_why(self):
        self.red("without a word why", {".github/workflows/tests.yml": GOOD.replace("contents: read", "contents: write")})

    def test_a_title_of_a_pull_request_inside_of_a_script(self):
        self.red("template-injection", {".github/workflows/tests.yml": INJECT})

    def test_a_public_repository_with_self_hosted(self):
        self.red("machine of our own", {".github/workflows/tests.yml": GOOD.replace("ubuntu-24.04", "self-hosted")})

    def test_visibility_comes_from_the_event_payload(self):
        self.commit({".github/workflows/tests.yml": GOOD.replace("ubuntu-24.04", "self-hosted")})
        event = self.repo / "event.json"
        event.write_text(json.dumps({"repository": {"private": True, "visibility": "private"}}))
        self.green(GITHUB_EVENT_PATH=str(event), GITHUB_ACTIONS="true")
        code, said = self.run_check("HEAD^1", "HEAD", GITHUB_ACTIONS="true")
        self.assertTrue(code, said)
        self.assertIn("machine of our own", said)

    def test_a_matrix_of_github_hosted_machines_is_green(self):
        matrix = GOOD.replace("    runs-on: ubuntu-24.04\n", "    runs-on: ${{ matrix.machine }}\n    strategy:\n      matrix:\n        machine:\n          - ubuntu-24.04\n          - ubuntu-26.04\n")
        self.green({".github/workflows/tests.yml": matrix, ".github/actionlint.yaml": "self-hosted-runner:\n  labels:\n    - ubuntu-26.04\npaths:\n  ignore:\n    - '**'\n"})

    def test_a_workflow_with_pull_request_target(self):
        self.red("pull_request_target", {".github/workflows/tests.yml": GOOD.replace("pull_request:", "pull_request_target:")})

    def test_two_jobs_in_two_workflows_with_the_same_name(self):
        self.red("same name", {".github/workflows/other.yml": GOOD.replace("name: Tests\non:", "name: Other\non:")})

    def test_a_workflow_that_cannot_be_read(self):
        self.red("cannot be read", {".github/workflows/tests.yml": "jobs: [\n"})

    def test_duplicate_yaml_keys_are_red(self):
        self.red("duplicat", {".github/workflows/tests.yml": GOOD.replace("    runs-on: ubuntu-24.04\n", "    runs-on: ubuntu-24.04\n    runs-on: ubuntu-22.04\n")})

    def test_continue_on_error_on_a_job(self):
        self.red("continue-on-error", {".github/workflows/tests.yml": GOOD.replace("runs-on: ubuntu-24.04\n", "runs-on: ubuntu-24.04\n    continue-on-error: true\n")})

    def test_continue_on_error_with_an_expression_is_red(self):
        self.red("continue-on-error", {".github/workflows/tests.yml": GOOD.replace("runs-on: ubuntu-24.04\n", "runs-on: ubuntu-24.04\n    continue-on-error: ${{ true }}\n")})

    def test_a_uses_that_is_not_a_string_is_red(self):
        self.red("string", {".github/workflows/tests.yml": GOOD.replace(f"uses: {CHECKOUT}", "uses:\n          - actions/checkout@v7")})

    def test_a_local_reusable_workflow_is_not_unreadable(self):
        caller = GOOD.replace(f"      - uses: {CHECKOUT}\n        with:\n          persist-credentials: false\n      - run: python3 -I -B tests.py\n", "      - uses: ./.github/workflows/part.yml\n")
        part = "name: Part\non:\n  workflow_call:\npermissions:\n  contents: read\njobs:\n  part:\n    runs-on: ubuntu-24.04\n    permissions:\n      contents: read\n    steps:\n      - run: echo hi\n"
        self.green({".github/workflows/tests.yml": caller, ".github/workflows/part.yml": part})

    def test_a_relative_uses_in_a_remote_action_stays_in_that_repository(self):
        remote = {("owner", "repo", "a" * 40, "action.yml"): "name: R\nruns:\n  using: composite\n  steps:\n    - uses: ./inside\n", ("owner", "repo", "a" * 40, "inside/action.yml"): "name: I\nruns:\n  using: composite\n  steps:\n    - run: echo hi\n      shell: bash\n"}
        with mock.patch.object(workflows, "remote_text", side_effect=lambda owner, repo, commit, name: remote.get((owner, repo, commit, name))):
            os.chdir(self.repo)
            workflows.check_uses(Path("."), "owner/repo@" + "a" * 40, set())

    def test_actionlint_with_another_checksum_does_not_start(self):
        self.bad_sum("actionlint")

    def test_zizmor_with_another_checksum_does_not_start(self):
        self.bad_sum("zizmor")

    def bad_sum(self, name):
        workflows.tool.cache_clear()
        self.addCleanup(workflows.tool.cache_clear)
        version, packed, url, _, inner = workflows.TOOLS[name]
        with mock.patch.dict(workflows.TOOLS, {name: (version, packed, url, "0" * 64, inner)}):
            with self.assertRaises(workflows.Bad) as caught:
                workflows.tool(name)
        self.assertIn("checksum", str(caught.exception))

    def test_zizmor_inline_ignores_do_not_hide_a_finding(self):
        hidden = INJECT.replace('echo "${{ github.event.pull_request.title }}"', 'echo "${{ github.event.pull_request.title }}" # zizmor: ignore[template-injection]')
        self.red("template-injection", {".github/workflows/tests.yml": hidden, ".github/zizmor.yml": "rules:\n  template-injection:\n    disable: true\n"})

    def test_a_broken_lock_is_red(self):
        self.red("lock", {".github/workflows/actions.lock": "this is not a lock\n"})

    def test_a_lock_keeps_zizmor_from_calling_a_locked_tag_unpinned(self):
        self.commit({".github/workflows/tests.yml": GOOD.replace(CHECKOUT, "actions/checkout@v4")})
        done = subprocess.run([str(workflows.tool("actions-lock")[0])], cwd=self.repo, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.git("add", "--all")
        self.git("commit", "-q", "-m", "lock")
        said = self.green()
        self.assertNotIn("unpinned-uses", said)

    def test_an_expired_exception_is_red(self):
        self.red("expired", {".github/workflow-exceptions.toml": '[[finding]]\nid = "x"\nreason = "old"\nuntil = "2020-01-01"\n'})

    def test_a_stale_exception_is_red(self):
        self.red("stale", {".github/workflow-exceptions.toml": '[[finding]]\nid = "x"\nreason = "later"\nuntil = "2099-01-01"\n'})

    def test_a_first_exception_can_be_added_for_a_finding_of_the_base(self):
        self.commit({".github/workflows/tests.yml": INJECT})
        _, said = self.run_check("HEAD^1", "HEAD")
        findings = [line for line in said.splitlines() if line.startswith(("zizmor:", "actionlint:"))]
        self.green({".github/workflow-exceptions.toml": "".join(f"[[finding]]\nid = {json.dumps(finding)}\nreason = \"already there\"\nuntil = \"{UNTIL}\"\n" for finding in findings)})

    def test_an_exception_that_the_base_does_not_have_excuses_nothing(self):
        listing = f'[[finding]]\nid = "zizmor:.github/workflows/tests.yml:template-injection:code injection via template expansion"\nreason = "later"\nuntil = "{UNTIL}"\n'
        self.red("template-injection", {".github/workflows/tests.yml": INJECT, ".github/workflow-exceptions.toml": listing})

    def test_one_exception_cannot_excuse_a_second_occurrence(self):
        self.commit({".github/workflows/tests.yml": INJECT})
        finding = next(line for line in self.run_check("HEAD^1", "HEAD")[1].splitlines() if "template-injection" in line)
        other = INJECT.replace("name: Tests\non:", "name: Other\non:").replace("    name: Tests\n", "    name: Other\n")
        self.red("template-injection", {".github/workflows/other.yml": other, ".github/workflow-exceptions.toml": f"[[finding]]\nid = {json.dumps(finding)}\nreason = \"one\"\nuntil = \"{UNTIL}\"\n"})

    def test_a_required_job_that_is_skipped_by_paths(self):
        filtered = GOOD.replace("  pull_request:\n", "  pull_request:\n    paths:\n      - src/**\n")
        self.commit({".github/workflows/tests.yml": filtered, ".github/required-jobs.toml": 'jobs = ["Tests"]\n'})
        self.red("skipped", {".github/required-jobs.toml": 'jobs = ["Tests"]\n'})

    def shared(self):
        self.commit({"checks.toml": '[checks.gone]\nfiles = ["action.yml"]\ntests = ["test_a.T.test_a"]\n', "tests.py": "print(1)\n", "test_tests.py": "print(1)\n", "gone/action.yml": "name: Gone\n"})

    def test_this_shared_repository_cannot_lose_a_check_unnoticed(self):
        self.shared()
        self.red("gone", {"checks.toml": "[checks]\n", "gone/action.yml": None})

    def test_deleting_checks_toml_or_tests_py_is_red(self):
        self.commit({"checks.toml": "[checks]\n", "tests.py": "print(1)\n", "test_tests.py": "print(1)\n"})
        self.red("gone", {"checks.toml": None})
        self.commit({"checks.toml": "[checks]\n"})
        self.red("gone", {"tests.py": None})

    def test_a_test_name_removed_from_a_check_is_red(self):
        self.shared()
        self.red("a test of gone is gone", {"checks.toml": '[checks.gone]\nfiles = ["action.yml"]\ntests = []\n'})

    def test_this_shared_repository_cannot_change_tests_py_unnoticed(self):
        self.commit({"checks.toml": "[checks]\n", "tests.py": "print(1)\n", "test_tests.py": "print(1)\n"})
        self.red("tests.py changed", {"tests.py": "print(2)\n"})
        self.green({"tests.py": "print(2)\n", ".github/shared-change.toml": 'tests_py = "the owner asked for this change"\n'})
