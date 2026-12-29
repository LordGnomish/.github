#!/usr/bin/env python3
"""Does this repository call all shared checks, and does GitHub wait for them? It only reads. This is red:

1. .github/workflows/gates.yml is not caller.yml, byte for byte. COMMIT stands for the commit that this check was called
   with, and main of the shared repository has to have it. MACHINE stands for ubuntu-24.04, and in a private repository
   for one list like [self-hosted, linux].
2. The rules of main do not ask for a job of gates.yml, or they ask for a job that does not run for every pull request.
   Its workflow may have no filter for pull requests but these two: branches with main alone, and types with at least
   the three that GitHub takes by itself. The job may have no if, and no job that it waits for may have one. A job
   inside of a called workflow, or one that gets its name from include or exclude in a matrix, is not found here, so
   main cannot ask for it.

A pull request into another branch is red, because its result would still count when somebody turns it to main. When that
happens, GitHub starts the workflow once more, because caller.yml has the type edited.
"""

import functools, hashlib, http.client, itertools, json, os, re, subprocess, sys, tempfile, urllib.request
from pathlib import Path

SHARED = "LordGnomish/.github"
GATES = ".github/workflows/gates.yml"
GITHUB = "https://api.github.com"
YQ = "https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_amd64"  # the same one as in workflows/
YQ_SHA256 = "6e92be74575f4a03255b0aff9f7fcba37071a26c955387d4f62ca21ed4e190e9"
FOLDER = tempfile.TemporaryDirectory(prefix="gates-")  # it goes away at the end


class Bad(Exception):
    """Why this is red, in words."""


