#!/usr/bin/env python3
"""Does this repository call all shared checks, and does GitHub wait for them? It only reads. This is red:

1. .github/workflows/gates.yml is not caller.yml, byte for byte. COMMIT stands for the commit that this check was called
   with, and main of the shared repository has to have it. MACHINE stands for ubuntu-24.04, and in a private repository
   for one list like [self-hosted, linux].
2. The rules of main do not ask for a job of gates.yml, or they ask for a job that does not run for every pull request.
   Its workflow may have no filter for pull requests but branches with main alone, and types with the three that GitHub
   takes by itself. The job may have no if, and no job that it waits for may have one. A job inside of a called workflow,
   or one that gets its name from include or exclude in a matrix, is not found here, so main cannot ask for it.
3. A file has changed that may only change in two steps. .github/protected.toml names these files:

       files = ["tests.py", ".gitleaks.toml"]  # also one that is not there, so that nobody can just bring it

       [[change]]
       path = "tests.py"
       sha256 = "..."  # of the new content, as sha256sum says it, or the word gone
       reason = "One more folder is allowed."
       last_day = 2027-02-15  # at most 60 days away

   One pull request brings the entry. The next one changes the file and takes the entry away again. Only the base counts.
   The list itself can always change. In the shared repository a check or a test leaves checks.toml in the same two steps.

A pull request into another branch is red, because its result would still count when somebody turns it to main. Then
GitHub starts the workflow again, because caller.yml has the type edited.
"""

import datetime, functools, hashlib, http.client, itertools, json, os, re, subprocess, sys, tempfile, tomllib, urllib.request
from pathlib import Path

SHARED = "LordGnomish/.github"
GATES = ".github/workflows/gates.yml"
LIST = ".github/protected.toml"
FIELDS = {"path": str, "sha256": str, "reason": str, "last_day": datetime.date}
MOST_DAYS = 60
NO_FILE = "a link or a folder"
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
    """Every file of a commit, with its mode and the number that git has for its content."""
    listing = git("ls-tree", "-r", "-z", "--full-tree", commit).decode(errors="surrogateescape")
    return {path: (mode, number) for mode, number, path in re.findall(r"(\d+) \w+ (\w+)\t([^\0]+)\0", listing)}


@functools.cache
def content(number):
    return git("cat-file", "blob", number)


def read(files, path):
    """The content of a file. One that is gone has none."""
    return content(files[path][1]) if path in files else b""


def sha256(files, path):
    """The SHA-256 of a file, or the word gone. A link or a folder in its place gets neither, so no entry fits it."""
    if files.get(path, ("",))[0] in ("100644", "100755"):
        return hashlib.sha256(read(files, path)).hexdigest()
    return NO_FILE if path in files or any(other.startswith(f"{path}/") for other in files) else "gone"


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
    found, machine = read(head, GATES).decode(errors="surrogateescape"), "ubuntu-24.04"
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
    asked = set()
    for page in itertools.count(1):
        found, more = ask(f"/repos/{os.environ['GITHUB_REPOSITORY']}/rules/branches/main?per_page=100&page={page}", lambda rules: [
            check["context"] for rule in rules if rule["type"] == "required_status_checks" for check in rule["parameters"]["required_status_checks"]])
        asked.update(found)
        if not more:
            return asked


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
    """What may keep the workflow away from a pull request into main. Main alone does not, nor do types with the usual three."""
    usual = {"opened", "synchronize", "reopened"}
    return [name for name, value in (given or {}).items() if not (value == ["main"] if name == "branches" else name == "types" and usual <= {*value})]


def reasons(workflow, key):
    """Why a job does not run for every pull request."""
    on, waiting, seen = workflow["on"], [key], set()
    events = on if isinstance(on, dict) else dict.fromkeys([on] if isinstance(on, str) else on)
    if "pull_request" not in events:
        yield "its workflow is not for pull requests"
    elif found := filters(events["pull_request"]):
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
    for path in files:
        if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", path):
            try:
                done = subprocess.run([yq(), "-o=json"], input=read(files, path), capture_output=True, check=True)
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


