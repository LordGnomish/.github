#!/usr/bin/env python3
"""Does a test notice each planted mistake? Every mistake gets a copy of the repository, and there one test has to turn red.

The list is .github/planted.json as it stands in HEAD, and so are all files of a copy. The repository itself never changes.

    [{"file": "deploy/list.py", "test": "deploy.test_list.List.test_a_link", "name": "a link is good",
      "old": "os.O_RDONLY | os.O_NOFOLLOW", "new": "os.O_RDONLY"}]

`old` stands in `file` exactly once, and `new` takes its place. A file in Python still has to compile then, because one that is
only broken turns every test red. So does a `new` with a name that is gone, but only the reader sees that. `test` is the one
test that has to notice the mistake. It runs at the top, or with "folder": "deploy" in that folder. With "root": true it needs
root, so sudo starts it, and sudo stops it. As root a mistake can do real harm, so that is only allowed on a machine of GitHub,
which is thrown away afterwards.

A repository without a list is green, but only when HEAD^1 has none either. In a pull request HEAD^1 is main, so a list does
not go away quietly. Nor does an entry: each name on the list of HEAD^1 has to stand on this one too. A file that is gone takes
its mistakes with it, and a line says so for each. When only the code of a mistake is gone, another one has to take its name.
The rest of an entry may change with the code, so only the reader of a change sees a weaker mistake under the same name. When
the list of HEAD^1 is not right, nothing is compared, because one that is broken in main has to be repairable. When the history
is cut off right behind HEAD, nobody knows what was planted before, and that is red.

First every entry runs once without its mistake, and the first one on the list that is not green ends everything. Then every
entry runs once with it. Both go in the same order and four at a time, because otherwise a test that fails only beside itself,
or beside another one, would count as a noticed mistake. Now that is rare, but not impossible, because two tests can still meet
in the second round only. Each run has 120 seconds. One that takes longer is stopped and is not green, so its mistake is noticed.

After each run its process group is stopped, and its copy goes away with all that the test has put into TMPDIR. Two things can
stay: a process that has left this group, and what a stopped test had in /tmp as root, because sudo passes no TMPDIR on.
"""
import argparse
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LIST = ".github/planted.json"
REFUSED = f"RED: {LIST} is not a valid list in HEAD"
CUT_OFF = "RED: the history is cut off right behind HEAD, so nobody knows what was planted before"
MORE = {"folder": "", "root": False}  # these two need not be there
KINDS = {"file": str, "test": str, "name": str, "old": str, "new": str, "folder": str, "root": bool}
LINES = {"red": "noticed {name} | {test}", "too long": "noticed {name} | {test} (too long)",
         "green": "RED: nobody notices: {name} | {test}", "not planted": "RED: cannot be planted: {name}"}


def say(line):
    """One line in any case. A line break in a name could begin another one, and GitHub takes some lines for commands."""
    print("".join(sign if sign.isprintable() else repr(sign)[1:-1] for sign in line), flush=True)


def inside(top, name):
    """Where this name leads to in a copy. Over a link in the repository it could lead out of it."""
    path = Path(os.path.realpath(top / name))
    if not path.is_relative_to(top):
        raise OSError(f"{name} leads out of the copy")
    return path


def is_right(entry):
    if not isinstance(entry, dict):
        return False
    if {field: type(value) for field, value in (MORE | entry).items()} != KINDS:
        return False
    return not any(os.path.isabs(path) or ".." in path for path in (entry["file"], entry.get("folder", "")))


def why_not(entries):
    """The line that says why nothing may run with this list. There is none if it may."""
    if not isinstance(entries, list) or not entries:
        return [REFUSED]
    names = set()
    for number, entry in enumerate(entries, 1):
        if not is_right(entry) or entry["name"] in names:
            return [f"{REFUSED}, entry {number}"]
        names.add(entry["name"])
    for entry in entries:
        if entry.get("root") and os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
            return [f"RED: root is only for machines of GitHub: {entry['name']}"]
    return []


def git(*words, **more):
    """What git says. When it cannot say it, this is an error, and never a no."""
    return subprocess.run(["git", *words], stdout=subprocess.PIPE, check=True, **more).stdout


def has_list(commit):
    return bool(git("ls-tree", "--full-tree", commit, "--", LIST))


def had_list():
    """Does HEAD^1 have a list? HEAD names its parent also when the history is cut off there, and then git cannot say it."""
    return b"\nparent " in git("cat-file", "commit", "HEAD").partition(b"\n\n")[0] and has_list("HEAD^1")


def no_word_twice(pairs):
    """An object of JSON, or None. JSON takes the last one of two fields with one name, and a reader may see only the first one."""
    return dict(pairs) if len(dict(pairs)) == len(pairs) else None


def read_list(commit):
    """The list as it stands there. The text of a link is only where it leads to, so a link is no list."""
    return json.loads(git("show", f"{commit}:{LIST}"), object_pairs_hook=no_word_twice)


