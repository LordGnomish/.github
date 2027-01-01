#!/usr/bin/env python3
"""Does this repository call all shared checks, and does GitHub wait for them? It only reads. This is red:

1. .github/workflows/gates.yml is not caller.yml, byte for byte, or it is no ordinary file (100644). COMMIT stands for the
   commit that this check was called with, and main of the shared repository has to have it. MACHINE stands for
   ubuntu-24.04 in a public repository. In a private one it is a list like [self-hosted, linux], with at least one word
   after self-hosted. The list in the base counts. Another list needs an entry for gates.yml in the base, with the
   SHA-256 of exactly the new file. If the base names no machines, such an entry is always needed; the new list or the
   default [self-hosted, linux] cannot replace it on their own. The first gates.yml comes in the pull request after its
   entry.
2. A job of another workflow in a private repository runs for pull requests, itself or through workflow_call, and not on
   the machines of gates.yml. A job of another workflow that runs then and uses a workflow from somewhere else is red
   too, because its machines cannot be seen here. A uses beginning with ./ is in this repository. For a public
   repository neither machine rule applies. Which machines a job may name at all is looked at in workflows/.
3. The rules of main do not ask for a job of gates.yml, or they ask for a job that does not run for every pull request.
   Only GitHub Actions (integration_id 15368) may say that it was good, and only one job may have its name. Its workflow
   may have no filter for pull requests but branches with main alone, and types with the three that GitHub takes by
   itself. The job may have no if and no continue-on-error, and no job that it waits for may have one. A step of such a
   job, or of a job that it waits for, may not have continue-on-error either, whatever its value is; the message counts
   steps from 1. A step may have an if only when it runs in every good run: always(), !cancelled(), or
   !cancelled() && steps.ID.outcome == 'success' with the id of an earlier step. The one in gates.yml is not looked at,
   because every byte of that file is. A job inside of a called workflow, or one that gets its name from include or
   exclude in a matrix, is not found here, so main cannot ask for it.
   When main asks for a job, it also has to ask for every name of every job it waits for, directly or indirectly, because a
   skipped job counts as passed.
4. A file has changed that may only change in two steps. .github/protected.toml names these files:

       files = ["tests.py", ".gitleaks.toml"]  # also one that is not there, so that nobody can just bring it

       [[change]]
       path = "tests.py"
       sha256 = "..."  # of the new content, as sha256sum says it, or the word gone, or the word free
       reason = "One more folder is allowed."
       last_day = 2027-02-15  # at most 60 days away

   One pull request brings the entry. The next one changes the file and takes the entry away again. Only the base counts.
   A path leaves the list in the same two steps, with the word free. Everything else in the list can always change. The
   mode of a protected file never changes. In the shared repository a check or a test leaves checks.toml in two steps too.
   In the new commit the list itself has to be an ordinary file with mode 100644, not a link, folder or executable, and it
   has to be there and to name a path besides its own. A path may occur only once in files. An entry needs a path in files, except for gates.yml, and also
   checks.toml in the shared repository. Two entries with the same path and sha256 are red. A list missing from the base
   protects nothing, so the first pull request can bring it.

5. What lies here is not what the event is about. Before anything else it says which commit, which tree and which parents it
   has looked at. The commit has to be the one of the event. For a pull request the number, the head and the name of the
   base have to be the ones of the event too, and the commit has to be put together out of the newest main and this head.
   GitHub is asked for the newest main. What the event says about it does not count, because after a push that can still be
   the old one. When a pull request is turned to main, GitHub can go on showing it put together with the branch where it was
   before, and then nothing here has looked at main. When main has moved since, nothing here has looked at the newest one.
   Both are red until somebody pushes a commit that has the newest main in it, because then GitHub puts it together anew.
   For main itself the event has to be a push, the run of every day, or a change of the text of a pull request that is in
   already. When one of these is not right, nothing else is looked at.
   Main can move after this has run, too. So the rules of main have to ask that its newest commit is in the branch before it
   can go in. When they ask for jobs and not for that, this is red.

caller.yml is only for pull requests into main. A part that goes into another branch first has no result of these jobs
there, so none can count too early. When somebody turns it to main, GitHub starts the workflow, because caller.yml has the
type edited. Where it runs for another branch all the same, it is red.
"""

import collections, datetime, functools, hashlib, http.client, itertools, json, os, re, subprocess, sys, tempfile, tomllib, urllib.request
from pathlib import Path