def read_list(files):
    """The protected files, and the entries."""
    try:
        found = {"files": [], "change": []} | tomllib.loads(read(files, LIST).decode())
    except ValueError as error:
        raise Bad(f"{LIST} cannot be read: {error}") from error
    if len(found) > 2 or not all(isinstance(one, list) for one in found.values()) or not all(isinstance(path, str) for path in found["files"]):
        raise Bad(f"{LIST} has files = [...] and [[change]], and nothing else")
    return [path for path in found["files"] if path != LIST], found["change"]  # if it could name itself, nobody could bring an entry


def mistake(entry):
    """Why an entry does not count, in words, or nothing if it does."""
    today = datetime.datetime.now(datetime.UTC).date()
    if not isinstance(entry, dict) or {name: type(value) for name, value in entry.items()} != FIELDS or not entry["reason"].strip():
        return f"needs {', '.join(FIELDS)}, and nothing else"
    if not re.fullmatch("gone|[0-9a-f]{64}", entry["sha256"]):
        return "has a sha256 that is no SHA-256, and not the word gone"
    if entry["last_day"] < today:
        return "is over. Delete it"
    if entry["last_day"] > today + datetime.timedelta(days=MOST_DAYS):
        return f"has a last day that is more than {MOST_DAYS} days away"
    return None


def names_in_checks(files):
    """Every check in checks.toml, and every test with its check in front. If nobody can read them, there are none."""
    try:
        checks = tomllib.loads(read(files, "checks.toml").decode())["checks"]
        return {*checks, *(f"{name}/{test}" for name, check in checks.items() for test in check["tests"])}
    except (ValueError, KeyError, TypeError, AttributeError):
        return set()


def change_problems(base, head):
    """Has a protected file changed without an entry in the base?"""
    try:
        paths, entries = read_list(base)
        print(f"Protected: {paths}")
        changes = dict.fromkeys(paths, "is protected and has changed")
    except Bad:  # nobody knows what it protects, so a pull request may repair the list and change nothing else
        different = sorted(path for path, _ in base.items() ^ head.items() if path != LIST)
        entries, changes = [], dict.fromkeys(different, "has changed, but first the list of the base needs a repair")
    allowed = {(entry["path"], entry["sha256"]) for entry in entries if not mistake(entry)}
    if os.environ["GITHUB_REPOSITORY"] == SHARED and (lost := names_in_checks(base) - names_in_checks(head)):
        changes["checks.toml"] = f"has lost {sorted(lost)}"
    for path, what in changes.items():
        if (new := sha256(head, path)) != sha256(base, path) and (path, new) not in allowed:
            yield f"{path!r} {what}. It is now: {new}. In the base {LIST} has no good entry for that"


def entry_problems(head):
    """Does something stand in the list that is wrong, or not needed any more?"""
    paths, entries = read_list(head)
    for path in paths:
        if sha256(head, path) == NO_FILE or {"", ".", ".."} & {*path.split("/")}:
            yield f"{LIST} names {path!r}, but git has no file with such a name"
    for number, entry in enumerate(entries, 1):
        if why := mistake(entry):
            yield f"entry {number} of {LIST} {why}"
        elif sha256(head, entry["path"]) == entry["sha256"]:
            yield f"entry {number} of {LIST} was used. Delete it"


def main():
    ref, into = os.environ.get("GITHUB_REF", ""), os.environ.get("GITHUB_BASE_REF") or "main"
    # GitHub shows a pull request as if it were merged, so its base is the first parent. The base of main is main itself.
    red, base, head = [], files_of("HEAD^1" if ref.startswith("refs/pull/") else "HEAD"), files_of("HEAD")
    if not re.fullmatch(r"refs/(heads/main|pull/\d+/merge)", ref) or into != "main":
        red.append(f"this is only for main and for a pull request into it, and not for {ref!r} into {into!r}")
    for look in caller_problems(head), job_problems(head), change_problems(base, head), entry_problems(head):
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