def without_list():
    lost = had_list()
    say(f"RED: {LIST} was here before and is gone" if lost else "no list of planted mistakes, neither here nor before")
    return int(lost)


def gone(entries, head):
    """One line for each mistake of HEAD^1 that is not planted any more. It is red when its file is still there."""
    before = []
    if had_list():
        with contextlib.suppress(ValueError, RecursionError):
            before = read_list("HEAD^1")
    if why_not(before):
        return []
    names = {entry["name"] for entry in entries}
    left = [old for old in before if old["name"] not in names]
    return [f"RED: this mistake is not planted any more: {old['name']}" if os.path.lexists(head / old["file"]) else
            f"not planted any more, because its file is gone: {old['name']}" for old in left]


def check_out(head):
    """Puts the files of HEAD into this folder. git archive would leave out what .gitattributes keeps away from it."""
    head.mkdir()
    index = {"GIT_INDEX_FILE": f"{head.parent}/index"}
    git(f"--work-tree={head}", "read-tree", "--no-sparse-checkout", "--reset", "-u", "HEAD", env=os.environ | index)


@contextlib.contextmanager
def copy_of(head):
    """A copy in a temporary folder of its own. At the end this folder goes away."""
    place = tempfile.TemporaryDirectory(prefix="planted-")
    top = Path(os.path.realpath(place.name), "copy")
    try:
        shutil.copytree(head, top, symlinks=True)
        yield top
    finally:
        try:
            place.cleanup()
        except PermissionError:  # only root can take away a folder of root
            subprocess.run(["sudo", "-n", "rm", "-rf", "--", place.name], check=True)


def plant_mistake(entry, top):
    """Was it possible? Everything else in the file stays as it is, byte for byte."""
    try:
        path = inside(top, entry["file"])
        content, old, new = path.read_bytes(), entry["old"].encode(), entry["new"].encode()
        if old not in content or content.find(old) != content.rfind(old):
            return False
        content = content.replace(old, new)
        if entry["file"].endswith(".py"):
            compile(content, entry["file"], "exec")
    except (OSError, ValueError, SyntaxError):
        return False
    path.write_bytes(content)
    return True


def stop(group, sudo):
    """Stops whoever is still there in this process group. What sudo has started, only sudo can stop."""
    with contextlib.suppress(ProcessLookupError):  # nobody is there
        with contextlib.suppress(PermissionError):  # somebody is there, and it is root
            os.killpg(group, 0)
        subprocess.run([*sudo, "kill", "-KILL", "--", f"-{group}"], check=False)


def run_test(entry, top, seconds):
    sudo = ["sudo", "-n"] if entry["root"] else []
    process = subprocess.Popen(
        [*sudo, sys.executable, "-B", "-m", "unittest", entry["test"]],
        cwd=inside(top, entry["folder"]), env=os.environ | {"TMPDIR": str(top.parent)}, start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return "red" if process.wait(seconds) else "green"
    except subprocess.TimeoutExpired:
        return "too long"
    finally:
        stop(process.pid, sudo)
        process.wait()


def try_without(entry, head, seconds):
    with copy_of(head) as top, contextlib.suppress(OSError, ValueError):  # it may not even start there
        return run_test(entry, top, seconds)
    return "red"


def try_mistake(entry, head, seconds):
    with copy_of(head) as top:
        return run_test(entry, top, seconds) if plant_mistake(entry, top) else "not planted"


def try_all(entries, head, seconds):
    noticed = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for entry, result in zip(entries, pool.map(lambda entry: try_without(entry, head, seconds), entries)):
            if result != "green":
                say(f"RED: not green without a mistake: {entry['test']}")
                return 1
        for entry, result in zip(entries, pool.map(lambda entry: try_mistake(entry, head, seconds), entries)):
            say(LINES[result].format(**entry))
            noticed += result in ("red", "too long")
    say(f"{noticed} of {len(entries)} planted mistakes are noticed")
    return 0 if noticed == len(entries) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=120, help="only for the tests of this program")
    seconds = parser.parse_args().seconds
    with tempfile.TemporaryDirectory(prefix="planted-") as place:
        head = Path(os.path.realpath(place), "head")
        try:
            if not has_list("HEAD"):
                return without_list()
            check_out(head)
            entries = read_list("HEAD")
            lines = why_not(entries) or gone(entries, head)
        except subprocess.CalledProcessError as error:
            lines = [CUT_OFF if "HEAD^1" in error.cmd else REFUSED]
        except (ValueError, RecursionError):
            lines = [REFUSED]
        for line in lines:
            say(line)
        if any(line.startswith("RED: ") for line in lines):
            return 1
        return try_all([MORE | entry for entry in entries], head, seconds)


if __name__ == "__main__":
    sys.exit(main())