SHARED = "LordGnomish/.github"
GATES = ".github/workflows/gates.yml"
LIST = ".github/protected.toml"
FIELDS = {"path": str, "sha256": str, "reason": str, "last_day": datetime.date}
MODES = {"100644", "100755"}
# The only forms of an if with which a step runs in every good run. A blank may stand between two words and never inside of one.
OUTCOME = r"\s*&&\s*steps\.(?P<id>[A-Za-z_][\w-]*)\.outcome\s*==\s*'success'"
ALWAYS = re.compile(rf"\s*(always\(\s*\)|!\s*cancelled\(\s*\)({OUTCOME})?)\s*", re.ASCII)
Job = collections.namedtuple("Job", "path key text events reasons names needs")  # the names are what GitHub calls it
MOST_DAYS = 60
NO_FILE = "a link or a folder"
GITHUB = "https://api.github.com"
YQ = "https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_amd64"  # the same one as in workflows/
YQ_SHA256 = "6e92be74575f4a03255b0aff9f7fcba37071a26c955387d4f62ca21ed4e190e9"
FOLDER = tempfile.TemporaryDirectory(prefix="gates-")  # it goes away at the end


class Bad(Exception):
    """Why this is red, in words."""


def git(*words):
    """What git says. Something that was put in the place of a commit, a tree or a file with git replace does not count."""
    done = subprocess.run(["git", *words], env=os.environ | {"GIT_NO_REPLACE_OBJECTS": "1"}, capture_output=True, check=False)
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
    if files.get(path, ("",))[0] in MODES:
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


def machine_of(base, head, private):
    """What has to stand in gates.yml for MACHINE. In a private repository the base says it."""
    def named(files):
        text = read(files, GATES).decode(errors="surrogateescape") if GATES in files else ""
        found = re.search(r"\[self-hosted(?:, [\w.-]+)+\]", text, re.ASCII)
        return found and found[0]
    if not private:
        return "ubuntu-24.04"
    if (GATES, sha256(head, GATES)) in allowed_by(base):
        return named(head) or "[self-hosted, linux]"
    if old := named(base):
        return old
    raise Bad("the base names no machines, so gates.yml needs an entry")


def caller_problems(head, machine):
    """Is gates.yml the file that it has to be?"""
    # GitHub puts an action into a folder that has the name of its commit. In here it leaves GITHUB_ACTION_REF empty.
    commit = Path(os.environ["GITHUB_ACTION_PATH"]).parent.name
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise Bad(f"gates/ was called with {commit!r}, and not with a full commit")
    if GATES not in head:
        raise Bad(f"there is no {GATES}")
    found = read(head, GATES).decode(errors="surrogateescape")
    if head[GATES][0] != "100644":
        yield f"{GATES} has mode {head[GATES][0]}, and it has to be 100644"
    if machine is None:
        return
    right = Path(__file__).with_name("caller.yml").read_bytes().decode().replace("COMMIT", commit).replace("MACHINE", machine)
    for number, (line, wanted) in enumerate(itertools.zip_longest(found.split("\n"), right.split("\n")), 1):
        if line != wanted:
            yield f"{GATES} is not caller.yml of {commit}. Line {number} is {line!r}, and it has to be {wanted!r}"
            break
    status, _ = ask(f"/repos/{SHARED}/compare/{commit}...main", lambda answer: answer["status"])
    if status not in ("ahead", "identical"):  # that is what GitHub says about main if it has the commit
        yield f"main of {SHARED} does not have the commit {commit}"


def asked_jobs():
    """The contexts that main asks for, those whose integration_id is not GitHub Actions, and whether a branch needs the newest main."""
    asked, wrong, newest = set(), [], False
    for page in itertools.count(1):
        found, more = ask(f"/repos/{os.environ['GITHUB_REPOSITORY']}/rules/branches/main?per_page=100&page={page}", lambda rules: [
            (check["context"], check.get("integration_id"), rule["parameters"].get("strict_required_status_checks_policy") is True)
            for rule in rules if rule["type"] == "required_status_checks" for check in rule["parameters"]["required_status_checks"]])
        asked.update(name for name, _, _ in found)
        wrong.extend((name, number) for name, number, _ in found if number != 15368)
        newest = newest or any(strict for _, _, strict in found)
        if not more:
            return asked, wrong, newest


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
    if "uses" in job:
        return  # only the jobs inside of the called workflow have names
    if not isinstance(matrix, dict) or not all(isinstance(values, list) for values in matrix.values()):
        return  # only GitHub can work these out
    if {"include", "exclude"} & matrix.keys():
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


