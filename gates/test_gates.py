"""Is gates.py red when it has to be? Each look makes a real repository. Only what GitHub answers is invented, by a small server."""

import contextlib, datetime, hashlib, http.server, io, json, os, re, subprocess, sys, tempfile, threading, tomllib, unittest, urllib.parse
from pathlib import Path
from unittest import mock

import gates

HERE = Path(__file__).resolve().parent
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false"}  # a new git tidies up later, on its own
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
COMMIT, OTHER = "0123456789" * 4, "9876543210" * 4
EXAMPLE = "/repos/LordGnomish/example"
RULES, COMPARE = f"{EXAMPLE}/rules/branches/main", f"/repos/LordGnomish/.github/compare/{COMMIT}...main"
NEWEST = "git/ref/heads/main"
OURS, TESTS = ["size", "secrets", "workflows", "known-holes", "licences", "tests-stay", "documents", "gates"], ".github/workflows/tests.yml"
UBUNTU, OWN = "ubuntu-24.04", "[self-hosted, linux]"
WORKFLOW = "on:\n  push:\n  pull_request:\njobs:\n  first: {runs-on: MACHINE}\n"
WORKFLOW += "  second:\n    runs-on: MACHINE\n  tests:\n    runs-on: MACHINE\n"
# Here tests waits for second, and second waits for first.
CHAIN = WORKFLOW.replace("second:\n", "second:\n    needs: first\n").replace("tests:\n", "tests:\n    needs: [second]\n")
LISTED = 'files = ["tests.py", "scanner.toml"]\n'  # the second one is not there
CHECKS = '[checks.a]\ntests = ["test_a.T.test_1", "test_a.T.test_2"]\n[checks.b]\ntests = ["test_b.T.test_1"]\n'


def caller(machine=UBUNTU, commit=COMMIT):
    return (HERE / "caller.yml").read_text().replace("COMMIT", commit).replace("MACHINE", machine)


GOOD = {gates.GATES: caller(), TESTS: WORKFLOW, gates.LIST: LISTED, "tests.py": "old\n", "checks.toml": CHECKS}


def rules(*names):
    """What GitHub says about main. Only one kind of rule asks for jobs."""
    checks = [{"context": name, "integration_id": 15368} for name in names]
    parameters = {"required_status_checks": checks, "strict_required_status_checks_policy": True}
    return [{"type": "deletion"}, {"type": "required_status_checks", "parameters": parameters}]


def ask_for_the_chain():
    GitHub.answers[RULES] = rules(*OURS, "first", "second", "tests")


def entry(path, content, days=60):
    checksum = "gone" if content is None else hashlib.sha256(content.encode()).hexdigest()
    last_day = datetime.datetime.now(datetime.UTC).date() + datetime.timedelta(days=days)
    return f'[[change]]\npath = "{path}"\nsha256 = "{checksum}"\nreason = "It has to be."\nlast_day = {last_day}\n'


class GitHub(http.server.BaseHTTPRequestHandler):
    """It answers in pages, and only to somebody with the token. A number is an error, and bytes go out as they are."""

    answers = {}

    def do_GET(self):
        path, _, query = self.path.partition("?")
        words = dict(urllib.parse.parse_qsl(query))
        page, size = int(words.get("page", 1)), min(int(words.get("per_page", 30)), 100)
        answer = self.answers.get((path, page), self.answers.get(path, 404)) if self.headers["Authorization"] == "Bearer invented" else 401
        part = answer[(page - 1) * size:page * size] if isinstance(answer, list) else answer
        body = answer if isinstance(answer, bytes) else json.dumps(part).encode()
        self.send_response(answer if isinstance(answer, int) else 200)
        self.send_header("Content-Length", str(len(body) + body.endswith(b"~")))  # after a ~ the line breaks one byte too early
        if isinstance(answer, list) and len(answer) > page * size:
            self.send_header("Link", f'<{path}?page=1>; rel="first", <{path}?page={page + 1}>; rel="next"')
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_): pass


SERVER = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHub)


def setUpModule():
    threading.Thread(target=SERVER.serve_forever, daemon=True).start()
    unittest.addModuleCleanup(SERVER.server_close)
    unittest.addModuleCleanup(SERVER.shutdown)
    gates.yq()  # once for all tests, and with the settings of this computer


def make(place, main, change, machine=UBUNTU, before=None):
    """Main with these files on top of the good ones, and a pull request merged into it, as GitHub does it for a look.

    With `before` it is merged into a branch with these files on top of main, where it was before somebody turned it to main.
    Gives back the number of main."""
    def git(*words):
        return subprocess.run(["git", *words], cwd=place, env=ENVIRONMENT, check=True, capture_output=True).stdout

    def commit(files):  # None takes a file away, a Path makes a link, and (mode, text) writes the index directly
        modes = {}
        for name, text in files.items():
            file = Path(place, name)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.unlink(missing_ok=True)
            if isinstance(text, tuple):
                mode, text = text
                modes[name] = mode
            if isinstance(text, str):
                text = text.replace("MACHINE", machine)
            if isinstance(text, Path):
                file.symlink_to(text)
            elif text is not None:
                file.write_text(text, errors="surrogateescape")
                file.chmod(0o755 if name == "tests.py" else 0o644)
        git("add", "--all")
        for name, mode in modes.items():
            number = git("hash-object", "-w", name).decode().strip()
            git("update-index", "--cacheinfo", f"{mode},{number},{name}")
        git("commit", "--allow-empty", "--message=x")

    git("init", "--initial-branch=main")
    commit(GOOD | main)
    number = git("rev-parse", "HEAD").decode().strip()
    if change is not None:
        commit(change)
        git("reset", "--hard", "HEAD^")
        if before is not None:
            commit(before)
        git("merge", "--no-ff", "--no-edit", "ORIG_HEAD")
    return number


