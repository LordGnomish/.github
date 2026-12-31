"""Is workflows.py red when it should be, and only then?

GitHub answers only so many questions in an hour, so almost all tests look at the lock without asking it.
"""

import contextlib, io, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
import workflows

HERE = Path(__file__).resolve().parent
ENVIRONMENT = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
CHECKOUT = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
LOCKED = {CHECKOUT: ("v7.0.1", CHECKOUT[-40:]), "actions/checkout@v4.2.2": ("v4.2.2", "11bd71901bbe5b1630ceea73d27597364c9af683")}
GOOD = (
    f"name: Tests\non:\n  pull_request:\npermissions:\n  contents: read\njobs:\n  tests:\n    name: Tests\n"
    f"    runs-on: ubuntu-24.04\n    permissions:\n      contents: read\n    steps:\n      - uses: {CHECKOUT}\n"
    "        with:\n          persist-credentials: false\n      - run: python3 -I -B tests.py\n"
)
def other(name):
    """Another workflow with a job of this name."""
    return GOOD.replace("name: Tests\non:", "name: Other\non:").replace("    name: Tests\n", f"    name: {name}\n")


INJECT = GOOD.replace("python3 -I -B tests.py", 'echo "${{ github.event.pull_request.title }}"')
UNTIL = "2027-02-01"
YML = ".github/workflows/tests.yml"
LOCK = ".github/workflows/actions.lock"