def bad_if(given, earlier):
    """Can this if keep a step away although everything before it was good?"""
    if not isinstance(given, str):
        return True
    inside = re.fullmatch(r"\s*\$\{\{(.*)\}\}\s*", given, re.DOTALL)
    found = ALWAYS.fullmatch(inside[1] if inside else given)
    return found is None or found["id"] is not None and found["id"] not in earlier


def chain(workflow, key):
    """The key of a job and of every job it waits for, directly or indirectly, each one once."""
    waiting, seen = [key], set()
    while waiting:
        if (one := waiting.pop()) not in seen:
            seen.add(one)
            yield one
            needs = workflow["jobs"][one].get("needs") or []
            waiting += [needs] if isinstance(needs, str) else needs


def reasons(workflow, events, key, look_at_steps=True):
    """Why a job does not run for every pull request."""
    if "pull_request" not in events:
        yield "its workflow is not for pull requests"
    elif found := filters(events["pull_request"]):
        yield f"its workflow has a filter for pull requests: {found}"
    for one in chain(workflow, key):
        job = workflow["jobs"][one]
        if "if" in job:
            yield f"the job {one!r} has an if"
        if "continue-on-error" in job:
            yield f"the job {one!r} has continue-on-error"
        earlier = []
        for number, step in enumerate(job.get("steps") or [], 1):
            if isinstance(step, dict):
                if "continue-on-error" in step:
                    yield f"step {number} of the job {one!r} has continue-on-error"
                if look_at_steps and "if" in step and bad_if(step["if"], earlier):
                    yield f"step {number} of the job {one!r} has an if that can keep it away"
                earlier.append(step.get("id"))


def jobs_of(files):
    """Every job of every workflow."""
    for path in files:
        if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", path):
            try:
                done = subprocess.run([yq(), "-o=json"], input=read(files, path), capture_output=True, check=True)
                workflow = json.loads(done.stdout)
                on = workflow["on"]
                events = on if isinstance(on, dict) else dict.fromkeys([on] if isinstance(on, str) else on)
                for key, job in workflow["jobs"].items():
                    needs = [(one, list(names(one, workflow["jobs"][one]))) for one in list(chain(workflow, key))[1:]]
                    yield Job(
                        path, key, job, events, list(reasons(workflow, events, key, path != GATES)), list(names(key, job)), needs
                    )
            except (subprocess.CalledProcessError, ValueError, KeyError, TypeError, AttributeError) as error:
                raise Bad(f"{path!r} is no workflow that can be read here: {error!r}") from error


def needs_problems(job, name, asked):
    """Why main does not ask for every job that this one waits for."""
    for key, their_names in job.needs:
        if not their_names:
            yield (
                f"the rules of main ask for {name!r} in {job.path!r}, but it waits for the job {key!r}, "
                "and nobody can know its names here, so they cannot ask for it"
            )
        elif missing := sorted(set(their_names) - asked):
            yield (
                f"the rules of main ask for {name!r} in {job.path!r}, but it waits for the job {key!r}, "
                f"and they do not ask for {missing}"
            )


def job_problems(head, machine):
    """Do required checks have the right origin, one job, a full run, and a safe machine?"""
    asked, wrong, newest = asked_jobs()
    jobs = list(jobs_of(head))
    called = [(job.path, name, job.reasons) for job in jobs for name in job.names]
    print(f"The rules of main ask for {sorted(asked)}")
    for name, number in wrong:
        yield f"the rules of main name {name!r}, but its integration_id is {number!r}, and not 15368"
    if asked and not newest:
        yield "the rules of main let in a branch without the newest main (strict_required_status_checks_policy)"
    if missing := {name for path, name, _ in called if path == GATES} - asked:
        yield f"the rules of main do not ask for {sorted(missing)}, but {GATES} has them"
    if missing := asked - {name for _, name, _ in called}:
        yield f"the rules of main ask for {sorted(missing)}, but no workflow has them"
    places = {}
    for path, name, _ in called:
        places.setdefault(name, []).append(path)
    for name in sorted(asked & places.keys()):
        if len(places[name]) > 1:
            yield f"the rules of main ask for {name!r}, but it has more than one job in {places[name]}"
    for path, name, why in called:
        if name in asked and why:
            yield f"the rules of main ask for {name!r} in {path!r}, but {' and '.join(why)}"
    for job in jobs:
        for name in dict.fromkeys(job.names):
            if name in asked:
                yield from needs_problems(job, name, asked)
    if machine and machine.startswith("["):
        for job in jobs:
            for_pull_requests = {"pull_request", "workflow_call"} & {*job.events}
            uses = job.text.get("uses")
            if job.path != GATES and for_pull_requests and isinstance(uses, str) and not uses.startswith("./"):
                yield f"{job.path!r} job {job.key!r} runs for pull requests, but calls a workflow from somewhere else: {uses!r}"
            asked = job.text.get("runs-on")
            if job.path != GATES and asked and for_pull_requests and asked != machine[1:-1].split(", "):
                yield f"{job.path!r} job {job.key!r} runs for pull requests, but not on {machine}, the machines of {GATES}"