class Case(unittest.TestCase):
    def setUp(self):
        GitHub.answers = {COMPARE: {"status": "ahead"}, RULES: rules(*OURS, "tests")}

    def numbers(self, place, *names):
        words = ["git", "--no-replace-objects", "rev-parse", *names]
        return subprocess.run(words, cwd=place, env=ENVIRONMENT, capture_output=True, text=True, check=True).stdout.split()

    def variables(self, place, change, private, number):
        """What GitHub sets for a run. If private is None, the event does not name the repository."""
        event = Path(place, ".git/event.json")
        payload = {} if private is None else {"repository": {"private": private}}
        if change is not None:
            head = self.numbers(place, "HEAD^2")[0]
            payload |= {"number": 7, "pull_request": {"merged": False, "base": {"ref": "main", "sha": number}, "head": {"sha": head}}}
        event.write_text(json.dumps(payload))
        ref, into = ("refs/heads/main", "") if change is None else ("refs/pull/7/merge", "main")
        return ENVIRONMENT | {
            "GITHUB_ACTION_PATH": f"/any/_actions/LordGnomish/.github/{COMMIT}/gates", "GITHUB_REPOSITORY": "LordGnomish/example",
            "GITHUB_REF": ref, "GITHUB_BASE_REF": into, "GITHUB_EVENT_PATH": str(event), "GITHUB_TOKEN": "invented",
            "GITHUB_SHA": self.numbers(place, "HEAD")[0], "GITHUB_EVENT_NAME": "push" if change is None else "pull_request",
            "GITHUB_API_URL": f"http://127.0.0.1:{SERVER.server_port}"}

    def expect(self, reasons, change=None, main=(), private=False, before=None, event=None, newest=None, git=None, **more):
        """Main, or a pull request with this change, is red for exactly these reasons, in this order.

        `event` changes the event, `newest` is what GitHub calls the newest main, `git` is one more command in the folder.
        In the event and in a reason, PARENT is the first parent of what lies here."""
        main = dict(main)
        event_private = GitHub.answers.get(EXAMPLE, {}).get("private") if private is None else private
        machine = UBUNTU
        if event_private:
            text = (change or {}).get(gates.GATES, main.get(gates.GATES, GOOD[gates.GATES]))
            text = text[1] if isinstance(text, tuple) else text
            own = re.search(r"\[self-hosted(?:, [\w.-]+)+\]", text, re.ASCII) if isinstance(text, str) else None
            machine = own[0] if own else OWN
        said = io.StringIO()
        with tempfile.TemporaryDirectory() as place:
            number = make(place, main, change, machine, before)
            variables = self.variables(place, change, private, number)
            variables |= {name: value(variables[name]) if callable(value) else value for name, value in more.items()}
            if event:
                path = Path(place, ".git/event.json")
                path.write_text(json.dumps(event(json.loads(path.read_text()))).replace("PARENT", *self.numbers(place, "HEAD^@")[:1] or [""]))
            if git:
                subprocess.run(["git", *git], cwd=place, env=ENVIRONMENT, capture_output=True, check=True)
                variables["GITHUB_SHA"] = self.numbers(place, "HEAD")[0]
            here, *parents = self.numbers(place, "HEAD", "HEAD^{tree}", "HEAD^@")
            known = {f"/repos/{variables['GITHUB_REPOSITORY']}/{NEWEST}": {"object": {"sha": newest or number}}}
            with (mock.patch.object(GitHub, "answers", known | GitHub.answers), mock.patch.dict(os.environ, variables, clear=True),
                    contextlib.chdir(place), contextlib.redirect_stdout(said)):
                red = gates.main()
        self.compare([reason.replace("PARENT", (*parents, "")[1]) for reason in reasons], red, said.getvalue())
        first = f"Looked at: commit {here}, tree {parents[0]}, parents {' and '.join(parents[1:]) or 'none'}\n"
        self.assertEqual(said.getvalue()[:len(first)], first)

    def compare(self, reasons, red, said):
        found = [line for line in said.splitlines() if line.startswith("RED: ")]
        self.assertEqual((red, len(found)), (bool(reasons), len(reasons)), said)
        for reason, line in zip(reasons, found, strict=True):
            self.assertIn(reason, line)
        self.assertNotIn("invented", said)  # the token


class TheFile(Case):
    def differs(self, text, line, right, private=False):
        main = {gates.LIST: LISTED + entry(gates.GATES, text)} if private else ()
        self.expect([f" is {line!r}, and it has to be {right!r}"], {gates.GATES: text}, main, private=private)

    def test_a_good_pull_request_and_a_good_main(self):
        self.expect([], {"README.md": "new\n"})
        self.expect([])
        self.expect([], None, {gates.GATES: caller(OWN)}, private=True)
        for machine in OWN, "[self-hosted, Linux, X64, box_1.a]":
            text = caller(machine)
            self.expect([], {gates.GATES: text}, {gates.LIST: LISTED + entry(gates.GATES, text)}, private=True)

    def test_gates_yml_with_one_line_less(self):
        self.differs(caller().replace("  contents: read\n\n", "  contents: read\n"), "jobs:", "")
        self.differs(caller()[:-1], None, "")  # only the last end of a line

    def test_gates_yml_with_one_line_more(self):
        self.differs(caller() + "# more\n", "# more", "")
        self.differs(caller().replace("jobs:\n", "env: {A: b}\njobs:\n"), "env: {A: b}", "jobs:")

    def test_gates_yml_in_another_order(self):
        one, two = "          persist-credentials: false", "          fetch-depth: 0"
        self.differs(caller().replace(f"{one}\n{two}", f"{two}\n{one}"), two, one)

    def test_gates_yml_with_other_bytes_that_look_the_same(self):
        self.expect(["Line 1 is"], {gates.GATES: caller().replace("\n", "\r\n")})
        text = caller().replace("name: Gates", "name: Gates\udcff")  # a byte that is not UTF-8
        self.expect([r"is 'name: Gates\udcff', and it has to be 'name: Gates'", "is no workflow that can be read"], {gates.GATES: text})

    def test_gates_yml_is_gone(self): self.expect(["there is no .github/workflows/gates.yml", "but no workflow has them"], {gates.GATES: None})

    def test_gates_yml_has_to_be_an_ordinary_file(self):
        for mode in "100755", "120000":  # the second is a link whose blob is the whole expected caller
            self.expect([f"{gates.GATES} has mode {mode}, and it has to be 100644"], {gates.GATES: (mode, caller())})

    def test_another_commit_in_one_of_its_places(self):
        for name in OURS[0], OURS[-1]:
            self.expect([f"LordGnomish/.github/{name}@{OTHER}', and it has to be"], {gates.GATES: caller().replace(f"{name}@{COMMIT}", f"{name}@{OTHER}")})

    def test_another_commit_than_the_one_that_gates_was_called_with(self): self.expect([f"size@{OTHER}', and"], {gates.GATES: caller(commit=OTHER)})

    def test_a_commit_that_main_of_the_shared_repository_does_not_have(self):
        for status, reasons in ("diverged", ["does not have"]), ("behind", ["does not have"]), ("identical", []):
            GitHub.answers[COMPARE] = {"status": status}
            self.expect(reasons, {})

    def test_a_branch_or_a_tag_in_place_of_the_commit(self):
        for name in "main", "v1", COMMIT[:7], COMMIT + "0":
            GitHub.answers[f"/repos/LordGnomish/.github/compare/{name}...main"] = {"status": "identical"}
            self.expect([f"was called with '{name}'"], {gates.GATES: caller(commit=name)}, GITHUB_ACTION_PATH=f"/any/_actions/LordGnomish/.github/{name}/gates")

    def test_a_private_repository_with_ubuntu_in_one_place(self):
        for text in caller(OWN).replace(OWN, UBUNTU, 1), UBUNTU.join(caller(OWN).rsplit(OWN, 1)), caller():
            self.differs(text, f"    runs-on: {UBUNTU}", f"    runs-on: {OWN}", private=True)

    def test_a_private_repository_with_a_list_that_does_not_begin_with_self_hosted(self):
        for machine in "[linux, self-hosted]", "self-hosted", "[self-hosted-not]", "[self-hosted, linux] ":
            self.differs(caller(machine), f"    runs-on: {machine}", f"    runs-on: {OWN}", private=True)

    def test_a_public_repository_with_a_machine_of_its_own(self): self.differs(caller(OWN), f"    runs-on: {OWN}", f"    runs-on: {UBUNTU}")

    def test_two_different_machines(self):
        self.differs(caller(OWN).replace(OWN, "[self-hosted, box]", 1), f"    runs-on: {OWN}", "    runs-on: [self-hosted, box]", private=True)

    def test_the_run_of_every_day_asks_whether_it_is_private(self):
        for private, machine, reasons in (True, OWN, []), (True, UBUNTU, ["Line"]), (False, UBUNTU, []):
            GitHub.answers[EXAMPLE] = {"private": private}
            main = {gates.GATES: caller(machine)}
            if private and machine == UBUNTU:
                main[gates.LIST] = LISTED + entry(gates.GATES, caller(machine))
            self.expect(reasons, None, main, private=None)
        del GitHub.answers[EXAMPLE]
        self.expect([f"no whole answer to {EXAMPLE}:"], None, private=None)


