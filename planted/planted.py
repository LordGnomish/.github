#!/usr/bin/env python3
"""Does a test notice each planted mistake? Every mistake gets a copy of the repository, and there one test has to fail.

A list is a file .github/planted/NAME.json, byte for byte as it stands in HEAD, and so are all files of a copy. The repository
never changes.

    [{"file": "deploy/list.py", "test": "deploy.test_list.List.test_a_link", "name": "a link is good",
      "old": "os.O_RDONLY | os.O_NOFOLLOW", "new": "os.O_RDONLY"}]

`old` stands in `file` exactly once, and `new` takes its place. `file` is no test and no list, and one in Python still has to
compile then. `test` is the one test that has to notice the mistake. Three more fields may be there: "folder": "deploy" when the
test runs in that folder and not at the top, "root": true when it needs root, and "ends_with": "KeyError" when it does not end
with a failed assertion, but with this exception. A mistake that only shows as a wait needs a test with a time limit of its own.

.github/protected.toml has to name each list. Then gates lets nobody change it or take it away in one step: a new list comes with
one pull request, and an old mistake gets weaker or goes away only with two. A repository without a list is green.

First each test runs without its mistake, and it has to pass. Then it runs with it, and it has to end as the entry says. runner.py
runs exactly this one test and says how it has ended. Everything else is red: another exception, no test, two tests, one that
was skipped, no answer because its program did not come to a good end, and more than 120 seconds.

On a machine of GitHub each run has a room of its own, and four are open at a time. In there are its own processes, its own /tmp
and its own network without a way out, and the disk can only be read. The test is an ordinary user without any rights. It gets
four variables and no token. When it ends, everything in its room ends. With "root": true it is root in there, and these tests
run after all others, one by one. The job is a machine of its own that is thrown away, so it cannot touch any other check.

Elsewhere there are no rooms, so a workflow with a list is red there. Started by hand this says so in a line and goes on: the tests
run one after the other with the same four variables, and nobody can ask for root. They share the network and all files, and a
process that leaves the group of its test can stay.
"""
import argparse
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FOLDER = ".github/planted"
PROTECTED = ".github/protected.toml"
MORE = {"folder": "", "root": False, "ends_with": "failed"}  # these three need not be there
KINDS = {"file": str, "test": str, "name": str, "old": str, "new": str, "folder": str, "root": bool, "ends_with": str}
NEVER = ("passed", "skipped", "SystemExit", "KeyboardInterrupt", "GeneratorExit")  # no entry can ask for one of these ends
# Both go along as a text, so it does not matter what can be seen from inside of a room.
ROOM, RUNNER = (Path(__file__).with_name(name).read_text() for name in ("room.sh", "runner.py"))
OWN = ["sudo", "-n", "unshare", "--pid", "--fork", "--kill-child", "--mount-proc", "--net", "--ipc", "--mount",
       "sh", "-ec", ROOM, "room", sys.executable]
NO_RIGHTS = ["setpriv", f"--reuid={os.getuid()}", f"--regid={os.getgid()}", "--clear-groups", "--no-new-privs",
             "--inh-caps=-all", "--ambient-caps=-all", "--bounding-set=-all"]


def say(line):
    """One line in any case. A line break in a name could begin another one, and GitHub takes some lines for commands."""
    print("".join(sign if sign.isprintable() else repr(sign)[1:-1] for sign in line), flush=True)


def git(*words, **more):
    """What git says, and nothing that git replace has put in its place. When it cannot say it, this is an error, and never a no."""
    return subprocess.run(["git", "--no-replace-objects", *words], stdout=subprocess.PIPE, check=True, **more).stdout


def inside(top, name):
    """Where this name leads to in a copy. Over a link in the repository it could lead out of it."""
    path = Path(os.path.realpath(top / name))
    if not path.is_relative_to(top):
        raise OSError(f"{name} leads out of the copy")
    return path