def git(*words):
    done = subprocess.run(["git", *words], capture_output=True, check=False)
    if done.returncode:
        raise Bad(f"git {words[0]} does not work: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def files_of(commit):
    """Every file of a commit, with the number that git has for its content."""
    listing = git("ls-tree", "-r", "-z", "--full-tree", commit).decode(errors="surrogateescape")
    return {path: number for number, path in re.findall(r"\d+ \w+ (\w+)\t([^\0]+)\0", listing)}


@functools.cache
def content(number):
    return git("cat-file", "blob", number)


def ask(address, wanted):
    """What we want from an answer of GitHub, and whether it has another page. If the answer is not whole, this is red."""
    place, token = os.environ.get("GITHUB_API_URL", GITHUB), os.environ.get("GITHUB_TOKEN")
    # Only a test has a GitHub of its own. In a real run GitHub sets both of these last, so no workflow can change them.
    if place != GITHUB and os.environ.get("GITHUB_ACTIONS") == "true":
        raise Bad(f"a real run asks only {GITHUB}, and not {place}")
    question = urllib.request.Request(place + address)
    if token:
        question.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(question, timeout=60) as answer:
            return wanted(json.loads(answer.read())), 'rel="next"' in answer.headers.get("Link", "")
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as error:
        raise Bad(f"GitHub gives no whole answer to {address}: {error!r}") from error


def is_private():
    """The event says it. For the run of every day GitHub does not promise that, so then it is asked."""
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    if repository := event.get("repository"):
        return repository["private"]
    return ask(f"/repos/{os.environ['GITHUB_REPOSITORY']}", lambda answer: answer["private"])[0]


def caller_problems(head):
    """Is gates.yml the file that it has to be?"""
    # GitHub puts an action into a folder that has the name of its commit. In here it leaves GITHUB_ACTION_REF empty.
    commit = Path(os.environ["GITHUB_ACTION_PATH"]).parent.name
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise Bad(f"gates/ was called with {commit!r}, and not with a full commit")
    if GATES not in head:
        raise Bad(f"there is no {GATES}")
    found, machine = content(head[GATES]).decode(errors="surrogateescape"), "ubuntu-24.04"
    if is_private():
        own = re.search(r"\[self-hosted(, [\w.-]+)*\]", found, re.ASCII)
        machine = own[0] if own else "[self-hosted, linux]"
    right = Path(__file__).with_name("caller.yml").read_bytes().decode().replace("COMMIT", commit).replace("MACHINE", machine)
    for number, (line, wanted) in enumerate(itertools.zip_longest(found.split("\n"), right.split("\n")), 1):
        if line != wanted:
            yield f"{GATES} is not caller.yml of {commit}. Line {number} is {line!r}, and it has to be {wanted!r}"
            break
    status, _ = ask(f"/repos/{SHARED}/compare/{commit}...main", lambda answer: answer["status"])
    if status not in ("ahead", "identical"):  # that is what GitHub says about main if it has the commit
        yield f"main of {SHARED} does not have the commit {commit}"


def asked_jobs():
    """What GitHub calls the jobs that the rules of main ask for. It answers in pages."""
    asked, page, more = [], 0, True
    while more:
        page += 1
        found, more = ask(f"/repos/{os.environ['GITHUB_REPOSITORY']}/rules/branches/main?per_page=100&page={page}", lambda rules: [
            check["context"] for rule in rules if rule["type"] == "required_status_checks" for check in rule["parameters"]["required_status_checks"]])
        asked += found
    return set(asked)


@functools.cache
def yq():
    """The program that reads YAML, fresh from its release."""
    with urllib.request.urlopen(YQ, timeout=60) as answer:
        program = answer.read()
    if hashlib.sha256(program).hexdigest() != YQ_SHA256:
        raise Bad("yq does not start, because it has another checksum")
    path = Path(FOLDER.name, "yq")
    path.write_bytes(program)
    path.chmod(0o700)
    return path


def names(key, job):
    """What GitHub calls a job: its name or its key. The values of a matrix come behind it, or where the name wants them."""
    name, matrix = str(job.get("name") or key), (job.get("strategy") or {}).get("matrix") or {}
    if not isinstance(matrix, dict) or not all(isinstance(values, list) for values in matrix.values()):
        return  # only GitHub can work these out
    for row in itertools.product(*matrix.values()):
        values = {field: value if isinstance(value, str) else json.dumps(value) for field, value in zip(matrix, row)}
        if "${{" in name:
            yield re.sub(r"\$\{\{\s*matrix\.([\w-]+)\s*\}\}", lambda word: values.get(word[1], word[0]), name)
        else:
            yield f"{name} ({', '.join(values.values())})" if values else name


def filters(given):
    """What may keep the workflow away from a pull request into main."""
    for name, value in (given or {}).items():
        takes_all = isinstance(value, list) and {"opened", "synchronize", "reopened"} <= set(value)
        if not (name == "types" and takes_all or name == "branches" and value == ["main"]):
            yield name


def reasons(workflow, key):
    """Why a job does not run for every pull request."""
    on, waiting, seen = workflow["on"], [key], set()
    events = on if isinstance(on, dict) else dict.fromkeys([on] if isinstance(on, str) else on)
    if "pull_request" not in events:
        yield "its workflow is not for pull requests"
    elif found := list(filters(events["pull_request"])):
        yield f"its workflow has a filter for pull requests: {found}"
    while waiting:
        if (one := waiting.pop()) not in seen:
            seen.add(one)
            if "if" in workflow["jobs"][one]:
                yield f"the job {one!r} has an if"
            needs = workflow["jobs"][one].get("needs") or []
            waiting += [needs] if isinstance(needs, str) else needs


def jobs_of(files):
    """Every job of every workflow: where it is, what GitHub calls it, and why it does not run for every pull request."""
    for path, number in files.items():
        if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", path):
            try:
                done = subprocess.run([yq(), "-o=json"], input=content(number), capture_output=True, check=True)
                workflow = json.loads(done.stdout)
                for key, job in workflow["jobs"].items():
                    for name in names(key, job):
                        yield path, name, list(reasons(workflow, key))
            except (subprocess.CalledProcessError, ValueError, KeyError, TypeError, AttributeError) as error:
                raise Bad(f"{path!r} is no workflow that can be read here: {error!r}") from error


def job_problems(head):
    """Do the rules of main ask for every job of gates.yml, and does every job that they ask for always run?"""
    asked, jobs = asked_jobs(), list(jobs_of(head))
    print(f"The rules of main ask for {sorted(asked)}")
    if missing := {name for path, name, _ in jobs if path == GATES} - asked:
        yield f"the rules of main do not ask for {sorted(missing)}, but {GATES} has them"
    if missing := asked - {name for _, name, _ in jobs}:
        yield f"the rules of main ask for {sorted(missing)}, but no workflow has them"
    for path, name, why in jobs:
        if name in asked and why:
            yield f"the rules of main ask for {name!r} in {path!r}, but {' and '.join(why)}"


def main():
    ref, into = os.environ.get("GITHUB_REF", ""), os.environ.get("GITHUB_BASE_REF") or "main"
    red, head = [], files_of("HEAD")
    if not re.fullmatch(r"refs/(heads/main|pull/\d+/merge)", ref) or into != "main":
        red.append(f"this is only for main and for a pull request into it, and not for {ref!r} into {into!r}")
    for look in caller_problems(head), job_problems(head):
        try:
            for why in look:
                red.append(why)
        except (Bad, OSError) as why:  # what stops one look does not stop the next one
            red.append(why)
    for why in red:
        print(f"RED: {why}")
    return bool(red)


if __name__ == "__main__":
    sys.exit(main())
