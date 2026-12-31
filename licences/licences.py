#!/usr/bin/env python3
"""Red when a library of this repository has a licence that is not on the list, or when nobody can say what its licence is.

lock_files.py reads the lock files that git has in HEAD, and asks osv-scanner about them. Nobody knows the licence of a
library that comes from somewhere else than crates.io, npm or PyPI, because osv-scanner speaks about its namesake there.
There are other files with libraries at which nobody looks yet, so each of them is red.

The exceptions stand in .github/licences.toml:

    [[library]]
    lock = "crates/Cargo.lock"
    name = "strange"
    version = "0.2.3"
    licence = "GPL-3.0-only"  # or UNKNOWN, or "UNKNOWN, from git+https://example.com/strange#1111" with exactly this place
    reason = "Only a tool for the tests. Nothing of it goes out."
    waits_until = 2027-01-20

    [[file]]
    path = "MODULE.bazel.lock"
    sha256 = "..."  # of exactly this content
    reason = "Looked through by hand: the rules of Bazel and nothing else."
    waits_until = 2027-01-20

An entry is for exactly this and for nothing else. It counts only when exactly the same one stands in the base too. So
nobody brings a library and excuses it in one step: the entry comes first, in a pull request of its own. While nothing
needs it, it waits until its day, and that is at most 30 days away. After that it is red until somebody deletes it.
"""

import argparse
import datetime
import hashlib
import os
import re
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True  # nothing may lie beside the files that checks.toml names
sys.path.append(str(Path(__file__).resolve().parent))  # python3 -I leaves this folder out
import lock_files

LIST = ".github/licences.toml"
THINGS = {"library": ["lock", "name", "version", "licence"], "file": ["path", "sha256"]}  # what an entry is for
# MPL-2.0 is on the list because it asks only that changed files of the library itself
# stay open, and we change none.
LICENCES = [
    "Apache-2.0",
    "MIT",
    "MIT-0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "ISC",
    "Zlib",
    "0BSD",
    "CC0-1.0",
    "Unlicense",
    "Unicode-3.0",
    "BSL-1.0",
    "MPL-2.0",
]


def git(*words):
    return subprocess.run(["git", *words], check=True, stdout=subprocess.PIPE).stdout.decode(errors="backslashreplace")


def content(path):
    """What git has in HEAD, as the bytes that it is."""
    return subprocess.run(["git", "cat-file", "blob", f"HEAD:{path}"], check=True, stdout=subprocess.PIPE).stdout


def thing(kind, entry):
    """What an entry is for. Another form is a ValueError."""
    fields = [*THINGS[kind], "reason", "waits_until"]
    if not isinstance(entry, dict) or sorted(entry) != sorted(fields):
        raise ValueError(f"an entry of [[{kind}]] has {', '.join(fields)} and nothing else, and not {entry}")
    if type(entry["waits_until"]) is not datetime.date:  # for isinstance a date with a time is a date, too
        raise ValueError(f"waits_until has to be a day: {entry}")
    if not all(isinstance(entry[field], str) and entry[field].strip() for field in fields[:-1]):
        raise ValueError(f"everything but waits_until has to be a text with something in it: {entry}")
    return kind, *(entry[field] for field in THINGS[kind])


def read_list(commit):
    """The entries in this commit, each one under what it is for, and why the list is not right. Then it has no entry."""
    done = subprocess.run(["git", "cat-file", "blob", f"{commit}:{LIST}"], capture_output=True, check=False)
    entries = {}
    try:
        for kind, found in tomllib.loads(done.stdout.decode()).items():  # when there is no list, this is empty
            if kind not in THINGS or not isinstance(found, list):
                raise ValueError(f"it has [[library]] and [[file]], and not {kind}")
            for entry in found:
                if (what := thing(kind, entry)) in entries:
                    raise ValueError(f"two entries are for {' '.join(what[1:])}")
                entries[what] = entry
    except (ValueError, RecursionError) as why:
        return {}, str(why)
    return entries, None


def is_strange(licence):
    """Does none of the licences on the list stand in this one as a whole word? Then it is not good, whatever osv-scanner says."""
    return not set(re.split(r"[\s()]+", licence)) & set(LICENCES)