class TheJobs(Case):
    def written(self, on, *reasons):
        """The workflow with the job that main asks for begins like this."""
        self.expect(reasons, {TESTS: WORKFLOW.replace("on:\n  push:\n  pull_request:", f"on: {on}")})

    def test_a_job_of_gates_yml_that_github_does_not_ask_for(self):
        for name in OURS[0], OURS[-1]:
            GitHub.answers[RULES] = rules("tests", *(one for one in OURS if one != name))
            self.expect([f"do not ask for ['{name}'], but {gates.GATES} has them"], {})

    def test_a_required_check_has_to_be_github_actions(self):
        answer = rules(*OURS, "tests")
        check = answer[1]["parameters"]["required_status_checks"][-1]
        for number in 12345, None:
            check["integration_id"] = number
            GitHub.answers[RULES] = answer
            self.expect([f"integration_id is {number!r}, and not 15368"], {})
        del check["integration_id"]
        self.expect(["integration_id is None, and not 15368"], {})

    def test_a_job_with_a_filter_for_paths(self):
        for name in "paths", "paths-ignore":
            self.written(f"{{pull_request: {{{name}: [docs/**]}}}}", f"ask for 'tests' in '{TESTS}', but its workflow has a filter for pull requests: ['{name}']")

    def test_a_job_only_for_another_branch(self):
        for name in "branches: [other]", "branches-ignore: [main]":
            self.written(f"{{pull_request: {{{name}}}}}", "has a filter")

    def test_a_job_only_for_a_label(self): self.written("{pull_request: {types: [labeled]}}", "has a filter for pull requests: ['types']")

    def test_a_filter_that_lets_every_pull_request_into_main_through(self):
        for name in "branches: [main]", "types: [edited, reopened, synchronize, opened]", "branches: [main], types: [opened, synchronize, reopened]":
            self.written(f"{{pull_request: {{{name}}}}}")
        for name in "branches: [main, other]", "branches: main", "types: [opened, reopened, edited]", "types: opened", "paths: [opened, synchronize, reopened], branches: [main]":
            self.written(f"{{pull_request: {{{name}}}}}", f"has a filter for pull requests: ['{name.split(':')[0]}']")

    def test_a_job_that_is_not_for_pull_requests(self):
        for on in "push", "[push, pull_request_target]", "{push: }":
            self.written(on, "is not for pull requests")
        for on in "pull_request", "[push, pull_request]", "{pull_request: {}}":
            self.written(on)

    def test_a_job_with_an_if(self):
        for condition in "false", "always()", "":
            self.expect(["but the job 'tests' has an if"], {TESTS: WORKFLOW.replace("tests:", f"tests:\n    if: {condition}")})

    def test_continue_on_error_never_makes_a_required_job_green(self):
        self.expect([], {TESTS: WORKFLOW + "  last:\n    runs-on: MACHINE\n    continue-on-error: true\n"})
        ask_for_the_chain()
        for value in "true", "false", '"${{ always() }}"':
            changed = CHAIN.replace("tests:", f"tests:\n    continue-on-error: {value}")
            self.expect(["but the job 'tests' has continue-on-error"], {TESTS: changed})
        changed = CHAIN.replace("second:", "second:\n    continue-on-error: false")
        self.expect(["but the job 'second' has continue-on-error"] * 2, {TESTS: changed})

    def test_continue_on_error_never_makes_a_required_step_green(self):
        extra = "  last:\n    runs-on: MACHINE\n    steps:\n      - run: exit 1\n        continue-on-error: true\n"
        self.expect([], {TESTS: WORKFLOW + extra})
        ask_for_the_chain()
        steps = "    steps:\n      - run: echo first\n      - run: echo second\n        continue-on-error: {}\n"
        for job in "tests", "second":
            for value in "true", "false", '"${{ always() }}"':
                changed = CHAIN.replace(f"  {job}:\n", f"  {job}:\n" + steps.format(value))
                self.expect([f"step 2 of the job '{job}' has continue-on-error"] * (2 if job == "second" else 1), {TESTS: changed})

    def test_a_step_if_that_cannot_keep_it_away(self):
        ask_for_the_chain()
        steps = "    steps:\n      - id: earlier\n        run: echo first\n      - if: {}\n        run: echo second\n"
        conditions = ["always()", "!cancelled()", "!cancelled() && steps.earlier.outcome == 'success'"]
        for job in "tests", "second":
            for condition in conditions:
                for text in condition, "${{  " + condition + "  }}", " " + condition.replace("()", "(  )").replace(" ", "\n "):
                    changed = CHAIN.replace(f"  {job}:\n", f"  {job}:\n" + steps.format(json.dumps(text)))
                    self.expect([], {TESTS: changed})

    def test_a_step_if_that_can_keep_it_away(self):
        ask_for_the_chain()
        steps = ("    steps:\n      - id: earlier\n        run: echo first\n      - if: {}\n        run: echo second\n"
                 "      - id: later\n        run: echo third\n")
        outcome = "!cancelled() && steps.{}.outcome == '{}'"
        texts = ["false", "true", "", "success()", "failure()", "cancelled()", "always() && false", "!cancelled() || false"]
        texts += [outcome.format(*pair) for pair in (("unknown", "success"), ("later", "success"), ("earlier", "failure"))]
        texts += ["al ways()", "!can celled()", outcome.format("ear lier", "success"), outcome.format("earlier", "suc cess")]
        texts += [outcome.format("earlier", " success"), "${{ always()", "always() }}", "${{ always() }} x", "${{ ${{ always() }} }}"]
        conditions = [json.dumps(text) for text in texts] + ["false", "true", "null", "[]"]
        for job in "tests", "second":
            for condition in conditions:
                changed = CHAIN.replace(f"  {job}:\n", f"  {job}:\n" + steps.format(condition))
                reason = f"step 2 of the job '{job}' has an if that can keep it away"
                self.expect([reason] * (2 if job == "second" else 1), {TESTS: changed})

    def test_a_step_if_in_a_job_that_nobody_asks_for(self):
        extra = "  last:\n    runs-on: MACHINE\n    steps:\n      - if: false\n        run: exit 1\n"
        self.expect([], {TESTS: WORKFLOW + extra})

    def test_a_job_that_waits_for_a_job_with_an_if(self):
        self.expect([], {TESTS: WORKFLOW + "  last:\n    needs: tests\n    if: always()\n    runs-on: MACHINE\n"})  # nobody waits for this one
        ask_for_the_chain()
        self.expect(["but the job 'second' has an if"] * 2, {TESTS: CHAIN.replace("second:", "second:\n    if: false")})
        first = "first: {runs-on: MACHINE}"
        self.expect(["but the job 'first' has an if"] * 3, {TESTS: CHAIN.replace(first, "first: {if: false, runs-on: MACHINE}")})

    def test_a_job_that_no_workflow_has(self): self.expect(["ask for ['tests'], but no workflow has them"], {TESTS: WORKFLOW.replace("tests:", "other:")})

    def test_a_second_job_with_the_same_name_has_to_run_too(self):
        path = ".github/workflows/more.yaml"
        more = "on: pull_request\njobs: {x: {name: tests, runs-on: MACHINE}}\n"
        self.expect([f"more than one job in ['{path}', '{TESTS}']"], {path: more})

    def test_two_jobs_with_one_name(self):
        extra = "  extra: {name: tests, runs-on: MACHINE}\n"
        self.expect([f"more than one job in ['{TESTS}', '{TESTS}']"], {TESTS: WORKFLOW + extra})
        unused = extra.replace("name: tests", "name: unused") + "  last: {name: unused, runs-on: MACHINE}\n"
        self.expect([], {TESTS: WORKFLOW + unused})

    def test_two_jobs_of_one_matrix_with_one_name(self):
        called = "tests ${{ github.event_name }}"  # the matrix values do not occur in this expression
        GitHub.answers[RULES] = rules(*OURS, called)
        job = f"tests:\n    name: {called}\n    strategy: {{matrix: {{box: [a, b]}}}}\n"
        self.expect([f"more than one job in ['{TESTS}', '{TESTS}']"], {TESTS: WORKFLOW.replace("tests:\n", job)})

    def test_what_github_calls_a_job(self):
        matrix = {"strategy": {"matrix": {"box": ["a", "b"], "python": [3.12, True]}}}
        for job, called in (
            ({}, ["key"]), ({"name": "Tests"}, ["Tests"]), (matrix, ["key (a, 3.12)", "key (a, true)", "key (b, 3.12)", "key (b, true)"]),
            ({"name": "Tests", "strategy": {"matrix": {"box": ["a"]}}}, ["Tests (a)"]), ({"name": "On ${{ matrix.box }}!"} | matrix, ["On a!", "On a!", "On b!", "On b!"]),
            ({"strategy": {"matrix": "${{ fromJSON(x) }}"}}, []), ({"strategy": {"matrix": {"box": "${{ fromJSON(x) }}"}}}, []), ({"strategy": {"fail-fast": True}}, ["key"]),
        ):
            self.assertEqual(list(gates.names("key", job)), called)
        GitHub.answers[RULES] = rules(*OURS, "Tests (a)", "Tests (b)")
        for boxes, reasons in ("[a, b]", []), ("[a]", ["ask for ['Tests (b)'], but no workflow has them"]):
            self.expect(reasons, {TESTS: WORKFLOW.replace("tests:", f"tests:\n    name: Tests\n    strategy: {{matrix: {{box: {boxes}}}}}")})

    def test_a_workflow_that_cannot_be_read(self):
        for text in "jobs: [", "", "a: 1", WORKFLOW + "---\n" + WORKFLOW, WORKFLOW + "---\n[", CHAIN.replace("first\n", "nobody\n"):
            self.expect([f"'{TESTS}' is no workflow that can be read"], {TESTS: text})


