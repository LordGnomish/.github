#!/usr/bin/env python3
"""Does a pull request lose a test? A test that was taken away can never turn red again, so this is red itself. It only reads.

It compares the tests in HEAD with those in its first parent, in every file that is not the same in both. A test is known by its file, its
language and its name. Red is a test that is gone, and one with a mark that it did not have before: something that can skip it, such as
#[ignore], also when it has another mark already. A mark that goes away is good. read_tests.py says what a test is and what a mark. Red is
also a file that cannot be read, and an event about another commit. Each test that is gone, has moved or has a new mark gets a line of its
own.

A test that is gone has only moved when another file has one more with its name. That is believed: nobody looks whether it still tests the
same. But it is counted, so three with one name that are two now have lost one.

This cannot see a test that nobody starts, such as one in a file that is not built any more, and a test with an empty body.
"""
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True  # nothing may lie beside the files that checks.toml names
sys.path.append(str(Path(__file__).resolve().parent))  # python3 -I leaves this folder out
import read_tests


class Bad(Exception):
    """Why this is red, in words."""


def git(*words):
    """What git says. Something that was put in the place of a commit, a tree or a file with git replace does not count."""
    done = subprocess.run(["git", *words], env=os.environ | {"GIT_NO_REPLACE_OBJECTS": "1"}, capture_output=True, check=False)
    if done.returncode:
        raise Bad(f"git {words[0]} does not work: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def files_of(commit):
    """Every ordinary file of a commit, with the number that git has for its content."""
    listing = git("ls-tree", "-r", "-z", "--full-tree", commit).decode(errors="surrogateescape")
    found = re.findall(r"(\d+) \w+ (\w+)\t([^\0]+)\0", listing)
    return {path: number for mode, number, path in found if mode in ("100644", "100755")}


def base_of(commit, parents):
    """What HEAD is compared with. For main that is nothing. When the event is about something else, this is red."""
    event, ref = os.environ.get("GITHUB_SHA"), os.environ.get("GITHUB_REF", "")
    if commit != event:
        raise Bad(f"the event is about another commit: {event!r}")
    if ref == "refs/heads/main":
        return None
    if not re.fullmatch(r"refs/pull/[0-9]+/merge", ref):
        raise Bad(f"this is only for main and for a pull request, and not for {ref!r}")
    if len(parents) != 2:
        raise Bad(f"a pull request is put together out of two commits, and here are {len(parents)}")
    return parents[0]


def tests_at(files, path):
    return read_tests.tests_in(path, git("cat-file", "blob", files[path])) if path in files else []


def read_changes(base, head):
    """The tests in each file that is not the same on both sides, before and now. Then which of the files nobody can read."""
    before, now, wrong = {}, {}, []
    for path in sorted(base.keys() | head.keys()):
        if read_tests.language_of(path) is None or base.get(path) == head.get(path):
            continue
        try:
            now[path] = tests_at(head, path)
        except ValueError as why:
            wrong.append(f"{path} cannot be read, so nobody knows its tests: {why}")
            continue
        try:
            before[path] = tests_at(base, path)
        except ValueError:
            before[path] = []
    return before, now, wrong


def least(places, had):
    """Out of these paths and marks the first path, and there the marks with the fewest new ones, and then with the fewest that are gone."""
    return min(places, key=lambda place: (place[0], len(place[1] - had), len(had - place[1])))


def stayed(path, before, now):
    """The tests that a file still has, as name, old and new marks. Then those that it has lost, and those that it has more."""
    old, new = Counter(before) - Counter(now), Counter(now) - Counter(before)  # what is the same in both says nothing
    kept, lost, more = [], [], {}
    for name, marks in new.elements():
        more.setdefault(name, []).append((path, marks))
    for name, had in old.elements():
        if more.get(name):
            place = least(more[name], had)
            more[name].remove(place)
            kept.append((name, had, place[1]))
        else:
            lost.append((name, had))
    return kept, lost, more


def compare(before, now):
    """What is gone and which marks are new, as table, path, name and mark. Then a sentence for each test that has only moved."""
    found, moved, lost, more = [], [], [], {}
    for path in before:
        kept, gone, rest = stayed(path, before[path], now[path])
        found += [("skipped", path, name, mark) for name, had, marks in kept for mark in sorted(marks - had)]
        lost += [(path, name, had) for name, had in gone]
        for name, places in rest.items():
            more.setdefault((read_tests.language_of(path), name), []).extend(places)
    for path, name, had in lost:
        places = more.get((read_tests.language_of(path), name), [])
        if not places:
            found.append(("gone", path, name, ""))
            continue
        new, marks = least(places, had)
        places.remove((new, marks))
        moved.append(f"the test {name!r} has moved from {path} to {new}")
        found += [("skipped", new, name, mark) for mark in sorted(marks - had)]
    return found, moved


def look(base, commit):
    """Compares a commit with its base. Gives back the red sentences, and the other ones."""
    old, new = files_of(base), files_of(commit)
    before, now, red = read_changes(old, new)
    found, others = compare(before, now)
    for kind, path, name, mark in dict.fromkeys(found):
        red.append(f"{path}: the test {name!r} " + ("is gone" if kind == "gone" else f"has a new mark that skips it: {mark!r}"))
    count = [sum(map(len, side.values())) for side in (before, now)]
    return red, [*others, f"In the files that have changed: {count[0]} tests before, {count[1]} now"]


def say(line):
    """One line in any case, also when a line break stands in a name."""
    print("".join(sign if sign.isprintable() else repr(sign)[1:-1] for sign in line))


def main():
    red, others = [], []
    try:
        commit, *parents = git("rev-parse", "HEAD^{commit}", "HEAD^@").decode().split()
        print(f"Looked at: commit {commit}, parents {' and '.join(parents) or 'none'}")
        if base := base_of(commit, parents):
            red, others = look(base, commit)
        else:
            others = ["main is compared with nothing, because every pull request was"]
    except Bad as why:
        red = [str(why)]
    for line in [*(f"RED: {why}" for why in red), *others]:
        say(line)
    return bool(red)


if __name__ == "__main__":
    sys.exit(main())
