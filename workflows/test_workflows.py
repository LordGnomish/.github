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
LIST = ".github/workflow-exceptions.toml"
WORDS = {  # of shellcheck, without the full stop at their end
    "SC1017": r"Literal carriage return. Run script through tr -d '\r'",
    "SC1050": "Expected 'then'",
    "SC1071": "ShellCheck only supports sh/bash/dash/ksh/'busybox sh' scripts. Sorry!",
    "SC1072": "Expected 'then'. Fix any mentioned problems and try again",
    "SC1073": "Couldn't parse this if expression. Fix to allow more checks",
    "SC2005": "Useless echo? Instead of 'echo $(cmd)', just use 'cmd'",
    "SC2034": "unused appears unused. Verify use (or export if used externally)",
    "SC2086": "Double quote to prevent globbing and word splitting",
    "SC2148": "Tips depend on target shell and yours is unknown. Add a shebang or a 'shell' directive",
    "SC2154": "name is referenced but not assigned",
    "SC2164": "Use 'cd ... || exit' or 'cd ... || return' in case cd fails",
    "SC2221": "This pattern always overrides a later one",
    "SC2222": "This pattern never matches because of a previous pattern",
    "SC3010": "In POSIX sh, [[ ]] is undefined",
}


def step(script, shell="", text=GOOD):
    """The workflow with this script as its second step, and perhaps with a shell for it."""
    return text.replace("run: python3 -I -B tests.py", f"run: {json.dumps(script)}" + (f"\n        shell: {shell}" if shell else ""))


def action(*steps):
    """An action with these steps. Each one is a script and its shell."""
    lines = [f"    - run: {json.dumps(script)}\n      shell: {shell}\n" for script, shell in steps]
    return "name: Local\ndescription: ok\nruns:\n  using: composite\n  steps:\n" + "".join(lines)


def finding(file, *places, kind="SC2086", words=""):
    """What the check says when the same finding is at each of these places: all places stand below the first line."""
    line = f"{'workflows' if words else 'shellcheck'}:{file}:{kind}:{words or WORDS[kind]}"
    return [line, *(f"    {place}" for place in places), *[line] * (len(places) - 1)]


def in_step(*lines, kind="SC2086"):
    return finding(YML, *(f"job tests, step 2, line {line}" for line in lines), kind=kind)


def nobody(file, what, *places):
    return finding(file, *places, kind="shell", words=f"nobody can look at a {what}")