class TheChain(Case):
    def missing(self, name, job, names):
        return (f"the rules of main ask for '{name}' in '{TESTS}', but it waits for the job '{job}', "
                f"and they do not ask for {names!r}")

    def unknown(self, name, job):
        return (f"the rules of main ask for '{name}' in '{TESTS}', but it waits for the job '{job}', and "
                "nobody can know its names here, so they cannot ask for it")

    def test_one_level(self):
        GitHub.answers[RULES] = rules(*OURS, "tests", "first")
        self.expect([self.missing("tests", "second", ["second"])], {TESTS: CHAIN})

    def test_two_levels(self):
        GitHub.answers[RULES] = rules(*OURS, "tests", "second")
        self.expect([self.missing("second", "first", ["first"]), self.missing("tests", "first", ["first"])], {TESTS: CHAIN})
        GitHub.answers[RULES] = rules(*OURS, "tests")
        self.expect([self.missing("tests", "second", ["second"]), self.missing("tests", "first", ["first"])], {TESTS: CHAIN})

    def test_everything_is_asked_for(self):
        GitHub.answers[RULES] = rules(*OURS, "first", "second", "tests")
        self.expect([], {TESTS: CHAIN})
        matrix = CHAIN.replace("first: {runs-on: MACHINE}", "first:\n    strategy:\n      matrix:\n        box: [a, b]\n    runs-on: MACHINE")
        GitHub.answers[RULES] = rules(*OURS, "first (a)", "first (b)", "second", "tests")
        self.expect([], {TESTS: matrix})

    def test_a_matrix_with_names_that_are_missing(self):
        GitHub.answers[RULES] = rules(*OURS, "tests", "second", "first (b)")
        matrix = CHAIN.replace("first: {runs-on: MACHINE}", "first:\n    strategy:\n      matrix:\n        box: [a, b, c]\n    runs-on: MACHINE")
        self.expect([self.missing("second", "first", ["first (a)", "first (c)"]),
                     self.missing("tests", "first", ["first (a)", "first (c)"])], {TESTS: matrix})

    def test_another_name_than_its_key(self):
        GitHub.answers[RULES] = rules(*OURS, "tests", "second", "first")
        named = CHAIN.replace("first: {runs-on: MACHINE}", "first:\n    name: The first one\n    runs-on: MACHINE")
        self.expect(["ask for ['first'], but no workflow has them",
                     self.missing("second", "first", ["The first one"]),
                     self.missing("tests", "first", ["The first one"])], {TESTS: named})

    def test_names_that_nobody_can_know(self):
        bodies = [
            "first:\n    strategy:\n      matrix: ${{ fromJSON(x) }}\n    runs-on: MACHINE",
            "first:\n    strategy:\n      matrix:\n        box: ${{ fromJSON(x) }}\n    runs-on: MACHINE",
            "first:\n    strategy:\n      matrix: {include: [{box: a}]}\n    runs-on: MACHINE",
            "first:\n    strategy:\n      matrix:\n        box: [a, b]\n        exclude: [{box: a}]\n    runs-on: MACHINE",
        ]
        for body in bodies:
            GitHub.answers[RULES] = rules(*OURS, "tests", "second")
            self.expect([self.unknown("second", "first"), self.unknown("tests", "first")],
                        {TESTS: CHAIN.replace("first: {runs-on: MACHINE}", body)})
        uses = "first: {uses: ./.github/workflows/more.yml}"
        GitHub.answers[RULES] = rules(*OURS, "tests", "second")
        self.expect([self.unknown("second", "first"), self.unknown("tests", "first")],
                    {TESTS: CHAIN.replace("first: {runs-on: MACHINE}", uses)})
        GitHub.answers[RULES] = rules(*OURS, "tests", "second", "first")
        self.expect(["ask for ['first'], but no workflow has them", self.unknown("second", "first"), self.unknown("tests", "first")],
                    {TESTS: CHAIN.replace("first: {runs-on: MACHINE}", uses)})

    def test_once_for_each_pair(self):
        GitHub.answers[RULES] = rules(*OURS, "tests", "second")
        changed = CHAIN.replace("needs: [second]", "needs: [first, second]")
        self.expect([self.missing("second", "first", ["first"]), self.missing("tests", "first", ["first"])], {TESTS: changed})
        # Two jobs of one matrix with one name are one check for the rules, so what it waits for is said once.
        twice = "tests:\n    name: tests ${{ github.event_name }}\n    strategy: {matrix: {box: [a, b]}}\n    needs: [first]\n    runs-on: MACHINE"
        GitHub.answers[RULES] = rules(*OURS, "tests ${{ github.event_name }}")
        self.expect([f"more than one job in ['{TESTS}', '{TESTS}']", self.missing("tests ${{ github.event_name }}", "first", ["first"])],
                    {TESTS: CHAIN.replace("tests:\n    needs: [second]\n    runs-on: MACHINE", twice)})

    def test_a_chain_that_nobody_asks_for(self):
        GitHub.answers[RULES] = rules(*OURS)
        changed = WORKFLOW + "  before: {runs-on: MACHINE}\n  last:\n    needs: before\n    runs-on: MACHINE\n"
        self.expect([], {TESTS: changed})


