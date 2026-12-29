#!/usr/bin/env python3
"""Does this repository call all shared checks? It only reads. This is red:

.github/workflows/gates.yml is not caller.yml, byte for byte. COMMIT stands for the commit that this check was called
with, and main of the shared repository has to have it. MACHINE stands for ubuntu-24.04, and in a private repository
for one list like [self-hosted, linux].

A pull request into another branch is red, because its result would still count when somebody turns it to main. After
that, close it and open it again.
"""

import functools, http.client, itertools, json, os, re, subprocess, sys, urllib.request
from pathlib import Path

SHARED = "LordGnomish/.github"
GATES = ".github/workflows/gates.yml"
GITHUB = "https://api.github.com"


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


def main():
    ref, into = os.environ.get("GITHUB_REF", ""), os.environ.get("GITHUB_BASE_REF") or "main"
    red, head = [], files_of("HEAD")
    if not re.fullmatch(r"refs/(heads/main|pull/\d+/merge)", ref) or into != "main":
        red.append(f"this is only for main and for a pull request into it, and not for {ref!r} into {into!r}")
    try:
        for why in caller_problems(head):
            red.append(why)
    except Bad as why:
        red.append(why)
    for why in red:
        print(f"RED: {why}")
    return bool(red)


if __name__ == "__main__":
    sys.exit(main())