def needs(others, known):
    """Everything that is red without an exception: what the entry has to be for, and the sentence."""
    for path, inside in others.items():
        checksum = hashlib.sha256(inside).hexdigest()
        yield ("file", path, checksum), f"{path}: nobody looks at the licences in such a file yet. Its SHA-256 is {checksum}"
    for lock, libraries in known.items():
        for one in libraries:
            what, name = ("library", lock, one.name, one.version), f"{one.name} {one.version}"
            if one.where is not None:
                sentence = f"{lock}: {name} comes from somewhere else ({one.where}), so nobody knows its licence"
                yield (*what, f"UNKNOWN, from {one.where}"), sentence  # another place is another library
            elif not one.licences or "UNKNOWN" in one.licences + one.violations:
                yield (*what, "UNKNOWN"), f"{lock}: nobody knows the licence of {name}"
            for licence in [*one.violations, *filter(is_strange, one.licences)]:
                if licence != "UNKNOWN":
                    yield (*what, licence), f"{lock}: {name} has the licence {licence}, and that is not on the list"


def judge(needed, entries, base):
    """The sentences that stay red, because no entry is for them, or because it does not count yet."""
    for what, sentence in needed.items():
        if what not in entries:
            yield sentence
        elif entries[what] != base.get(what):
            yield f"{sentence}. The entry for it is new here. It counts as soon as the base has it"


def waiting(entries):
    """For each of these entries that nothing needs: whether it is red, and the sentence."""
    today = datetime.date.today()
    for what, entry in entries.items():
        until, name = entry["waits_until"], f"{LIST}: the entry for {' '.join(what[1:])}"
        if until < today:
            yield True, f"{name} is not needed. Delete it"
        elif until > today + datetime.timedelta(days=30):
            yield True, f"{name} may wait for 30 days at most"
        else:
            yield False, f"{name} waits until {until}"


def summary(lock, libraries):
    count = Counter(licence for one in libraries for licence in set(one.licences) or {"UNKNOWN"})
    return ", ".join([f"{lock}: {len(libraries)} libraries", *(f"{licence} {number}" for licence, number in sorted(count.items()))])


def show(line):
    """Prints a line as it is meant. A name in it can come from anywhere, and it brings no line, no colour and no command."""
    line = "".join(sign if sign.isprintable() else ascii(sign)[1:-1] for sign in line)
    print(line.replace("##[", "## [").replace("::", ": :"))  # GitHub takes both for the beginning of a command


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scanner", default=lock_files.ADDRESS, help="only for the tests")
    parser.add_argument("--sha256", default=lock_files.CHECKSUM, help="only for the tests")
    given = parser.parse_args()
    paths = git("ls-tree", "-r", "-z", "--name-only", "--full-tree", "HEAD").split("\0")
    locks, others = ({path: content(path) for path in some} for some in lock_files.sort_files(paths))
    known, red = lock_files.look_at(locks, LICENCES, given.scanner, given.sha256)
    lines = [] if locks or others else ["no lock file, so no library"]
    entries, why = read_list("HEAD")
    if why is not None:
        red.append(f"{LIST} is not right: {why}")
    # GitHub shows a pull request as if it were merged, so there the base is the first parent. The base of main is main itself.
    base, _ = read_list("HEAD^1" if os.environ.get("GITHUB_REF", "").startswith("refs/pull/") else "HEAD")
    needed = dict(needs(others, known))
    red += judge(needed, entries, base)
    nobody_knows = {("library", lock) for lock in locks if lock not in known}
    for is_red, sentence in waiting({what: one for what, one in entries.items() if what not in needed and what[:2] not in nobody_knows}):
        (red if is_red else lines).append(sentence)
    lines += [summary(lock, libraries) for lock, libraries in known.items()]
    if known:
        lines.append(f"osv-scanner {lock_files.VERSION}, SHA-256 {given.sha256}")
    for line in [*(f"RED: {one}" for one in red), *lines]:
        show(line)
    return bool(red)


if __name__ == "__main__":
    sys.exit(main())