class TheMachines(Case):
    """In a private repository. What a job of a public one may name is looked at in workflows/."""

    def test_a_private_base_without_gates_yml_needs_an_entry(self):
        text = caller(OWN)
        main = {gates.GATES: None}
        missing = ["the base names no machines, so gates.yml needs an entry"]
        self.expect(missing, {gates.GATES: text}, main, private=True)
        allowed = main | {gates.LIST: LISTED + entry(gates.GATES, text)}
        self.expect([], {gates.GATES: text}, allowed, private=True)
        wrong = main | {gates.LIST: LISTED + entry(gates.GATES, caller("[self-hosted, linux, box]"))}
        self.expect(missing, {gates.GATES: text}, wrong, private=True)

    def test_self_hosted_alone_needs_another_word(self):
        alone = caller("[self-hosted]")
        self.expect(["the base names no machines"], {}, {gates.GATES: alone}, private=True)
        main = {gates.GATES: alone, gates.LIST: LISTED + entry(gates.GATES, alone)}
        self.expect(["runs-on: [self-hosted]"], {}, main, private=True)
        self.expect([], {}, {gates.GATES: caller(OWN)}, private=True)

    def test_an_external_workflow_call_for_pull_requests(self):
        path = ".github/workflows/reuse.yml"
        remote = "LordGnomish/example/.github/workflows/reuse.yml@" + COMMIT
        for on in "pull_request", "workflow_call":
            change = {path: f"on: {on}\njobs:\n  x:\n    uses: {remote}\n"}
            reason = f"{path!r} job 'x' runs for pull requests, but calls a workflow from somewhere else"
            self.expect([reason], change, {gates.GATES: caller(OWN)}, private=True)
            self.expect([], change)
        local = {path: "on: pull_request\njobs:\n  x:\n    uses: ./.github/workflows/tests.yml\n"}
        self.expect([], local, {gates.GATES: caller(OWN)}, private=True)
        push = {path: f"on: push\njobs:\n  x:\n    uses: {remote}\n"}
        self.expect([], push, {gates.GATES: caller(OWN)}, private=True)

    def test_a_job_for_pull_requests_runs_on_the_machines_of_the_caller(self):
        for machine in UBUNTU, "self-hosted", "[linux, self-hosted]", "[self-hosted, linux, box]", '"${{ matrix.os }}"':
            change = {TESTS: WORKFLOW.replace("runs-on: MACHINE", f"runs-on: {machine}", 1)}
            self.expect([f"{TESTS!r} job 'first' runs for pull requests, but not on {OWN}"], change, {gates.GATES: caller(OWN)}, private=True)
            self.expect([], change)

    def test_a_job_that_no_pull_request_can_start_may_run_somewhere_else(self):
        for on, reasons in ("push", []), ("[push, workflow_dispatch]", []), ("[push, pull_request]", ["job 'x' runs"]), ("{workflow_call: {}}", ["job 'x' runs"]):
            more = {".github/workflows/more.yml": f"on: {on}\njobs: {{x: {{runs-on: [self-hosted, linux, deploy]}}, y: {{uses: ./.github/workflows/tests.yml}}}}\n"}
            self.expect(reasons, more, {gates.GATES: caller(OWN)}, private=True)

    def test_the_machines_are_those_of_the_base(self):
        box = "[self-hosted, linux, box]"
        main, change = {gates.GATES: caller(OWN)}, {gates.GATES: caller(box), TESTS: WORKFLOW}
        red = [f"gates.yml is not caller.yml of {COMMIT}", *(f"job '{job}' runs for pull requests" for job in ("first", "second", "tests"))]
        self.expect(red, change, main, private=True)
        self.expect([], change, main | {gates.LIST: LISTED + entry(gates.GATES, caller(box))}, private=True)
        self.expect([*red, "is over"], change, main | {gates.LIST: LISTED + entry(gates.GATES, caller(box), days=-1)}, private=True)


class TheAnswers(Case):
    def test_github_answers_with_an_error(self):
        for address, status in (COMPARE, 500), (RULES, 403), (RULES, 404), (f"{EXAMPLE}/{NEWEST}", 404):
            GitHub.answers = {COMPARE: {"status": "ahead"}, RULES: rules(*OURS, "tests"), address: status}
            self.expect([f"no whole answer to {address}"], {})

    def test_github_answers_with_half_of_an_answer(self):
        whole = json.dumps(rules(*OURS, "tests")).encode()
        for half in whole[:-9], whole + b" ~", b"", b'{"message": "later"}', b"null", b'[{"type": "required_status_checks"}]':
            GitHub.answers[RULES] = half
            self.expect([f"no whole answer to {RULES}"], {})
        GitHub.answers |= {RULES: rules(*OURS, "tests"), COMPARE: b"{}"}
        self.expect([f"no whole answer to {COMPARE}"], {})
        GitHub.answers |= {COMPARE: {"status": "ahead"}, f"{EXAMPLE}/{NEWEST}": {"object": None}}
        self.expect([f"no whole answer to {EXAMPLE}/{NEWEST}"], {})

    def test_the_next_page_counts_and_has_to_come(self):
        GitHub.answers[RULES] = rules(*OURS) + [{"type": "deletion"}] * 98 + rules("tests", "more")
        self.expect(["ask for ['more'], but no workflow has them"], {})
        GitHub.answers[RULES, 2] = 500
        self.expect(["page=2: <HTTPError 500"], {})

    def test_github_answers_with_no_rule(self):
        for answer in [], rules():
            GitHub.answers[RULES] = answer
            self.expect([f"do not ask for {sorted(OURS)}"], {})

    def test_main_has_to_ask_for_its_newest_commit(self):
        answer = rules(*OURS, "tests")
        for value in False, None, "true":
            answer[1]["parameters"]["strict_required_status_checks_policy"] = value
            GitHub.answers[RULES] = answer
            self.expect(["let in a branch without the newest main"], {})
        GitHub.answers[RULES] = answer + rules()  # one that asks for it, but for no job
        self.expect(["let in a branch without the newest main"], {})
        GitHub.answers[RULES] = answer
        del answer[1]["parameters"]["strict_required_status_checks_policy"]
        self.expect(["let in a branch without the newest main"], {})
        for more in rules("tests"), [{"type": "deletion"}] * 100:  # one rule that asks for it is enough, also on another page, because it holds for all
            GitHub.answers[RULES] = answer + rules("tests") + more
            self.expect([], {})

    def test_a_question_without_the_token(self):
        self.expect(["HTTPError 401"] * 2, GITHUB_TOKEN="")
        self.expect(["HTTPError 401"], {}, GITHUB_TOKEN="")

    def test_a_real_run_asks_only_github(self):
        for change, times in (None, 2), ({}, 1):
            self.expect(["a real run asks only https://api.github.com, and not http://127.0.0.1"] * times, change, GITHUB_ACTIONS="true")


