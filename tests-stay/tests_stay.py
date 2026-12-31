#!/usr/bin/env python3
"""Does a pull request lose a test? A test that was taken away can never turn red again, so this is red itself. It only reads.

It compares the tests in HEAD with those in its first parent, in every file that is not the same in both. read_tests.py says what a test
is. Red is a test that is gone and has not only moved to another file, one that is skipped now and was not before, a file that cannot be
read, a wrong or useless entry, and an event about another commit. Whoever loses a test on purpose says why, in .github/tests-gone.toml:

    [[gone]]
    file = "deploy/test_list.py"  # where they were in the base
    tests = ["List.test_a_link", "List.test_a_folder"]
    reason = "The list has no links any more."

    [[skipped]]
    file = "src/clock.rs"  # where it stands now
    tests = ["a_clock_that_stands"]
    reason = "It needs a machine with such a clock. The job clock runs it."

An entry counts only for the tests that it names, and only in the change that brings it. The next change of the list takes it away again.
This cannot see a test that nobody starts, such as one in a file that is not built any more, and a test with an empty body.
"""
import os
import re
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True  # nothing may lie beside the files that checks.toml names
sys.path.append(str(Path(__file__).resolve().parent))  # python3 -I leaves this folder out
import read_tests

LIST = ".github/tests-gone.toml"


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


def is_right(entry):
    """Has the entry a file, tests and a reason, with something in each of them, and nothing else?"""
    if not isinstance(entry, dict) or entry.keys() != {"file", "tests", "reason"}:
        return False
    if not isinstance(entry["tests"], list) or not entry["tests"]:
        return False
    return all(isinstance(text, str) and text.strip() for text in [entry["file"], entry["reason"], *entry["tests"]])


def entries_in(files):
    """Each test in the list: its table, its file, its name and the reason. When the list is not right, this is a ValueError."""
    if LIST not in files:
        return []
    found = []
    for kind, entries in tomllib.loads(git("cat-file", "blob", files[LIST]).decode()).items():
        if kind not in ("gone", "skipped") or not isinstance(entries, list):
            raise ValueError(f"it has [[gone]] and [[skipped]], and not {kind!r}")
        for entry in entries:
            if not is_right(entry):
                raise ValueError(f"an entry has a file, tests and a reason, and nothing else: {entry!r}")
            found += [(kind, entry["file"], name, entry["reason"]) for name in entry["tests"]]
    if twice := [one for one, count in Counter(one[:3] for one in found).items() if count > 1]:
        raise ValueError(f"it names a test twice: {twice[0]}")
    return found


def reasons_of(base, head):
    """The reasons that this change brings, for a table, a file and a test. Then what is wrong with the list."""
    try:
        earlier = set(entries_in(base))
    except ValueError:
        earlier = set()
    try:
        entries = entries_in(head)
    except ValueError as why:
        return {}, [f"{LIST} is not right: {why}"]
    # A change that does not touch the list does not have to tidy it up.
    late = [one for one in entries if one in earlier] if base.get(LIST) != head.get(LIST) else []
    wrong = [f"{LIST}: the test {name!r} in {path} is from an earlier change. Delete it there" for _, path, name, _ in late]
    return {one[:3]: one[3] for one in entries if one not in earlier}, wrong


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


def may_move(old, new):
    """unittest looks only into files whose name begins with test, so a test may not leave them."""
    return not old.endswith(".py") or not Path(old).name.startswith("test") or Path(new).name.startswith("test")


def compare(before, now):
    """What is gone or skipped, as table, path and name. Then a sentence for each test that has only moved."""
    found, moved, lost, more = [], [], [], {}
    for path in before:
        old, new = Counter(before[path]) - Counter(now[path]), Counter(now[path]) - Counter(before[path])
        for name, was_skipped in old.elements():
            if new[name, not was_skipped]:  # it is still in this file, and only the skip has changed
                new[name, not was_skipped] -= 1
                found += [] if was_skipped else [("skipped", path, name)]
            else:
                lost.append((path, name, was_skipped))
        for name, is_skipped in new.elements():
            more.setdefault((read_tests.language_of(path), name), []).append((path, is_skipped))
    for path, name, was_skipped in lost:
        places = more.get((read_tests.language_of(path), name), [])
        # The first path counts, and there rather a test that is skipped as this one was.
        place = min((one for one in places if may_move(path, one[0])), key=lambda one: (one[0], one[1] != was_skipped), default=None)
        if not place:
            found.append(("gone", path, name))
            continue
        places.remove(place)
        moved.append(f"the test {name!r} has moved from {path} to {place[0]}")
        if place[1] and not was_skipped:
            found.append(("skipped", place[0], name))
    return found, moved


def look(base, commit):
    """Compares a commit with its base. Gives back the red sentences, and the other ones."""
    old, new = files_of(base), files_of(commit)
    before, now, red = read_changes(old, new)
    found, others = compare(before, now)
    reasons, wrong = reasons_of(old, new)
    red += wrong
    for kind, path, name in dict.fromkeys(found):
        if reason := reasons.pop((kind, path, name), None):
            others.append(f"{path}: the test {name!r} is {kind}, with a reason: {reason}")
        elif kind == "gone":
            red.append(f"{path}: the test {name!r} is gone")
        else:
            red.append(f"{path}: the test {name!r} is skipped now, and it was not before")
    red += [f"{LIST}: the test {name!r} in {path} is not {kind} in this change. Delete it there" for kind, path, name in reasons]
    count = [sum(map(len, side.values())) for side in (before, now)]
    return red, [*others, f"In the files that have changed: {count[0]} tests before, {count[1]} now"]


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
    print(*(f"RED: {why}" for why in red), *others, sep="\n")
    return bool(red)


if __name__ == "__main__":
    sys.exit(main())