class TheCheck(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name, ".github", "repo"); self.repo.mkdir(parents=True)
        self.git("init", "-q", "-b", "main"); self.commit({YML: GOOD, "README.md": "ok\n"}); self.commit({"README.md": "ok\n\n"})

    def git(self, *words):
        return subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        for name, content in files.items():
            file = self.repo / name; file.parent.mkdir(parents=True, exist_ok=True); file.unlink(missing_ok=True)
            if content is not None: file.write_text(content)
        if LOCK not in files: self.lock()
        self.git("add", "--all"); self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def change(self, text):
        return {YML: text}

    def lock(self, locked=LOCKED):
        """Writes the file that `gh actions-lock` makes out of the workflows."""
        lines, everywhere = ["version: 'v0.0.3'", "workflows:"], set()
        for file in sorted(self.repo.glob(".github/workflows/*.yml")):
            used = sorted(name for name in locked if f"uses: {name}\n" in file.read_text()); everywhere |= set(used)
            lines += [f"    '.github/workflows/{file.name}':" + ("" if used else " []"), *(f"        - '{name}'" for name in used)]
        lines.append("dependencies:" + ("" if everywhere else " {}"))
        for name in sorted(everywhere):
            lines += [f"    '{name}':", f"        ref: '{locked[name][0]}'", f"        commit: 'sha1-{locked[name][1]}'", "        owner_id: 44036562", "        repo_id: 197814629"]
        (self.repo / LOCK).write_text("\n".join(lines) + "\n")

    def run_check(self, *words, asks_github=False, **environment):
        token = os.environ.get("GH_TOKEN", "") if asks_github else "invented"
        said, question = io.StringIO(), workflows.QUESTION if asks_github else "--verify-local"
        with mock.patch.dict(os.environ, ENVIRONMENT | {"WORKFLOWS_PUBLIC": "public", "GH_TOKEN": token} | environment, clear=True), \
             mock.patch.object(sys, "argv", ["workflows.py", *words]), mock.patch.object(workflows, "QUESTION", question), \
             contextlib.chdir(self.repo), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = workflows.main()
        return int(code), said.getvalue()

    def red(self, word, files, **environment):
        self.commit(files)
        code, said = self.run_check("HEAD^1", "HEAD", **environment)
        self.assertTrue(code and word in said, said)
        return said

    def green(self, files=None, **environment):
        if files: self.commit(files)
        code, said = self.run_check("HEAD^1", "HEAD", **environment)
        self.assertEqual(code, 0, said)
        return said

    def test_github_is_asked_and_a_lock_that_fits_is_green(self): self.green(asks_github=True)

    def test_github_is_asked_and_the_commit_of_another_version_is_red(self):
        self.commit(self.change(GOOD.replace(CHECKOUT, "actions/checkout@v4.2.2"))); self.green()
        self.lock(LOCKED | {"actions/checkout@v4.2.2": ("v4.2.2", CHECKOUT[-40:])})
        self.assertIn("the lock does not fit", self.red("lock", {LOCK: (self.repo / LOCK).read_text()}, asks_github=True))

    def test_when_github_does_not_answer_it_says_so(self):
        silent = [{"category": "repo-unavailable", "detail": "API rate limit already exceeded"}]
        self.assertIn("GitHub did not answer", self.answer(1, {"valid": False, "findings": silent}))

    def test_only_a_plain_yes_is_a_yes(self):
        for code, report in ((1, {"valid": True}), (3, {"valid": True}), (0, {"valid": "true"}), (0, {"valid": 1}), (0, {}), (0, []), (0, None),
                             (0, {"valid": False, "findings": "none"}), (1, {"valid": False, "findings": [None, {"category": "repo-unavailable"}]})):
            self.answer(code, report)

    def answer(self, code, report):
        """What the check says, and it has to be red, when the tool for the lock answers like this."""
        real = workflows.run
        done = subprocess.CompletedProcess([], code, json.dumps(report), "")
        with mock.patch.object(workflows, "run", lambda program, *words, **more: done if "--json" in words else real(program, *words, **more)):
            red, said = self.run_check("HEAD^1", "HEAD")
        self.assertTrue(red and "lock" in said, f"{code} {report}: {said}")
        return said

    def test_nothing_is_left_behind(self):
        with tempfile.TemporaryDirectory() as folder:
            self.commit({LOCK: None})
            done = subprocess.run([sys.executable, "-I", "-B", HERE / "workflows.py", "HEAD^1", "HEAD"], cwd=self.repo, env=os.environ | {"TMPDIR": folder}, capture_output=True, check=False)
            self.assertEqual((done.returncode, os.listdir(folder)), (1, []))

    def test_a_good_workflow_is_green(self): self.assertIn("Looked at 1 workflow files", self.green())

    def test_no_lock_is_red(self): self.red("gh actions-lock", {LOCK: None})

    def test_a_missing_token_is_red(self): self.assertIn("GH_TOKEN", self.run_check("HEAD^1", "HEAD", GH_TOKEN="", GITHUB_TOKEN="")[1])

    def test_a_workflow_without_permissions(self): self.red("without permissions", self.change(GOOD.replace("permissions:\n  contents: read\njobs:", "jobs:")))

    def test_write_in_a_flow_mapping_is_red(self):
        self.red("without a word why", self.change(GOOD.replace("permissions:\n  contents: read\njobs:", "permissions: {contents: write}\njobs:")))

    def test_quoted_write_is_red(self): self.red("without a word why", self.change(GOOD.replace("contents: read", 'contents: "write"', 1)))

    def test_write_with_an_empty_comment_is_red(self): self.red("without a word why", self.change(GOOD.replace("contents: read", "contents: write #", 1)))

    def test_write_all_is_red(self): self.red("without a word why", self.change(GOOD.replace("permissions:\n  contents: read\njobs:", "permissions: write-all\njobs:")))

    def test_a_decoy_write_reason_outside_permissions_is_red(self):
        decoy = GOOD.replace("permissions:\n  contents: read\njobs:", "permissions:\n  contents: write\njobs:")
        self.red("without a word why", self.change(decoy.replace("      - run: python3 -I -B tests.py\n", "      - run: |\n          contents: write # decoy reason here\n")))

    def test_a_title_of_a_pull_request_inside_of_a_script(self): self.red("template-injection", self.change(INJECT))

    def test_a_public_repository_with_self_hosted(self): self.red("runner", self.change(GOOD.replace("ubuntu-24.04", "self-hosted")))

    def test_ubuntu_home_is_red(self): self.red("runner", self.change(GOOD.replace("ubuntu-24.04", "ubuntu-home")))

    def test_self_hosted_via_matrix_include_is_red(self):
        runs = "    runs-on: ${{ matrix.machine }}\n    strategy:\n      matrix:\n        machine: [ubuntu-24.04]\n        include:\n          - machine: self-hosted\n"
        self.red("runner", self.change(GOOD.replace("    runs-on: ubuntu-24.04\n", runs)))

    def test_a_runner_expression_that_is_not_exactly_matrix_is_red(self):
        self.red("runner", self.change(GOOD.replace("    runs-on: ubuntu-24.04\n", "    runs-on: home-${{ matrix.m }}\n    strategy:\n      matrix:\n        m: [one]\n")))

    def test_a_private_repository_on_ubuntu_is_red(self): self.red("runner", {}, WORKFLOWS_PUBLIC="private")

    def test_a_private_list_with_self_hosted_and_linux_is_green(self):
        self.green(self.change(GOOD.replace("runs-on: ubuntu-24.04", "runs-on: [self-hosted, linux]")), WORKFLOWS_PUBLIC="private")

    def test_visibility_comes_from_the_event_payload(self):
        self.commit(self.change(GOOD.replace("ubuntu-24.04", "self-hosted")))
        event = self.repo / "event.json"; event.write_text(json.dumps({"repository": {"private": True, "visibility": "private"}}))
        self.green(GITHUB_EVENT_PATH=str(event), GITHUB_ACTIONS="true")
        self.assertIn("runner", self.run_check("HEAD^1", "HEAD", GITHUB_ACTIONS="true")[1])

    def test_a_matrix_of_github_hosted_machines_is_green(self):
        runs = "    runs-on: ${{ matrix.machine }}\n    strategy:\n      matrix:\n        machine:\n          - ubuntu-24.04\n          - ubuntu-26.04\n"
        self.green(self.change(GOOD.replace("    runs-on: ubuntu-24.04\n", runs)))

    def test_continue_on_error_on_a_job_is_red(self):
        self.red("continue-on-error", self.change(GOOD.replace("    runs-on: ubuntu-24.04\n", "    runs-on: ubuntu-24.04\n    continue-on-error: true\n")))

    def test_a_workflow_with_pull_request_target(self): self.red("pull_request_target", self.change(GOOD.replace("pull_request:", "pull_request_target:")))

    def test_two_jobs_in_two_workflows_with_the_same_name(self): self.red("same name", {".github/workflows/other.yml": GOOD.replace("name: Tests\non:", "name: Other\non:")})

    def test_a_matrix_name_is_substituted_before_the_duplicate_check(self):
        named = GOOD.replace("    name: Tests\n", "    name: ${{ matrix.n }}\n    strategy:\n      matrix:\n        n:\n          - Tests\n")
        self.red("same name", {YML: named, ".github/workflows/other.yml": GOOD.replace("name: Tests\non:", "name: Other\non:")})

    def test_which_names_can_be_the_same(self):
        arch, numbers = {"arch": ["arm64", "amd64"]}, [str(number) for number in range(40)]
        build, both = "Build (${{ matrix.arch }})", "${{ matrix.a }} ${{matrix.b}}"
        calls = {"uses": "$/.github/workflows/called.yml"}
        for name, matrix, more, second, right in (
                (build, arch, {}, "Build (amd64)", True), (build, arch, {}, "Build (riscv)", False), (build, arch, {}, "Build (amd64", False),
                (build, {"include": [{"arch": "arm64"}, {"arch": "amd64"}]}, {}, "Build (amd64)", True),
                (build, {"include": [{"arch": "arm64"}, {"arch": "amd64"}]}, {}, "Build (x)", False),
                *((build, {"arch": ["arm64"], "include": [{"arch": "amd64"}, {"more": 1}]}, {}, f"Build ({name})", right) for name, right in (("arm64", True), ("amd64", True), ("x", False))),
                (build, {"include": [{"arch": "arm64"}, {"more": 1}]}, {}, "Build (x)", True),  # from here on nobody knows the values, so any text is possible
                (build, {"arch": ["arm64"], "include": "${{ inputs.more }}"}, {}, "Build (x)", True),
                (build, {"arch": "${{ inputs.list }}"}, {}, "Build (x)", True), (build, "${{ inputs.all }}", {}, "Build (x)", True), (build, None, {}, "Build (x)", True),
                (both, {"a": ["x"], "b": [1.5, 2, True]}, {}, "x 1.5", True), (both, {"a": ["x"], "b": [1.5, 2, True]}, {}, "x true", True),
                (both, {"a": ["x"], "b": [1.5, 2, True]}, {}, "x True", False), (both, {"a": ["x", "y"], "b": ["1", "2"]}, {}, "y 1", True),
                (both, {"a": numbers[:25], "b": numbers}, {}, "0 x", False), (both, {"a": numbers[:26], "b": numbers}, {}, "0 x", True),  # 1000 and 1040
                (both, {"a": numbers[:26], "b": numbers}, {}, "0x", False),
                ("part ${{ inputs.part }}", None, {}, "part one", True), ("part ${{ inputs.part }}", None, {}, "part ", True), ("part ${{ inputs.part }}", None, {}, "whole", False),
                ("${{ inputs.any || '}}' }}", None, {}, "Tests", True), ("${{ 'it''s' }}x", None, {}, "Tests", False),
                ("${{ inputs.any }}", None, {}, "Tests", True), ("${{ inputs.any }}", None, {}, "", True),
                ("part ${{ inputs.a }}", None, {}, "${{ inputs.b }} end", True), ("part ${{ inputs.a }}!", None, {}, "${{ inputs.b }}?", False),
                ("reference", {"version": ["3.10"]}, {}, "reference (3.10)", True), ("reference", {"version": ["3.10"]}, {}, "reference", False),
                ("reference", "${{ inputs.all }}", {}, "reference (x)", True),
                ("one", {"version": ["3.10"]}, calls, "one (3.10) / part", True), ("one", {"version": ["3.10"]}, calls, "one / part", False),
                ("one", None, calls, "one / part", True), ("one", None, calls, "one", False), ("one", None, {}, "one", True)):
            with self.subTest(name=name, matrix=matrix, second=second):
                job = {"name": name} | more | ({} if matrix is None else {"strategy": matrix if isinstance(matrix, str) else {"matrix": matrix}})
                one, two = workflows.job_name("key", job)[1], workflows.job_name("key", {"name": second})[1]
                self.assertEqual((workflows.same_name(one, two), workflows.same_name(two, one)), (right, right))
        self.assertEqual(workflows.job_name("key", {}), ("key", (("key",),)))

    def test_every_pair_of_names_that_can_be_the_same_is_one_finding(self):
        arch = GOOD.replace("    name: Tests\n", "    name: Build (${{ matrix.arch }})\n    strategy:\n      matrix:\n        arch: [arm64, amd64]\n")
        self.green({YML: arch})
        self.assertIn("same name: Build (amd64) and Build (${{ matrix.arch }})", self.red("same name", {".github/workflows/other.yml": other("Build (amd64)")}))
        said = self.red("same name", {".github/workflows/third.yml": other("Build (amd64)")})
        self.assertEqual((said.count("same name: "), said.count("same name: Build (amd64) and Build (amd64)")), (3, 1))
        twice = GOOD + GOOD[GOOD.index("  tests:\n"):].replace("  tests:\n", "  more:\n")
        self.assertIn("workflows:.github/workflows/tests.yml:same-name:", self.red("same name", {YML: twice, ".github/workflows/other.yml": None, ".github/workflows/third.yml": None}))
        only_called = other("Tests").replace("on:\n  pull_request:\n", "on:\n  workflow_call:\n")  # its jobs have no name of their own
        self.green({YML: GOOD, ".github/workflows/other.yml": only_called})
        self.red("same name", {".github/workflows/other.yml": only_called.replace("  workflow_call:\n", "  workflow_call:\n  pull_request:\n")})

    def test_an_old_exception_does_not_cover_a_third_check_with_the_same_name(self):
        both, more = ".github/workflows/other.yml", "  more:\n" + GOOD[GOOD.index("    name: Tests\n"):]
        self.commit({both: other("Tests")})
        found = [line for line in self.run_check("HEAD^1", "HEAD")[1].splitlines() if "same-name" in line]
        self.assertEqual(len(found), 1)
        listing = f"[[finding]]\nid = {json.dumps(found[0])}\nreason = \"one\"\nuntil = \"{UNTIL}\"\n"
        self.green({".github/workflow-exceptions.toml": listing})
        base = self.git("rev-parse", "HEAD")
        for where, files in (("a new file", {".github/workflows/third.yml": other("Tests")}), ("the first file", {YML: GOOD + more}), ("the second file", {both: other("Tests") + more})):
            with self.subTest(where=where):
                self.red("same-name", files)
                self.git("reset", "-q", "--hard", base)
                self.git("clean", "-q", "-f", "-d")

    def test_runner_values_from_include(self):
        runs = ("    runs-on: ${{ matrix.runner }}\n    strategy:\n      matrix:\n        include:\n"
                "          - runner: ubuntu-24.04\n          - runner: ubuntu-24.04-arm\n")
        self.green({YML: GOOD.replace("    runs-on: ubuntu-24.04\n", runs)})
        self.red("runner", {YML: GOOD.replace("    runs-on: ubuntu-24.04\n", runs.replace("ubuntu-24.04-arm", "self-hosted"))})
        missing = runs.replace("          - runner: ubuntu-24.04-arm\n", "          - other: x\n")
        self.red("runner", {YML: GOOD.replace("    runs-on: ubuntu-24.04\n", missing)})
        expression = "    runs-on: ${{ matrix.runner }}\n    strategy:\n      matrix:\n        include: ${{ github.event }}\n"
        self.red("runner", {YML: GOOD.replace("    runs-on: ubuntu-24.04\n", expression)})
        self.red("runner", {YML: GOOD.replace("    runs-on: ubuntu-24.04\n", expression.replace("include:", "runner: [ubuntu-24.04]\n        include:"))})

    def test_a_workflow_that_cannot_be_read(self): self.red("cannot be read", self.change("jobs: [\n"))

    def test_duplicate_yaml_keys_are_red(self):
        self.red("duplicat", self.change(GOOD.replace("    runs-on: ubuntu-24.04\n", "    runs-on: ubuntu-24.04\n    runs-on: ubuntu-22.04\n")))

    def test_a_repository_inside_dot_github_with_workflows_action_is_green(self):
        action = "name: Local\ndescription: ok\nruns:\n  using: composite\n  steps:\n    - run: echo ok\n      shell: bash\n"
        self.green({"workflows/action.yml": action})

    def test_the_dollar_form_for_a_job_and_for_a_step_is_green(self):
        called = "name: Called\non:\n  workflow_call:\npermissions:\n  contents: read\njobs:\n  called:\n    name: Called\n"
        called += "    runs-on: ubuntu-24.04\n    steps:\n      - run: echo ok\n"
        action = "name: Local\ndescription: ok\nruns:\n  using: composite\n  steps:\n    - run: echo ok\n      shell: bash\n"
        caller = GOOD.replace("jobs:\n  tests:\n", "jobs:\n  call:\n    uses: $/.github/workflows/called.yml\n  tests:\n").replace(f"uses: {CHECKOUT}", "uses: $/local")
        self.green({YML: caller, ".github/workflows/called.yml": called, "local/action.yml": action})

    def test_a_missing_dollar_file_or_folder_and_the_dot_form_are_red(self):
        head = "jobs:\n  tests:\n"
        self.red("called workflow", self.change(GOOD.replace(head, "jobs:\n  call:\n    uses: $/.github/workflows/missing.yml\n  tests:\n")))
        self.red("same-repository action", self.change(GOOD.replace(f"uses: {CHECKOUT}", "uses: $/missing")))
        self.red("called workflow", self.change(GOOD.replace(head, "jobs:\n  call:\n    uses: ./.github/workflows/tests.yml\n  tests:\n")))
        self.red("same-repository action", self.change(GOOD.replace(f"uses: {CHECKOUT}", "uses: ./local")))

    def test_a_different_diagnostic_that_quotes_a_valid_dollar_path_stays_red(self):
        self.commit({"local/action.yml": "name: Local\nruns:\n  using: composite\n  steps:\n    - run: echo ok\n      shell: bash\n"})
        self.assertFalse(workflows.unknown_dollar(self.repo, "action", 'specifying action "$/local" is not allowed here'))
        self.assertFalse(workflows.unknown_dollar(self.repo, "workflow-call", 'reusable workflow call "$/.github/workflows/tests.yml" is deprecated'))

    def test_a_missing_or_dot_target_inside_a_composite_action_is_red(self):
        outer = "name: Outer\nruns:\n  using: composite\n  steps:\n    - uses: {}\n      shell: bash\n"
        self.red("same-repository action", {YML: GOOD.replace(f"uses: {CHECKOUT}", "uses: $/outer"), "outer/action.yml": outer.format("$/missing")})
        self.red("same-repository action", {"outer/action.yml": outer.format("./local")})

    def test_a_called_workflow_that_is_not_allowed_is_red(self):
        sha, head = "0" * 40, "jobs:\n  tests:\n    name: Tests\n    runs-on: ubuntu-24.04\n"
        for uses, public in ((f"somebody/else/.github/workflows/x.yml@{sha}", "public"), (f"LordGnomish/.github-x/.github/workflows/x.yml@{sha}", "public"),
                             (f"somebody/else/.github/workflows/x.yml@{sha}", "private")):
            body = GOOD.replace(head, f"jobs:\n  call:\n    uses: {uses}\n  tests:\n    name: Tests\n    runs-on: ubuntu-24.04\n")
            self.red("called workflow", self.change(body), WORKFLOWS_PUBLIC=public)

    def test_a_local_action_with_a_pull_request_title_in_a_script_is_red(self):
        action = "name: Local\nruns:\n  using: composite\n  steps:\n    - run: echo ${{ github.event.pull_request.title }}\n      shell: bash\n"
        self.red("template-injection", {YML: GOOD.replace(f"uses: {CHECKOUT}", "uses: $/local"), "local/action.yml": action})

    def test_actionlint_with_another_checksum_does_not_start(self): self.bad_sum("actionlint")

    def test_zizmor_with_another_checksum_does_not_start(self): self.bad_sum("zizmor")

    def bad_sum(self, name):
        workflows.tool.cache_clear(); self.addCleanup(workflows.tool.cache_clear)
        version, packed, url, _, inner = workflows.TOOLS[name]
        with mock.patch.dict(workflows.TOOLS, {name: (version, packed, url, "0" * 64, inner)}), self.assertRaises(workflows.Bad) as caught:
            workflows.tool(name)
        self.assertIn("checksum", str(caught.exception))

    def test_zizmor_inline_ignores_do_not_hide_a_finding(self):
        hidden = INJECT.replace('echo "${{ github.event.pull_request.title }}"', 'echo "${{ github.event.pull_request.title }}" # zizmor: ignore[template-injection]')
        self.red("template-injection", {YML: hidden, ".github/zizmor.yml": "rules:\n  template-injection:\n    disable: true\n"})

    def test_a_broken_lock_is_red(self): self.red("lock", {LOCK: "this is not a lock\n"})

    def test_a_lock_keeps_zizmor_from_calling_a_locked_tag_unpinned(self): self.assertNotIn("unpinned-uses", self.green(self.change(GOOD.replace(CHECKOUT, "actions/checkout@v4.2.2"))))

    def test_an_expired_exception_is_red(self): self.red("expired", {".github/workflow-exceptions.toml": '[[finding]]\nid = "x"\nreason = "old"\nuntil = "2020-01-01"\n'})

    def test_a_stale_exception_is_red(self): self.red("stale", {".github/workflow-exceptions.toml": '[[finding]]\nid = "x"\nreason = "later"\nuntil = "2099-01-01"\n'})

    def test_a_first_exception_can_be_added_for_a_finding_of_the_base(self):
        self.commit(self.change(INJECT))
        findings = [line for line in self.run_check("HEAD^1", "HEAD")[1].splitlines() if line.startswith(("zizmor:", "actionlint:"))]
        self.green({".github/workflow-exceptions.toml": "".join(f'[[finding]]\nid = {json.dumps(item)}\nreason = "already there"\nuntil = "{UNTIL}"\n' for item in findings)})

    def test_an_exception_that_the_base_does_not_have_excuses_nothing(self):
        listing = f'[[finding]]\nid = "zizmor:{YML}:template-injection:code injection via template expansion"\nreason = "later"\nuntil = "{UNTIL}"\n'
        self.red("template-injection", self.change(INJECT) | {".github/workflow-exceptions.toml": listing})

    def test_one_exception_cannot_excuse_a_second_occurrence(self):
        self.commit(self.change(INJECT))
        finding = next(line for line in self.run_check("HEAD^1", "HEAD")[1].splitlines() if "template-injection" in line)
        other = INJECT.replace("name: Tests\non:", "name: Other\non:").replace("    name: Tests\n", "    name: Other\n")
        listing = f"[[finding]]\nid = {json.dumps(finding)}\nreason = \"one\"\nuntil = \"{UNTIL}\"\n"
        self.red("template-injection", {".github/workflows/other.yml": other, ".github/workflow-exceptions.toml": listing})
