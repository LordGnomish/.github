#!/usr/bin/env python3
"""Looks for secrets in every commit of a repository. Red means that a person has to look.

In an action GitHub says which commits. By hand it goes like this:

    check.py --commits main my-branch       the whole history of main, and what my-branch brings
    check.py --commits main main            only the whole history of main
    --archive FILE                          takes gitleaks from a file that is there already

What was found and is harmless gets an entry in .github/known-examples.toml, with exactly these four fields:

    [[example]]
    rule = "github-pat"
    path = "tests/test_login.py"
    sha256 = "..."  # of the value alone: printf %s 'the value' | sha256sum. For a .p12 file: of the whole file.
    origin = "Invented for the test of the login."

Only an invented value gets an entry, because the checksum of a real password can be guessed. A real value is made
worthless, and the owner decides what happens to the history. An entry is for what the base has already. What a pull
request brings is always red, in each of its commits and in the whole change, even with an entry. Whoever needs an
invented value builds it out of two parts. Whether an entry tells the truth, somebody else has to see in the pull request.

gitleaks looks at the content of files. It does not look at their names, at the text of commits, or into archives.
Errors of git and gitleaks are not shown, because they could quote a value. Only their number is.
"""

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
from collections import Counter
from pathlib import Path
from typing import NamedTuple

VERSION = "8.30.1"
SHA256 = "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb"
URL = f"https://github.com/gitleaks/gitleaks/releases/download/v{VERSION}/gitleaks_{VERSION}_linux_x64.tar.gz"
LIST = ".github/known-examples.toml"

# If git fails half-way, gitleaks still says "no leaks found" and ends with 0. So it gets one more commit to see. This
# commit comes last, because it is from 1970, and gitleaks always reports its file. If not, it has not read everything.
END = b"commit refs/heads/end\ncommitter end <end@example.com> 0 +0000\ndata 0\nM 644 inline end.p12\ndata 3\nend\n"


class Problem(Exception):
    """Why nobody can say that all is well."""


class Finding(NamedTuple):
    commit: str
    key: tuple  # what an entry has to name: the rule, the path and the checksum of the value
    place: str  # exactly where, in words
    value: str


def run(*command, folder, given=None):
    """Runs a program. It gets no variable but PATH, because git and gitleaks take orders from many of them."""
    done = subprocess.run(command, cwd=folder, env={"PATH": os.environ["PATH"]}, input=given, capture_output=True, check=False)
    if done.returncode:
        raise Problem(f"{Path(command[0]).name} {command[1]} ended with the error {done.returncode}.")
    return done


def git(folder, *words, given=None):
    return run("git", *words, folder=folder, given=given).stdout.decode().strip()


def unpack(archive, folder):
    """The program gitleaks, but only if the archive is the one that we know."""
    data = Path(archive).read_bytes() if archive else urllib.request.urlopen(URL, timeout=60).read()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise Problem("The archive of gitleaks has another checksum, so it does not start.")
    program = folder / "gitleaks"
    with tarfile.open(fileobj=io.BytesIO(data)) as packed:
        program.write_bytes(packed.extractfile("gitleaks").read())
    program.chmod(0o700)
    return program


def from_github():
    """The base and the head of this run."""
    event, ref, commit = (os.environ.get(f"GITHUB_{name}") for name in ("EVENT_NAME", "REF", "SHA"))
    if event == "pull_request":
        return f"{commit}^1", commit  # GitHub has merged the pull request for this run, and the first parent is the base
    if event in ("push", "schedule", "workflow_dispatch") and ref == "refs/heads/main":
        return commit, commit
    raise Problem("From GitHub this check only knows a pull request and main. By hand it needs --commits.")


def borrow(repository, folder):
    """An empty repository that borrows the commits of the real one, and has the last commit of ours.

    No file, no attribute and no setting of the real one is in there, so none can change what gitleaks looks at.
    """
    if git(repository, "rev-parse", "--is-shallow-repository") == "true":
        raise Problem("The history was cut off (a shallow clone). The checkout needs fetch-depth: 0.")
    kind, objects = git(repository, "rev-parse", "--show-object-format", "--path-format=absolute", "--git-path", "objects").split("\n")
    git(folder.parent, "init", "--quiet", f"--object-format={kind}", folder)
    (folder / ".git/objects/info/alternates").write_text(objects + "\n")
    git(folder, "fast-import", "--quiet", given=END)