def entries(*items):
    """The list of exceptions with these findings."""
    return "".join(f'[[finding]]\nid = {json.dumps(item)}\nreason = "one"\nuntil = "{UNTIL}"\n' for item in items)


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
        arch, numbers = {"arch": ["arm64", "amd64"]}, [str(number) for number in range(16)]
        build, both, part = "Build (${{ matrix.arch }})", "${{ matrix.a }} ${{matrix.b}}", "part ${{ inputs.a }}"
        calls = {"uses": "$/.github/workflows/called.yml"}
        for name, matrix, more, second, right in (
                (build, arch, {}, "Build (amd64)", True), (build, arch, {}, "Build (riscv)", False), (build, arch, {}, "Build (amd64", False),
                (build, {"include": [{"arch": "arm64"}, {"more": 1}]}, {}, "Build ()", True), (build, {"include": [{"arch": "arm64"}, {"more": 1}]}, {}, "Build (x)", False),
                (build, {"arch": ["${{ inputs.one }}"]}, {}, "Build (x)", True), (build, {"arch": ["${{ inputs.one }}"]}, {}, "Build x", False),
                (build, {"arch": "${{ inputs.list }}"}, {}, "Build (x)", None), (build, "${{ inputs.all }}", {}, "Build (x)", None), (build, None, {}, "Build ()", True),
                (both, {"a": ["x"], "b": [1.5, 2, True]}, {}, "x 1.5", True), (both, {"a": ["x"], "b": [1.5, 2, True]}, {}, "x true", True),
                (both, {"a": ["x"], "b": [1.5, 2, True]}, {}, "x True", False), (both, {"a": ["x", "y"], "b": ["1", "2"]}, {}, "y 1", True),
                (both, {"a": numbers, "b": numbers}, {}, "15 15", True), (both, {"a": numbers, "b": [*numbers, "16"]}, {}, "15 15", None),  # 256 and 272
                (part, None, {}, "part one", True), (part, None, {}, "part ", True), (part, None, {}, "whole", False),
                ("${{ inputs.any || '}}' }}", None, {}, "Tests", True), ("${{ 'it''s' }}x", None, {}, "Tests", False),
                ("${{ inputs.any }}", None, {}, "Tests", True), ("${{ inputs.any }}", None, {}, "", True),
                (part, None, {}, "${{ inputs.b }} end", True), (part + "!", None, {}, "${{ inputs.b }}?", False),
                ("reference", {"version": ["3.10"]}, {}, "reference (3.10)", True), ("reference", {"version": ["3.10"]}, {}, "reference", False),
                ("one", {"version": ["3.10"]}, calls, "one (3.10) / part", True), ("one", {"version": ["3.10"]}, calls, "one / part", False),
                ("one", None, calls, "one / part", True), ("one", None, calls, "one", False), ("one", None, {}, "one", True)):
            with self.subTest(name=name, matrix=matrix, second=second):
                job = {"name": name} | more | ({} if matrix is None else {"strategy": matrix if isinstance(matrix, str) else {"matrix": matrix}})
                names, (other,) = workflows.names_of("key", job), workflows.names_of("key", {"name": second})
                can = None if names is None else [any(workflows.same_name(one, other) for one in names),
                                                  any(workflows.same_name(other, one) for one in names)]
                self.assertEqual(can, None if right is None else [right, right])

    def test_every_pair_of_names_that_can_be_the_same_is_one_finding(self):
        arch = GOOD.replace("    name: Tests\n", "    name: Build (${{ matrix.arch }})\n    strategy:\n      matrix:\n        arch: [arm64, amd64]\n")
        self.green({YML: arch})
        said = self.red("same name", {".github/workflows/other.yml": other("Build (amd64)")})
        self.assertIn('same name: Build (amd64) (.github/workflows/other.yml, job tests) and '
                      'Build (amd64) (.github/workflows/tests.yml, job tests, {"arch":"amd64"})', said)
        said = self.red("same name", {".github/workflows/third.yml": other("Build (amd64)")})
        self.assertEqual((said.count("same name: "), said.count("(.github/workflows/third.yml, job tests)")), (3, 2))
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

    def test_shellcheck_with_another_checksum_does_not_start(self): self.bad_sum("shellcheck")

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

    def in_shell(self, files, right=(), **environment):
        """After this change the check says exactly these lines about shell, and it is red when there is one."""
        self.commit(files)
        code, said = self.run_check("HEAD^1", "HEAD", **environment)
        self.assertEqual([line for line in said.splitlines() if line.startswith(("shellcheck:", "workflows:", "    "))], [*right], said)
        self.assertEqual(code, int(bool(right)), said)
        return said

    def test_a_finding_in_a_step_says_where_it_stands(self):
        self.in_shell({YML: step("echo good\necho $1")}, in_step(2))
        self.in_shell({YML: step("echo $1\necho $2")}, in_step(1, 2))
        self.in_shell({YML: step('echo "$(date)"')}, in_step(1, kind="SC2005"))  # for shellcheck it is only a matter of style
        self.in_shell({YML: step("if true")}, in_step(1, kind="SC1073") + in_step(1, kind="SC1050") + in_step(1, kind="SC1072"))
        block = "run: |\n          echo ${{ github.sha ||\n            github.sha }}\n          echo $1"
        self.in_shell({YML: GOOD.replace("run: python3 -I -B tests.py", block)}, in_step(3))
        # Here shellcheck names the line of the other pattern in its words.
        self.in_shell({YML: step("case $1 in\n  *) echo ;;\n  b) echo ;;\nesac")}, in_step(2, kind="SC2221") + in_step(3, kind="SC2222"))

    def test_files_come_first_then_workflows_then_actions(self):
        more = step("echo $1").replace("    steps:\n", "    steps:\n      - run: echo $1\n        shell: zsh {0}\n")
        both = action(("echo good", "bash"), ("echo good\necho $1", "bash"))
        self.in_shell({"z.sh": "#!/bin/sh\necho $1\n", YML: more, "local/action.yml": both}, finding("z.sh", "line 2")
                      + nobody(YML, "script for this shell: zsh {0}", "job tests, step 1")
                      + finding(YML, "job tests, step 3, line 1") + finding("local/action.yml", "step 2, line 2"))

    def test_every_step_is_read_in_its_own_shell(self):
        def named(everywhere, job=""):
            """The workflow with a shell for all of its jobs, and with one for its only job."""
            text = GOOD.replace("jobs:\n", f"defaults:\n  run:\n    shell: {everywhere}\njobs:\n") if everywhere else GOOD
            return text.replace("    steps:\n", f"    defaults:\n      run:\n        shell: {job}\n    steps:\n") if job else text

        def on(*machines):
            """The workflow on another machine, or with a matrix on several ones."""
            matrix = f"${{{{ matrix.one }}}}\n    strategy:\n      matrix:\n        one: {json.dumps(machines)}"
            return GOOD.replace("ubuntu-24.04", matrix if len(machines) > 1 else machines[0])

        only_bash, sh = "[[ -n $HOME ]]", in_step(1, kind="SC3010")
        not_allowed = finding(YML, kind="runner", words="a runner that is not allowed")
        second = step(only_bash, "sh", GOOD[GOOD.index("  tests:\n"):]).replace("  tests:\n    name: Tests\n", "  more:\n    name: More\n")
        for name, text, right in (
                ("nobody names one", step(only_bash), ()),
                ("the step names it", step(only_bash, "sh"), sh),
                ("with words behind it", step(only_bash, "sh -e {0}"), sh),
                ("the workflow names it", step(only_bash, text=named("sh")), sh),
                ("the job names it", step(only_bash, text=named("", "sh")), sh),
                ("the job counts more than the workflow", step(only_bash, text=named("bash", "sh")), sh),
                ("and also the other way round", step(only_bash, text=named("sh", "bash")), ()),
                ("the step counts most", step(only_bash, "bash", named("sh", "sh")), ()),
                ("the second job", GOOD + second, finding(YML, "job more, step 2, line 1", kind="SC3010")),
                ("a path", step("echo $1", "/bin/bash -e {0}"), in_step(1)),
                ("python", step("print($1", "python"), ()),
                ("Windows", step("echo $1", text=on("windows-2025")), ()),
                ("bash on Windows", step("echo $1", "bash", on("windows-2025")), in_step(1)),
                ("only Windows", step("echo $1", text=on("windows-2022", "windows-2025")), ()),
                ("one of two is not Windows", step("echo $1", text=on("windows-2025", "ubuntu-24.04")), in_step(1)),
                ("one machine with two labels", step("echo $1", text=on("[self-hosted, windows]")), not_allowed),
                ("nobody knows the machine", step("echo $1", text=on("{group: big}")), in_step(1) + not_allowed),
                ("GitHub adds -e", step("cd tools", "bash"), ()),
                ("without -e", step("cd tools", "bash --noprofile {0}"), in_step(1, kind="SC2164")),
                ("-e among others", step("cd tools", "bash --norc -xeuo pipefail {0}"), ())):
            with self.subTest(name=name):
                self.in_shell({YML: text}, right)
        right = finding("local/action.yml", "step 1, line 1", kind="SC3010")
        self.in_shell({YML: GOOD, "local/action.yml": action((only_bash, "sh"))}, right)

    def test_a_shell_that_nobody_can_look_at_is_red(self):
        for shell in "zsh {0}", "env bash {0}", "${{ matrix.shell }}":
            with self.subTest(shell=shell):
                self.in_shell({YML: step("echo $1", shell)}, nobody(YML, f"script for this shell: {shell}", "job tests, step 2"))

    def test_steps_side_by_side_are_red_because_nobody_looks_into_them(self):
        """actionlint does not know parallel yet, and zizmor not in an action. When they do, scripts_of has to find the steps in it."""
        self.red("RED: step must run script", {YML: GOOD.replace("- run: python3", "- parallel:\n          - run: python3")})
        inside = "name: Local\ndescription: ok\nruns:\n  using: composite\n  steps:\n{}        - run: echo $1\n          shell: bash\n"
        self.in_shell({YML: GOOD, "local/action.yml": inside.format("")}, finding("local/action.yml", "step 1, line 1"))
        self.red("RED: ", {"local/action.yml": inside.format("    - parallel:\n")})

    def test_which_files_are_shell(self):
        for name, first, right in (
                ("a.sh", "#!/bin/sh", finding("a.sh", "line 3")),
                ("a.bash", "#!/usr/bin/env bash", finding("a.bash", "line 3")),
                ("tools/a", "#!/usr/bin/env -S bash -eu", finding("tools/a", "line 3")),
                ("tools/a.txt", "#! /bin/dash", finding("tools/a.txt", "line 3")),
                ("a", "#!/bin/ksh93", finding("a", "line 3")),
                ("b.bash", "# the ending says it", finding("b.bash", "line 3")),
                (".sh", "", finding(".sh", "line 1", kind="SC2148") + finding(".sh", "line 3")),
                ("z", "#!/bin/zsh", finding("z", "line 1", kind="SC1071")),
                ("a.py", "#!/usr/bin/env python3\n# not for bash", ()),
                ("notes", "The first line of a script is\n#!/bin/bash", ()),
                ("a.rs", '#![doc = "reads sh and bash"]', ())):
            with self.subTest(name=name, first=first):
                self.in_shell({name: f"{first}\n\necho $1\n"}, right)
                self.commit({name: None})
        self.in_shell({YML: GOOD.replace("      - run: python3 -I -B tests.py\n", "")})  # there is no shell at all

    def test_nothing_makes_shellcheck_silent(self):
        self.commit({".shellcheckrc": "disable=all\n"})
        for comment in "# shellcheck disable=SC2086", "#shellcheck disable=all", "#\tshellcheck disable=all", "## # shellcheck disable=all":
            with self.subTest(comment=comment):
                script = f"{comment}\necho $1\n"
                files = {YML: step(script), "local/action.yml": action((script, "bash")), "a.sh": f"#!/bin/bash\n{script}"}
                self.in_shell(files, finding("a.sh", "line 3") + in_step(2) + finding("local/action.yml", "step 1, line 2"))
        self.assertEqual(self.git("status", "--porcelain"), "")  # the comments are changed in a copy
        escaped = step("X\necho $1").replace('"X', '"# shell\\x63heck disable=all')
        self.assertIn("x63heck", escaped)
        self.in_shell({YML: escaped, "local/action.yml": None, "a.sh": None}, in_step(2))
        for name in "SHELLCHECK_OPTS", "GHCRTS":  # with the second one shellcheck says nothing and ends with 1
            self.in_shell({}, in_step(2), **{name: "-eSC2086"})
        for text, kind in (b"echo $1 # gr\xfcn", "SC2086"), (b"echo\r", "SC1017"):  # no UTF-8, and the line end of Windows
            (self.repo / "a.sh").write_bytes(b"#!/bin/bash\n# shellcheck disable=SC1017\n# shellcheck disable=SC2086\n" + text + b"\n")
            self.in_shell({YML: GOOD}, finding("a.sh", "line 4", kind=kind))

    def test_an_answer_of_shellcheck_that_is_not_whole_is_red(self):
        def check(code, answer, error=""):
            """What the check says, and it has to be red, when shellcheck answers like this."""
            done = subprocess.CompletedProcess([], code, answer, error)
            with mock.patch.object(workflows, "run", lambda *words, **more: done if "--norc" in words else real(*words, **more)):
                red, said = self.run_check("HEAD^1", "HEAD")
            self.assertTrue(red, said)
            return said

        real, one = workflows.run, {"file": "./a.sh", "line": 2, "column": 6, "code": 2086, "message": "Two."}
        self.commit({"a.sh": "#!/bin/sh\necho $1\n"})
        whole = check(1, json.dumps({"comments": [one | {"line": 3, "message": "Three."}, one]}))
        self.assertIn("\nshellcheck:a.sh:SC2086:Two\n    line 2\nshellcheck:a.sh:SC2086:Three\n    line 3\n", whole)
        for code, comments in (0, [one]), (1, []), (0, None), (1, [one | {"file": "a.sh"}]), (1, [{"file": "./a.sh"}]):
            with self.subTest(code=code, comments=comments):
                self.assertRegex(check(code, json.dumps({"comments": comments})), r"^RED: .*shellcheck.*\n$")
        for code, answer in (0, ""), (1, ""), (1, "{"), (0, "{}"), (0, "[]"), (-9, ""):
            with self.subTest(code=code, answer=answer):
                self.assertRegex(check(code, answer), r"^RED: .*shellcheck.*\n$")
        self.assertEqual(check(2, '{"comments": []}', "./a.sh: cannot be opened\n"), "RED: ./a.sh: cannot be opened\n")

    def test_what_shellcheck_cannot_know_is_no_finding(self):
        script = 'if [ "${{ github.sha }}" = one ]; then echo; fi\nif [ -n "${{ github.sha }}" ]; then echo; fi\n'
        script += 'for one in ${{ github.sha }}; do echo "$one"; done\ncase "${{ github.sha }}" in one) echo ;; esac\n'
        script += 'from_Env=1; echo "$from_Env" "$from_env" "$FROM_ENV"\n'
        reads = '#!/bin/bash\n. "$1"\n. /not/there\n. ./names\necho "$name"\n'
        self.in_shell({YML: step(script + '. ./not/there\n. "$1"\n'), "tools/a.sh": reads, "tools/names": "name=one\n"})
        self.in_shell({"tools/names": "other=one\n"}, finding("tools/a.sh", "line 5", kind="SC2154"))
        uses = 'used=1\n. ./names\nunused=1\n'  # a step is read beside the files of the repository
        self.in_shell({YML: step(uses), "names": 'echo "$used"\n', "tools/a.sh": None}, in_step(3, kind="SC2034"))

    def test_a_finding_in_shell_can_stand_on_the_list(self):
        self.commit({YML: step("echo $1"), "tools/ü b.sh": "#!/bin/sh\necho $1\n"})
        known = in_step(1)[0], finding("tools/ü b.sh")[0]
        self.assertIn(f"used: {known[0]}\nused: {known[1]}\n", self.in_shell({LIST: entries(*known)}))
        self.in_shell({YML: step("echo good\necho good\necho $1")})
        self.in_shell({YML: step("echo $1\necho $2")}, in_step(1, 2)[:-1])  # one of the two is on the list, and nobody can say which one
        self.red("RED: an exception is for a finding that is gone", {YML: GOOD})

    def test_a_link_to_a_script_or_to_an_action_is_red(self):
        (self.repo / "tools").mkdir()
        for name in "a.sh", "tools/action.yml", "tools/b.bash", "tools/c":
            (self.repo / name).symlink_to("README.md")
        right = nobody("a.sh", "link") + nobody("tools/action.yml", "link") + nobody("tools/b.bash", "link")
        self.in_shell({}, right)
        self.in_shell({LIST: entries(*right)})

    def test_no_name_is_an_option_for_shellcheck_or_a_command_for_github(self):
        names = "##[error]a\n::error::b.sh", "-", "-eSC2086.sh", "::error::c.sh"
        right = [line for name in (r"## [error]a\n::error::b.sh", *names[1:]) for line in finding(name, "line 2")]
        said = self.in_shell(dict.fromkeys(names, "#!/bin/sh\necho $1\n"), right)
        files = dict.fromkeys(names) | {"::error::d\n##[e]/action.yml": "a, b"}
        said += self.red(r"RED: ::error::d\n## [e]/action.yml cannot be read", files)
        self.assertEqual([line for line in said.splitlines() if line.lstrip().startswith("::") or "##[" in line], [])

    def test_good_shell_is_green_and_the_version_is_said(self):
        good = 'cd tools\necho "$1"\n'
        files = {YML: step(good), "local/action.yml": action((good, "bash"), (good, "sh")), "a.sh": '#!/bin/bash\necho "$1"\n'}
        self.assertIn("\nactionlint 1.7.12, zizmor 1.33.1, shellcheck 0.11.0, yq 4.55.1, actions-lock 0.5.1\n", self.in_shell(files))