class TheRun(Case):
    def test_the_action_in_github(self):
        action = (HERE / "action.yml").read_text()
        with tempfile.TemporaryDirectory() as place, tempfile.TemporaryDirectory() as tools:
            # Python must not take this json.py, and the files of the commit count, not those in the folder. There they have other ends of lines
            number = make(place, {}, {"json.py": "raise SystemExit\n", ".gitattributes": "* text eol=crlf\n", "tests.py": "new\n"})
            GitHub.answers[f"{EXAMPLE}/{NEWEST}"] = {"object": {"sha": number}}
            subprocess.run(["git", "clone", "-q", f"--depth={re.search('fetch-depth: (.*)', action)[1]}", f"file://{place}", f"{tools}/work"], check=True)
            Path(tools, "python3").symlink_to(sys.executable)
            Path(tools, COMMIT).mkdir()
            Path(tools, COMMIT, "gates").symlink_to(HERE)
            outside = {name: value for name, value in os.environ.items() if not name.startswith("GITHUB_")}
            github = self.variables(place, {}, False, number) | {"GITHUB_ACTION_PATH": f"{tools}/{COMMIT}/gates", "PATH": f"{tools}:{os.environ['PATH']}", "PYTHONPATH": ".", "TMPDIR": tools}
            done = subprocess.run(["bash", "-c", re.search("run: (.*)", action)[1]], cwd=f"{tools}/work", env=outside | github, capture_output=True, text=True, check=False)
            self.assertEqual((done.stderr, len(os.listdir(tools))), ("", 3))  # nothing stays behind
        self.compare([TwoSteps.CHANGED + hashlib.sha256(b"new\n").hexdigest()], bool(done.returncode), done.stdout)
        self.assertIn("persist-credentials: false", action)

    def test_a_pull_request_into_another_branch_and_other_events(self):
        for change, variables in ({}, {"GITHUB_BASE_REF": "other"}), (None, {"GITHUB_REF": "refs/heads/main-old"}), (None, {"GITHUB_REF": "refs/tags/main"}):
            self.expect(["this is only for main and for a pull request into it"], change, **variables)

    def test_the_commit_that_lies_here_is_the_one_of_the_event(self):
        for change in None, {"tests.py": "new\n"}:  # that file is protected, but when this is wrong nothing else is looked at
            for value in "", OTHER, OTHER[:12], lambda right: right[:12]:
                self.expect(["the event is about another commit: '"], change, GITHUB_SHA=value)
        self.expect([], GITHUB_EVENT_NAME="schedule")
        self.expect([], {"HEAD": "a file with this name\n"})

    def test_main_itself_has_a_push_and_the_run_of_every_day(self):
        def pull(**more):
            return lambda event: event | {"number": 7, "pull_request": {"base": {"ref": "main", "sha": OTHER}, "head": {"sha": OTHER}} | more}
        self.expect([], event=pull(merged=True), GITHUB_EVENT_NAME="pull_request")  # its text was changed after it was in
        for name, merged in ("pull_request", False), ("pull_request", "true"), ("pull_request_target", True), ("workflow_dispatch", True), ("", True):
            self.expect([f"main is looked at after a push and every day, and not for {name!r}"], event=pull(merged=merged), GITHUB_EVENT_NAME=name)
        self.expect(["do not say which pull request this is: KeyError"], GITHUB_EVENT_NAME="pull_request")

    def test_the_event_is_about_this_pull_request(self):
        def pull(**more):
            return lambda event: event | {"pull_request": event["pull_request"] | more}
        for event in (lambda event: event | {"number": 8}), pull(base={"ref": "other", "sha": OTHER}), pull(head={"sha": OTHER}):
            self.expect(["the event is about another pull request, another head or another base"], {}, event=event)
        self.expect(["the event is about another pull request, another head or another base"], {}, GITHUB_EVENT_NAME="pull_request_target")
        odd = None, "", [], OTHER[:12], f"\n::error::{OTHER}"
        for event in (lambda event: []), (lambda event: {"pull_request": event["pull_request"]}), pull(head={}), *(pull(head={"sha": value}) for value in odd):
            self.expect(["do not say which pull request this is"], {}, event=event)
        for place in "/not/there", "checks.toml", "odd":  # the last one is no text at all, and nothing of it may come out
            self.expect(["do not say which pull request this is"], {"odd": "invented \udcff"}, GITHUB_EVENT_PATH=place)

    def test_what_lies_here_is_put_together_out_of_main_and_the_head(self):
        def out_of(*parents):
            """The same files, put together out of other commits."""
            return ["-c", "alias.x=!git reset --hard $(git commit-tree 'HEAD^{tree}' -m x " + " ".join(f"-p {one}" for one in parents) + ")", "x"]
        for parents in (), ("HEAD^1",), ("HEAD^1", "HEAD^2", "HEAD"):
            self.expect(["do not say which pull request this is: ValueError"], {"tests.py": "new\n"}, git=out_of(*parents))
        self.expect(["the event is about another pull request, another head or another base"], {}, git=out_of("HEAD^2", "HEAD^1"))
        self.expect(["it is put together with PARENT, and main is at"], {}, git=out_of("HEAD", "HEAD^2"))

    def test_a_pull_request_that_was_turned_to_main(self):
        """GitHub goes on showing it put together with the branch where it was before. In there nobody protects tests.py."""
        change, before = {"tests.py": "new\n"}, {gates.LIST: 'files = ["scanner.toml"]\n'}
        self.expect(["it is put together with PARENT, and main is at"], change, before=before)
        self.expect(["it is put together with PARENT, and main is at"], change, before=before,
                    event=lambda event: event | {"pull_request": event["pull_request"] | {"base": {"ref": "main", "sha": "PARENT"}}})
        self.expect([TwoSteps.CHANGED + hashlib.sha256(b"new\n").hexdigest()], change)

    def test_only_the_newest_main_counts(self):
        red = f"it is put together with PARENT, and main is at {OTHER}. Push a commit that has the newest main in it"
        for value in "e" * 40, OTHER, None, []:  # after a push the event can still have the old main, and what it says does not count
            def says(event, value=value):
                return event | {"pull_request": event["pull_request"] | {"base": {"ref": "main", "sha": value}}}
            self.expect([], {}, event=says)
            self.expect([red], {"tests.py": "new\n"}, event=says, newest=OTHER)
        self.expect([red], {}, newest=OTHER)

    def test_github_names_no_newest_main(self):
        for answer in 404, {"object": {"sha": None}}, {"object": {"sha": OTHER[:12]}}, {"object": {"sha": f"{OTHER}\n::error::x"}}, {"object": []}:
            GitHub.answers[f"{EXAMPLE}/{NEWEST}"] = answer
            self.expect([f"GitHub gives no whole answer to {EXAMPLE}/{NEWEST}"], {})

    def test_what_git_replace_has_put_there_does_not_count(self):
        change = {"tests.py": "new\n"}
        self.expect([TwoSteps.CHANGED + hashlib.sha256(b"new\n").hexdigest()], change, git=["replace", "HEAD^{tree}", "HEAD^1^{tree}"])
        with_main = "x=!git replace HEAD $(git commit-tree 'HEAD^{tree}' -m x -p HEAD^1^ -p HEAD^2)"  # the same commit, as if it came out of main
        self.expect(["it is put together with PARENT, and main is at"], change, before={"README.md": "x\n"}, git=["-c", f"alias.{with_main}", "x"])

    def test_another_yq_does_not_start(self):
        gates.yq.cache_clear()
        self.addCleanup(lambda: (gates.yq.cache_clear(), gates.yq()))  # the other tests get the right one again
        with mock.patch.object(gates.urllib.request, "urlopen", return_value=io.BytesIO(b"another program")), self.assertRaisesRegex(gates.Bad, "another checksum"):
            gates.yq()

    def test_caller_yml_calls_every_check_and_filters_nothing(self):
        found = json.loads(subprocess.run([gates.yq(), "-o=json"], input=(HERE / "caller.yml").read_bytes(), capture_output=True, check=True).stdout)
        self.assertEqual(re.findall(r"uses: (?!LordGnomish/\.github/[a-z-]+@COMMIT\n|[\w/-]+@[0-9a-f]{40} # v).*", (HERE / "caller.yml").read_text()), [])
        self.assertEqual(found["on"], {"pull_request": {"branches": ["main"], "types": ["opened", "synchronize", "reopened", "edited"]}, "push": {"branches": ["main"]}, "schedule": [{"cron": "41 3 * * *"}]})
        self.assertEqual((found["permissions"], list(found["jobs"])), ({"contents": "read"}, OURS))
        named = set(tomllib.loads((HERE.parent / "checks.toml").read_text())["checks"]) - {"publish-build"}  # a step that checks nothing
        self.assertEqual(sorted(OURS), sorted(named))  # a new check comes in here, too
        for name, job in found["jobs"].items():
            self.assertEqual((job["runs-on"], job["steps"][-1]["uses"], job.keys() - {"runs-on", "env", "steps"}), ("MACHINE", f"LordGnomish/.github/{name}@COMMIT", set()))
        steps = {name: [step.get("if") or step.get("with") for step in job["steps"]] for name, job in found["jobs"].items()}
        self.assertEqual(steps["size"], ["github.event_name == 'pull_request'"])
        self.assertEqual(steps["secrets"], [{"persist-credentials": False, "fetch-depth": 0}, None])
        self.assertEqual([found["jobs"][name]["env"] for name in ("workflows", "gates")], [{"GH_TOKEN": "${{ github.token }}"}, {"GITHUB_TOKEN": "${{ github.token }}"}])