def examples(history, commit):
    """What the list excuses, and which entry does it. Everything in it has to be clear, because it could hide something."""
    if not git(history, "ls-tree", commit, LIST):
        return {}
    try:
        content = tomllib.loads(git(history, "cat-file", "blob", f"{commit}:{LIST}"))
    except ValueError:
        raise Problem(f"{LIST} is not right TOML in UTF-8.") from None
    entries = content.pop("example", [])
    if content or not isinstance(entries, list):
        raise Problem(f"{LIST} may have nothing but [[example]].")
    excused = {}
    for number, entry in enumerate(entries, 1):
        match entry:
            case {"rule": str(rule), "path": str(path), "sha256": str(checksum), "origin": str(origin), **more} if not more and " " in origin.strip():
                excused[rule, path, checksum] = f"entry {number}: {rule!r} in {path!r}"
            case _:
                raise Problem(f"Entry {number} of {LIST} needs rule, path, sha256 and origin, and nothing else. The origin is a sentence that says where the invented value comes from.")
    return excused


def findings(gitleaks, history, base, head, whole):
    """All that gitleaks finds in these commits and in everything before them."""
    how = "-m --text --no-renames"  # merges count, a file that is not text counts, and a file that was moved is a new one
    done = run(gitleaks, "git", "--no-banner", "--log-level=error", "--ignore-gitleaks-allow", "--exit-code=0", "--report-format=json", "--report-path=-", f"--log-opts={how} {base} {head} {whole} end", folder=history)
    found, end = json.loads(done.stdout or "[]"), git(history, "rev-parse", "end")
    if done.stderr or all(one["Commit"] != end for one in found):
        raise Problem("gitleaks has not read everything.")
    return [finding(history, one, whole) for one in found if one["Commit"] != end]


def finding(history, one, whole):
    commit, path, rule, value = one["Commit"], one["File"], one["RuleID"], one["Secret"]
    # A rule that only knows the name of a file gives no value. Then the content of the file is the value.
    secret = value.encode() or run("git", "cat-file", "blob", f"{commit}:{path}", folder=history).stdout
    place = f"{rule} in {path!r}, line {one['StartLine']}, {'in the whole change' if commit == whole else 'commit ' + commit}, column {one['StartColumn']}"
    return Finding(commit, (rule, path, hashlib.sha256(secret).hexdigest()), place, value)


def wrong(found, entries, in_base, brought):
    """What makes the check red: the reason, and the places."""
    return {
        "New. Take it out of the commits, and make it worthless if it is real. No entry can excuse it:":
            [one.place for one in found if one.key not in in_base or one.place in brought],
        f"In the history of the base, without an entry in {LIST}. An invented value gets one. A real one is made worthless, and the owner decides about the history:":
            [one.place for one in found if one.key in in_base and one.key not in entries],
        "Entries that fit no finding in the history of the base:":
            [name for key, name in entries.items() if key not in in_base],
    }


def check(commits, archive, folder):
    """Prints what was looked at and what is wrong, and says whether something is wrong."""
    gitleaks, here, history = unpack(archive, folder), Path.cwd(), folder / "history"
    borrow(here, history)
    base, head = (git(here, "rev-parse", f"{name}^{{commit}}") for name in commits or from_github())
    before = set(git(history, "rev-list", base).split())
    new = set(git(history, "rev-list", head).split()) - before
    entries = examples(history, head)
    # The whole change as one commit on top of the base. So it does not matter which way something came in.
    whole = git(history, "-c", "user.name=x", "-c", "user.email=x@example.com", "commit-tree", f"{head}^{{tree}}", "-p", base, "-m", "x")
    found = findings(gitleaks, history, base, head, whole)
    in_base = {one.key for one in found if one.commit in before}
    # A merge is compared with each of its parents. What it only carries on is missing in one of these comparisons.
    parents = {one: more for one, *more in map(str.split, git(history, "rev-list", "--parents", head).split("\n"))} | {whole: []}
    times = Counter(one.place for one in found)
    brought = {one.place for one in found if one.commit not in before and times[one.place] >= len(parents[one.commit])}
    red = wrong(found, entries, in_base, brought)

    used = [name for key, name in entries.items() if key in in_base]
    lines = [f"gitleaks {VERSION} has looked at {len(before | new)} commits, {len(new)} of them new.", "These entries were used:", *(used or ["none"])]
    for reason, places in red.items():
        if places:
            lines += [f"RED: {reason}", *sorted(set(places))]
    text = "\n".join(lines)
    for one in found:
        text = text.replace(one.value or "\0", "***")  # somebody may have put the value into the name of a file
    print(text)
    return any(red.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--commits", nargs=2, metavar=("BASE", "HEAD"))
    parser.add_argument("--archive", metavar="FILE")
    asked = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        try:
            return check(asked.commits, asked.archive, Path(folder))
        except (Problem, OSError) as problem:
            print(f"RED: {problem}")
            return True


if __name__ == "__main__":
    sys.exit(main())