def read_list(files, keep_self=False):
    """The protected files, and the entries. Normally the list cannot protect itself."""
    try:
        found = {"files": [], "change": []} | tomllib.loads(read(files, LIST).decode())
    except ValueError as error:
        raise Bad(f"{LIST} cannot be read: {error}") from error
    if len(found) > 2 or not all(isinstance(one, list) for one in found.values()) or not all(isinstance(path, str) for path in found["files"]):
        raise Bad(f"{LIST} has files = [...] and [[change]], and nothing else")
    paths = found["files"] if keep_self else [path for path in found["files"] if path != LIST]
    return paths, found["change"]  # if it could protect itself, nobody could bring an entry


def mistake(entry):
    """Why an entry does not count, in words, or nothing if it does."""
    today = datetime.datetime.now(datetime.UTC).date()
    if not isinstance(entry, dict) or {name: type(value) for name, value in entry.items()} != FIELDS or not entry["reason"].strip():
        return f"needs {', '.join(FIELDS)}, and nothing else"
    if not re.fullmatch("gone|free|[0-9a-f]{64}", entry["sha256"]):
        return "has a sha256 that is no SHA-256, and not the word gone or free"
    if entry["last_day"] < today:
        return "is over. Delete it"
    if entry["last_day"] > today + datetime.timedelta(days=MOST_DAYS):
        return f"has a last day that is more than {MOST_DAYS} days away"
    return None


def allowed_by(base):
    """What the good entries of the base allow: a path, and the SHA-256 or the word that it may get."""
    try:
        return {(entry["path"], entry["sha256"]) for entry in read_list(base)[1] if not mistake(entry)}
    except Bad:
        return set()


def names_in_checks(files):
    """Every check in checks.toml, and every test with its check in front. If nobody can read them, there are none."""
    try:
        checks = tomllib.loads(read(files, "checks.toml").decode())["checks"]
        return {*checks, *(f"{name}/{test}" for name, check in checks.items() for test in check["tests"])}
    except (ValueError, KeyError, TypeError, AttributeError):
        return set()


def mode_problem(base, head, path):
    """An entry can allow content, but never a different mode of a regular file."""
    old = base[path][0] if path in base else "100644"
    new = head.get(path, ("",))[0]
    if old in MODES and new in MODES and old != new and sha256(base, path) != NO_FILE:
        return f"{path!r} has mode {new}, but it has to be {old}"
    return None


def change_problems(base, head):
    """Has a protected file changed or left the list without an entry in the base?"""
    allowed = allowed_by(base)
    try:
        paths, _ = read_list(base)
        protected = True
        print(f"Protected: {paths}")
        changes = dict.fromkeys(paths, "is protected and has changed")
    except Bad:  # nobody knows what it protects, so a pull request may repair the list and change nothing else
        different = sorted(path for path, _ in base.items() ^ head.items() if path != LIST)
        paths, protected = [], False
        changes = dict.fromkeys(different, "has changed, but first the list of the base needs a repair")
    if os.environ["GITHUB_REPOSITORY"] == SHARED and (lost := names_in_checks(base) - names_in_checks(head)):
        changes["checks.toml"] = f"has lost {sorted(lost)}"
    for path, what in changes.items():
        if protected and (why := mode_problem(base, head, path)):
            yield why
        if (new := sha256(head, path)) != sha256(base, path) and (path, new) not in allowed:
            yield f"{path!r} {what}. It is now: {new}. In the base {LIST} has no good entry for that"
    if protected:
        try:
            left = set(paths) - set(read_list(head)[0])
        except Bad:
            left = set()
        for path in dict.fromkeys(paths):
            if path in left and (path, "free") not in allowed:
                yield f"{path!r} has left the files of {LIST}. Its base entry needs sha256 = 'free'"