class TwoSteps(Case):
    CHANGED = "'tests.py' is protected and has changed. It is now: "

    def test_a_protected_file_that_is_changed_without_an_entry(self):
        self.expect([self.CHANGED + hashlib.sha256(b"new\n").hexdigest()], {"tests.py": "new\n"})
        self.expect(["'scanner.toml' is protected"], {"scanner.toml": "ignore = 'all'\n"})  # it was not there

    def test_a_protected_file_with_an_entry_for_another_content(self):
        for wrong in entry("tests.py", "other\n"), entry("tests.py", None), entry("scanner.toml", "new\n"):
            self.expect([self.CHANGED], {"tests.py": "new\n"}, {gates.LIST: LISTED + wrong})

    def test_a_protected_file_with_an_entry_that_stands_only_in_the_pull_request(self):
        self.expect([self.CHANGED, "entry 1 of .github/protected.toml was used"], {"tests.py": "new\n", gates.LIST: LISTED + entry("tests.py", "new\n")})

    def test_a_protected_file_with_an_entry_that_is_over(self):
        self.expect([self.CHANGED], {"tests.py": "new\n", gates.LIST: LISTED}, {gates.LIST: LISTED + entry("tests.py", "new\n", days=-1)})

    def test_a_protected_file_that_is_deleted(self): self.expect([self.CHANGED + "gone"], {"tests.py": None})

    def test_a_protected_file_that_is_moved(self): self.expect([self.CHANGED + "gone"], {"tests.py": None, "new/tests.py": "old\n"})

    def test_a_protected_file_that_is_replaced_by_a_link_or_a_folder(self):
        allowed = {gates.LIST: LISTED + entry("tests.py", "same.py") + entry("tests.py", None)}
        for change in {"tests.py": Path("same.py"), "same.py": "old\n"}, {"tests.py": None, "tests.py/__main__.py": "old\n"}:
            self.expect([self.CHANGED + "a link or a folder", "names 'tests.py', but git has no file"], change | {gates.LIST: LISTED}, allowed)

    def test_the_list_is_deleted_together_with_the_change(self):
        for text, left in (None, ["tests.py", "scanner.toml"]), ('files = ["scanner.toml"]\n', ["tests.py"]):
            reasons = [self.CHANGED, *(f"{path!r} has left" for path in left)]
            if text is None:
                reasons.append("there is no .github/protected.toml")
            self.expect(reasons, {"tests.py": "new\n", gates.LIST: text})

    def test_an_empty_list_protects_nothing(self):
        good, empty, itself = 'files = ["tests.py"]\n', "files = []\n", f'files = ["{gates.LIST}"]\n'
        nothing = ".github/protected.toml protects nothing"
        self.expect([nothing], main={gates.LIST: empty})
        self.expect([nothing], main={gates.LIST: itself})
        self.expect([], {gates.LIST: good}, main={gates.LIST: empty})
        reasons = [self.CHANGED, "'tests.py' has left", "'scanner.toml' has left", nothing]
        self.expect(reasons, {"tests.py": "new\n", gates.LIST: empty})
        self.expect([nothing], {gates.LIST: empty}, main={gates.LIST: None})

    def test_a_path_leaves_the_list_only_with_free_in_the_base(self):
        without = 'files = ["scanner.toml"]\n'
        free = entry("tests.py", None).replace('sha256 = "gone"', 'sha256 = "free"')
        over = entry("tests.py", None, days=-1).replace('sha256 = "gone"', 'sha256 = "free"')
        left = "'tests.py' has left the files"
        self.expect([left], {gates.LIST: without})
        self.expect([left, "entry 1 of .github/protected.toml was used"], {gates.LIST: without + free})
        self.expect([left], {gates.LIST: without}, {gates.LIST: LISTED + over})
        self.expect([], {gates.LIST: without}, {gates.LIST: LISTED + free})

    def test_a_free_entry_is_used_as_soon_as_its_path_leaves(self):
        without = 'files = ["scanner.toml"]\n'
        free = entry("tests.py", None).replace('sha256 = "gone"', 'sha256 = "free"')
        main = {gates.LIST: LISTED + free}
        self.expect(["entry 1 of .github/protected.toml was used"], {gates.LIST: without + free}, main)
        self.expect([], {gates.LIST: without}, main)

    def test_entries_that_do_not_allow_a_change_stay_allowed(self):
        entries = entry("tests.py", "new\n") + entry("tests.py", "another\n") + entry("scanner.toml", "old\n")
        self.expect([], None, {gates.LIST: LISTED + entries})

    def test_a_protected_file_keeps_its_mode(self):
        for path, old in (("tests.py", "old\n"), ("new.py", None)):
            listed = f'files = ["{path}"]\n'
            main = {gates.LIST: listed}
            if old is not None:
                main[path] = ("100644", old)
            mode = f"{path!r} has mode 100755, but it has to be 100644"
            reasons = [mode] if old is not None else [mode, f"{path!r} is protected and has changed"]
            self.expect(reasons, {path: ("100755", old or "new\n")}, main)
            allowed = main | {gates.LIST: listed + entry(path, "new\n")}
            self.expect([mode], {path: ("100755", "new\n"), gates.LIST: listed}, allowed)

    def test_the_two_steps(self):
        one, more = LISTED + entry("tests.py", "some other day\n"), entry("scanner.toml", "some other day\n")
        for path, new, days in ("tests.py", "new\n", 60), ("tests.py", None, 0), ("scanner.toml", "new\n", 1):
            first, second = {gates.LIST: one + entry(path, new, days) + more}, {path: new, gates.LIST: one + more}
            self.expect([], first)
            self.expect([], {"README.md": "it still waits\n"}, first)
            self.expect([], second, first)

    def test_an_entry_that_was_used_or_is_over_until_it_is_deleted(self):
        for days, reason in (60, "entry 1 of .github/protected.toml was used"), (-1, "entry 1 of .github/protected.toml is over"):
            main = {gates.LIST: LISTED + entry("tests.py", "old\n", days)}
            self.expect([reason], None, main)
            self.expect([], {gates.LIST: LISTED}, main)
        self.expect(["entry 1 of .github/protected.toml was used"], {"tests.py": "new\n"}, {gates.LIST: LISTED + entry("tests.py", "new\n")})

    def test_an_entry_that_is_not_right(self):
        good, needs = entry("tests.py", "new\n"), "needs path, sha256, reason, last_day, and nothing else"
        bad = {good.replace(line, ""): needs for line in good.splitlines()[1:]} | {good + "more = 1\n": needs, good.replace("It has to be.", " "): needs}
        bad |= {re.sub("(last_day.*)", r"\1T00:00:00", good): needs, good.replace('sha256 = "', 'sha256 = "0'): "has a sha256 that is no SHA-256"}
        bad |= {entry("tests.py", "new\n", days=61): "has a last day that is more than 60 days away"}
        everything = {gates.LIST: LISTED + "".join(bad)}
        self.expect([f"entry {number} of {gates.LIST} {why}" for number, why in enumerate(bad.values(), 1)], everything)
        self.expect([self.CHANGED], {"tests.py": "new\n", gates.LIST: LISTED}, everything)  # and none of them allows anything

    def test_a_list_that_cannot_be_read_can_be_repaired(self):
        for text in "files = [", "files = 'tests.py'", "files = [1]", "file = ['tests.py']":
            self.expect([".github/protected.toml"], None, {gates.LIST: text})
            self.expect([], {gates.LIST: LISTED}, {gates.LIST: text})
        self.expect([f"'{name}' has changed, but first the list" for name in ("new.py", "tests.py")], {gates.LIST: LISTED, "tests.py": "new\n", "new.py": ""}, {gates.LIST: "files = ["})

    def test_a_name_in_the_list_that_would_protect_nothing(self):
        wrong = ["folder", "folder/", "/tests.py", "./tests.py", "folder/../tests.py"]
        listed = f"files = {json.dumps(wrong)}\n"
        self.expect([f"names '{name}', but git has no file" for name in wrong], {}, {gates.LIST: listed, "folder/a": "a\n"})

    def test_a_list_that_names_itself_can_still_change(self):
        itself = f'files = ["{gates.LIST}", "tests.py"]\n'
        self.expect([], {gates.LIST: itself + entry("tests.py", "new\n")}, {gates.LIST: itself})

    def test_the_list_itself_has_to_be_an_ordinary_file(self):
        empty = {gates.LIST: "files = []\n"}
        changes = (
            {gates.LIST: ("120000", LISTED)},
            {gates.LIST: ("100755", LISTED)},
            {gates.LIST: None, f"{gates.LIST}/inside": "x\n"},
        )
        for change in changes:
            self.expect(["has to be an ordinary file with mode 100644"], change, empty)

    def test_the_list_has_to_be_there(self):
        self.expect(["there is no .github/protected.toml"], None, {gates.LIST: None})

    def test_a_first_pull_request_can_bring_the_list(self):
        self.expect([], {gates.LIST: LISTED}, {gates.LIST: None})

    def test_a_path_twice_in_files_is_red(self):
        listed = 'files = ["tests.py", "tests.py", "scanner.toml"]\n'
        self.expect(["names 'tests.py' more than once in files"], {}, {gates.LIST: listed})

    def test_an_entry_for_a_path_that_is_not_in_files(self):
        for path, content in ("other.py", "new\n"), ("checks.toml", CHECKS + "# later\n"):
            self.expect(["is not in files"], {gates.LIST: LISTED + entry(path, content)})

    def test_the_same_entry_twice_is_red(self):
        listed = LISTED + entry("tests.py", "new\n") * 2
        self.expect(["entries 1 and 2 of .github/protected.toml have the same path and sha256"], {gates.LIST: listed})