def is_test(file):
    """A test, or a list of mistakes. No mistake is planted there."""
    return bool(re.search(r"(?i)(^|/)(test_[^/]*\.py|[^/]*_test\.py|tests/.*)$|^\.github/planted/", os.path.normpath(file)))


def is_right(entry):
    if not isinstance(entry, dict):
        return False
    entry = MORE | entry
    if {field: type(value) for field, value in entry.items()} != KINDS:
        return False
    if any(os.path.isabs(path) or ".." in path for path in (entry["file"], entry["folder"])):
        return False
    if entry["old"] == entry["new"] or is_test(entry["file"]):
        return False
    return entry["ends_with"].isidentifier() and entry["ends_with"] not in NEVER


def no_word_twice(pairs):
    """An object of JSON, or None. JSON takes the last one of two fields with one name, and a reader may see only the first one."""
    return dict(pairs) if len(dict(pairs)) == len(pairs) else None


def read_list(path, names):
    """The entries of one list. When it is not right, this is a ValueError that says so. A name stands only once in all lists."""
    wrong = f"RED: {path} is not a valid list in HEAD"
    try:
        entries = json.loads(git("show", f"HEAD:{path}"), object_pairs_hook=no_word_twice)
    except (subprocess.CalledProcessError, ValueError, RecursionError) as error:
        raise ValueError(wrong) from error
    if not re.fullmatch(re.escape(FOLDER) + r"/[^/]+\.json", path) or not isinstance(entries, list) or not entries:
        raise ValueError(wrong)
    for number, entry in enumerate(entries, 1):
        if not is_right(entry) or entry["name"] in names:
            raise ValueError(f"{wrong}, entry {number}")
        names.add(entry["name"])
    return [MORE | entry for entry in entries]


def protected():
    """The files that only change in two steps. When the page is not right, there are none."""
    try:
        files = tomllib.loads(git("show", f"HEAD:{PROTECTED}").decode()).get("files")
    except (subprocess.CalledProcessError, ValueError):
        return []
    return files if isinstance(files, list) else []


def read_lists(paths, rooms):
    """The entries of all lists, and one line for each reason why nothing may run."""
    entries, reasons, names, safe = [], [], set(), protected()
    for path in paths:
        if path not in safe:
            reasons.append(f"RED: {PROTECTED} does not name {path} in files")
        try:
            entries += read_list(path, names)
        except ValueError as why:
            reasons.append(str(why))
    if not rooms:
        reasons += [f"RED: root is only for machines of GitHub: {entry['name']}" for entry in entries if entry["root"]][:1]
    return entries, reasons


def check_out(head):
    """Puts the files of HEAD into this folder, byte for byte."""
    head.mkdir()
    # A .gitattributes could change line ends and more, so an empty tree says which attributes count.
    empty, index = git("hash-object", "-t", "tree", os.devnull).decode().strip(), {"GIT_INDEX_FILE": f"{head.parent}/index"}
    git("-c", "core.autocrlf=false", f"--attr-source={empty}", f"--work-tree={head}",
        "read-tree", "--no-sparse-checkout", "--reset", "-u", "HEAD", env=os.environ | index)


def plant_mistake(entry, top):
    """Was it possible? Everything else in the file stays as it is, byte for byte."""
    try:
        path = inside(top, entry["file"])
        content, old, new = path.read_bytes(), entry["old"].encode(), entry["new"].encode()
        if is_test(path.relative_to(top)) or old not in content or content.find(old) != content.rfind(old):
            return False
        content = content.replace(old, new)
        if entry["file"].endswith(".py"):
            compile(content, entry["file"], "exec")
    except (OSError, ValueError, SyntaxError):
        return False
    path.write_bytes(content)
    return True


def stop(process, rooms):
    """Ends everything that a test has left. A room is over when its test is, and until then only root can end it."""
    with contextlib.suppress(ProcessLookupError):  # nobody is there any more
        if not rooms:
            os.killpg(process.pid, signal.SIGKILL)
        elif process.poll() is None:
            subprocess.run(["sudo", "-n", "kill", "-KILL", "--", f"-{process.pid}"], check=False)


