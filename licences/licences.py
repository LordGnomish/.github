#!/usr/bin/env python3
"""Red when a library of this repository has a licence that is not on the list, or when nobody can say what its licence is.

lock_files.py reads the lock files that git has in HEAD, and asks osv-scanner about them. Nobody knows the licence of a
library that comes from somewhere else than crates.io, npm or PyPI, because osv-scanner speaks about its namesake there.
In a Cargo.lock our own packages have no source, and nobody looks at their licence. When no Cargo.toml in the commit has
its name, such a package counts as one from somewhere else. So does each folder of our own in a package-lock.json (a
workspace of npm), because it has no address there: it needs a version and an entry.

There are other files with libraries at which nobody looks yet, so each of them is red. A manifest that names a library is
red when no lock file of its own has that library, and when nobody looks at its lock file yet. Whether the version fits is
not looked at here: cargo --locked and npm ci do that. The exceptions stand in .github/licences.toml:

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
import manifests

LIST = ".github/licences.toml"
THINGS = {"library": ["lock", "name", "version", "licence"], "file": ["path", "sha256"]}  # what an entry is for
SPDX = r"(?!AND|OR|WITH|NONE|NOASSERTION|LicenseRef-)[a-zA-Z0-9.-]+"  # one name in an expression, and no name begins like these
# MPL-2.0 is on the list because it asks only that changed files of the library itself
# stay open, and we change none. A licence WITH an exception counts only when exactly this pair stands here.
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


def is_good(licence):
    """Is this an SPDX expression with which the list is content? AND needs every side, and OR needs one. Anything else is not good."""
    words = re.findall(r"[()]|[^ ()]+", licence)
    try:
        return read(words, ["OR", "AND"]) and not words
    except (ValueError, IndexError, RecursionError):
        return False


def read(words, signs):
    """Takes one expression out of these words. AND binds closer than OR, so it is read inside of it."""
    if not signs:
        return read_one(words)
    sides = [read(words, signs[1:])]
    while words[:1] == signs[:1]:
        words.pop(0)
        sides.append(read(words, signs[1:]))
    return any(sides) if signs[0] == "OR" else all(sides)


def read_one(words):
    """One licence, perhaps WITH an exception, or an expression in brackets."""
    word = words.pop(0)
    if word == "(":
        good = read(words, ["OR", "AND"])
        if words.pop(0) != ")":
            raise ValueError("a bracket stays open")
        return good
    if words[:1] == ["WITH"]:
        word = " ".join([word, *words[:2]])
        del words[:2]
    if not re.fullmatch(rf"{SPDX}\+?( WITH {SPDX})?", word):
        raise ValueError(f"no licence: {word}")
    return word in LICENCES


def look(paths, given):
    """The lock files, what lock_files.look_at says about them, and the files that need an entry, each with its content and the reason."""
    locks, others = lock_files.sort_files(paths)
    locks = {path: content(path) for path in locks}
    named = {path: content(path) for path in paths if manifests.rule(path)}
    known, red = lock_files.look_at(locks, LICENCES, given.scanner, given.sha256)
    # One without a library is as good as an empty one. One that is not known is red already, and so is one at which nobody looks yet.
    fixed = {path: None if path not in known else text if known[path] else b"" for path, text in locks.items()} | dict.fromkeys(others)
    files = {path: (content(path), "nobody looks at the licences in such a file yet") for path in others}
    files |= {path: (named[path], why) for path, why in manifests.wrong(named, fixed)}
    for lock, name, version in manifests.strangers(named, {path: locks[path] for path in known}):
        known[lock].append(lock_files.Library(name, version, ["UNKNOWN"], [], "a folder that is not in the commit"))
    return locks, known, red, files


def needs(files, known):
    """Everything that is red without an exception: what the entry has to be for, and the sentence."""
    for path, (inside, why) in files.items():
        checksum = hashlib.sha256(inside).hexdigest()
        yield ("file", path, checksum), f"{path}: {why}. Its SHA-256 is {checksum}"
    for lock, libraries in known.items():
        for one in libraries:
            what, name = ("library", lock, one.name, one.version), f"{one.name} {one.version}"
            if one.where is not None:
                sentence = f"{lock}: {name} comes from somewhere else ({one.where}), so nobody knows its licence"
                yield (*what, f"UNKNOWN, from {one.where}"), sentence  # another place is another library
            elif not one.licences or "UNKNOWN" in one.licences + one.violations:
                yield (*what, "UNKNOWN"), f"{lock}: nobody knows the licence of {name}"
            for licence in [*one.violations, *one.licences]:
                # osv-scanner takes no pair with WITH on its list, so for those only ours counts
                believed = " WITH " in licence or licence not in one.violations
                if licence != "UNKNOWN" and not (believed and is_good(licence)):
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
    today = datetime.datetime.now(datetime.UTC).date()
    for what, entry in entries.items():
        until, name = entry["waits_until"], f"{LIST}: the entry for {' '.join(what[1:])}"
        if until < today:
            yield True, f"{name} is not needed. Delete it"
        elif until > today + datetime.timedelta(days=30):
            yield True, f"{name} may wait for 30 days at most"
        else:
            yield False, f"{name} waits until {until}"


def summary(known, checksum):
    """One line for each lock file, and one for the program that has looked at them."""
    for lock, libraries in known.items():
        count = Counter(licence for one in libraries for licence in set(one.licences) or {"UNKNOWN"})
        yield ", ".join([f"{lock}: {len(libraries)} libraries", *(f"{licence} {number}" for licence, number in sorted(count.items()))])
    if known:
        yield f"osv-scanner {lock_files.VERSION}, SHA-256 {checksum}"


def show(line):
    """Prints a line as it is meant. A name in it can come from anywhere, and it brings no line, no colour and no command."""
    line = "".join(sign if sign.isprintable() else ascii(sign)[1:-1] for sign in line)
    print(line.replace("##[", "## [").replace("::", ": :"))  # GitHub takes both for the beginning of a command


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scanner", default=lock_files.ADDRESS, help="only for the tests")
    parser.add_argument("--sha256", default=lock_files.CHECKSUM, help="only for the tests")
    given = parser.parse_args()
    locks, known, red, files = look(git("ls-tree", "-r", "-z", "--name-only", "--full-tree", "HEAD").split("\0"), given)
    lines = [] if locks or files else ["no lock file, and no manifest that names a library"]
    entries, why = read_list("HEAD")
    if why is not None:
        red.append(f"{LIST} is not right: {why}")
    # GitHub shows a pull request as if it were merged, so there the base is the first parent. The base of main is main itself.
    base, _ = read_list("HEAD^1" if os.environ.get("GITHUB_REF", "").startswith("refs/pull/") else "HEAD")
    needed = dict(needs(files, known))
    red += judge(needed, entries, base)
    nobody_knows = {("library", lock) for lock in locks if lock not in known}
    for is_red, sentence in waiting({what: one for what, one in entries.items() if what not in needed and what[:2] not in nobody_knows}):
        (red if is_red else lines).append(sentence)
    for line in [*(f"RED: {one}" for one in red), *lines, *summary(known, given.sha256)]:
        show(line)
    return bool(red)


if __name__ == "__main__":
    sys.exit(main())