class TheSharedRepository(Case):
    def shared(self, reasons, checks, main=()):
        GitHub.answers[f"/repos/{gates.SHARED}/rules/branches/main"] = rules(*OURS, "tests")
        self.expect(reasons, {"checks.toml": checks, gates.LIST: LISTED}, main, GITHUB_REPOSITORY=gates.SHARED)

    def test_a_check_that_is_gone_from_checks_toml(self):
        less = CHECKS.partition("[checks.b]")[0]
        self.shared(["'checks.toml' has lost ['b', 'b/test_b.T.test_1']. It is now: "], less)
        self.shared(["'checks.toml' has lost ['a', 'a/test_a.T.test_1', 'a/test_a.T.test_2', 'b', 'b/test_b.T.test_1']. It is now: gone"], None)
        self.shared(["'checks.toml' has lost ['a', "], "[checks")
        self.shared([], less, {gates.LIST: LISTED + entry("checks.toml", less)})
        self.expect([], {"checks.toml": less})  # another repository can have a file with this name

    def test_one_test_that_is_gone_from_checks_toml(self):
        self.shared(["'checks.toml' has lost ['a/test_a.T.test_2']"], CHECKS.replace(', "test_a.T.test_2"', ""))
        self.shared(["'checks.toml' has lost ['a/test_a.T.test_2']"], CHECKS.replace("test_a.T.test_2", "test_a.T.test_3"))

    def test_checks_toml_with_more(self): self.shared([], CHECKS + '[checks.c]\ntests = ["test_c.T.test_1"]\n')

    def test_an_entry_for_checks_toml_need_not_be_in_files(self):
        GitHub.answers[f"/repos/{gates.SHARED}/rules/branches/main"] = rules(*OURS, "tests")
        listed = LISTED + entry("checks.toml", CHECKS + "# later\n")
        self.expect([], None, {gates.LIST: listed}, GITHUB_REPOSITORY=gates.SHARED)