def run_test(entry, top, seconds, rooms):
    """How its test has ended: in a word of runner.py, or with no answer, or too long."""
    own = "/tmp" if rooms else str(top.parent)
    words = ["env", "-i", f"PATH={os.environ.get('PATH', os.defpath)}", f"LANG={os.environ.get('LANG', 'C.UTF-8')}", f"HOME={own}",
             f"TMPDIR={own}", sys.executable, "-IBc", RUNNER, entry["test"]]
    if rooms:
        words = [*OWN, str(top), entry["folder"], *([] if entry["root"] else NO_RIGHTS), *words]
    with subprocess.Popen(words, cwd=inside(top, entry["folder"]), start_new_session=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as process:
        try:
            process.wait(seconds)
        except subprocess.TimeoutExpired:
            return "too long"
        finally:
            stop(process, rooms)
        os.set_blocking(process.stdout.fileno(), False)  # somebody who has left the group could still hold the pipe
        answer = (process.stdout.read() or b"").decode()
        return answer if answer and process.returncode == 0 else "no answer"  # only then it is the whole one


def try_entry(entry, head, seconds, rooms, mistake):
    """How its test ends in a copy of its own, with its mistake or without it."""
    with tempfile.TemporaryDirectory(prefix="planted-") as place:
        top = Path(os.path.realpath(place), "copy")
        shutil.copytree(head, top, symlinks=True)
        if mistake and not plant_mistake(entry, top):
            return "not planted"
        with contextlib.suppress(OSError, ValueError):  # its folder is not there, or its name cannot be one
            return run_test(entry, top, seconds, rooms)
    return "no answer"


def what_to_say(entry, end):
    what, wanted = f"{entry['name']} | {entry['test']}", entry["ends_with"]
    if end == "not planted":
        return f"RED: cannot be planted: {entry['name']}"
    if end == "passed":
        return f"RED: nobody notices: {what}"
    if end != wanted:
        return f"RED: ends with {end} and not with {wanted}: {what}"
    return f"noticed {what}" if end == "failed" else f"noticed {what} ({end})"


def try_all(entries, head, seconds, rooms):
    if not rooms:
        say("there are no rooms on this machine, so the tests run one after the other")
    noticed = 0
    for root, at_once in (False, 4 if rooms else 1), (True, 1):
        some = [entry for entry in entries if entry["root"] == root]
        with ThreadPoolExecutor(at_once) as pool:
            for entry, end in zip(some, pool.map(lambda entry: try_entry(entry, head, seconds, rooms, False), some)):
                if end != "passed":
                    say(f"RED: ends with {end} without a mistake: {entry['test']}")
                    return 1
            for entry, end in zip(some, pool.map(lambda entry: try_entry(entry, head, seconds, rooms, True), some)):
                say(what_to_say(entry, end))
                noticed += end == entry["ends_with"]
    say(f"{noticed} of {len(entries)} planted mistakes are noticed")
    return 0 if noticed == len(entries) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=120, help="only for the tests of this program")
    seconds, rooms = parser.parse_args().seconds, os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    try:
        paths = git("ls-tree", "-r", "-z", "--name-only", "--full-tree", "HEAD", "--", FOLDER)
    except subprocess.CalledProcessError:
        say("RED: git cannot read HEAD")
        return 1
    if not paths:
        say(f"no list of planted mistakes, because there is no {FOLDER}")
        return 0
    if os.environ.get("GITHUB_ACTIONS") and not rooms:
        say("RED: this check only counts on a machine of GitHub, because only there each test has a room of its own")
        return 1
    entries, reasons = read_lists([os.fsdecode(path) for path in paths.split(b"\0")[:-1]], rooms)
    for reason in reasons:
        say(reason)
    if reasons:
        return 1
    with tempfile.TemporaryDirectory(prefix="planted-") as place:
        head = Path(os.path.realpath(place), "head")
        check_out(head)
        return try_all(entries, head, seconds, rooms)


if __name__ == "__main__":
    sys.exit(main())
