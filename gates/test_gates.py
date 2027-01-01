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
OURS, TESTS = ["size","secrets","workflows","known-holes","licences","tests-stay","documents","gates"], ".github/workflows/tests.yml"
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