def entry_problems(head):
    """Does something stand in the list that is wrong, or not needed any more?"""
    if LIST not in head:
        if sha256(head, LIST) == NO_FILE:
            yield f"{LIST} has to be an ordinary file with mode 100644, but it is a folder"
        else:
            yield f"there is no {LIST}"
        return
    if head[LIST][0] != "100644":
        yield f"{LIST} has to be an ordinary file with mode 100644, but its mode is {head[LIST][0]}"
        if head[LIST][0] not in MODES:
            return
    paths, entries = read_list(head, keep_self=True)
    if not {*paths} - {LIST}:
        yield f"{LIST} protects nothing"
    for path, count in collections.Counter(paths).items():
        if count > 1:
            yield f"{LIST} names {path!r} more than once in files"
    for path in paths:
        if sha256(head, path) == NO_FILE or {"", ".", ".."} & {*path.split("/")}:
            yield f"{LIST} names {path!r}, but git has no file with such a name"
    seen = {}
    for number, entry in enumerate(entries, 1):
        if why := mistake(entry):
            yield f"entry {number} of {LIST} {why}"
            continue
        key = entry["path"], entry["sha256"]
        if key in seen:
            yield f"entries {seen[key]} and {number} of {LIST} have the same path and sha256"
            continue
        seen[key] = number
        if entry["sha256"] == "free" and entry["path"] not in paths:
            yield f"entry {number} of {LIST} was used. Delete it"
        elif entry["path"] not in paths and entry["path"] != GATES and not (
                os.environ["GITHUB_REPOSITORY"] == SHARED and entry["path"] == "checks.toml"):
            yield f"entry {number} of {LIST} names {entry['path']!r}, but that path is not in files"
        elif entry["sha256"] != "free" and entry["path"] in paths and sha256(head, entry["path"]) == entry["sha256"]:
            yield f"entry {number} of {LIST} was used. Delete it"


def full(number):
    """The full number of a commit. For anything else this is a TypeError."""
    return re.fullmatch("[0-9a-f]{40}", number)[0]


def what_lies_here(ref, into):
    """Says what lies here. When it is not what the event is about, this ends with a Bad."""
    commit, tree, *parents = git("rev-parse", "HEAD^{commit}", "HEAD^{tree}", "HEAD^@").decode().split()
    print(f"Looked at: commit {commit}, tree {tree}, parents {' and '.join(parents) or 'none'}")
    if not re.fullmatch(r"refs/(heads/main|pull/\d+/merge)", ref) or into != "main":
        raise Bad(f"this is only for main and for a pull request into it, and not for {ref!r} into {into!r}")
    if commit != os.environ.get("GITHUB_SHA"):
        raise Bad(f"the event is about another commit: {os.environ.get('GITHUB_SHA')!r}")
    kind = os.environ.get("GITHUB_EVENT_NAME")
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
        if ref == "refs/heads/main":
            # GitHub names main for a pull request that is in already, too, and somebody can still change its text
            if kind in ("push", "schedule") or kind == "pull_request" and event["pull_request"]["merged"] is True:
                return
            raise Bad(f"main is looked at after a push and every day, and not for {kind!r}")
        pull = event["pull_request"]
        named = kind, f"refs/pull/{event['number']}/merge", pull["base"]["ref"], full(pull["head"]["sha"])
        base, head = parents
    except (OSError, ValueError, KeyError, TypeError) as error:  # only the kind of error, because its text can have the whole event in it
        raise Bad(f"the event and the parents do not say which pull request this is: {type(error).__name__}") from error
    if named != ("pull_request", ref, "main", head):
        raise Bad(f"the event is about another pull request, another head or another base: {named}")
    newest, _ = ask(f"/repos/{os.environ['GITHUB_REPOSITORY']}/git/ref/heads/main", lambda answer: full(answer["object"]["sha"]))
    if base != newest:
        raise Bad(f"it is put together with {base}, and main is at {newest}. Push a commit that has the newest main in it, then GitHub puts it together anew")


def main():
    ref, into = os.environ.get("GITHUB_REF", ""), os.environ.get("GITHUB_BASE_REF") or "main"
    try:
        what_lies_here(ref, into)
    except (Bad, OSError) as why:
        print(f"RED: {why}")
        return True
    # GitHub shows a pull request as if it were merged, so its base is the first parent. The base of main is main itself.
    red, base, head = [], files_of("HEAD^1" if ref.startswith("refs/pull/") else "HEAD"), files_of("HEAD")
    try:
        machine = machine_of(base, head, is_private())
    except (Bad, OSError) as why:
        machine = None
        red.append(why)
    for look in caller_problems(head, machine), job_problems(head, machine), change_problems(base, head), entry_problems(head):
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
