#!/usr/bin/env python3
"""Does a test notice each planted mistake? Every mistake gets a copy of the repository, and there one test has to fail.

A list is a file .github/planted/NAME.json as it stands in HEAD, and so are all files of a copy. The repository never changes.
HEAD is pinned once, and every copy comes from verified raw blobs of that commit, never from the working tree.

    [{"file": "deploy/list.py", "test": "deploy.test_list.List.test_a_link", "name": "a link is good",
      "old": "os.O_RDONLY | os.O_NOFOLLOW", "new": "os.O_RDONLY"}]

`old` stands in `file` exactly once, and `new` takes its place. `file` is no test and no list, and one in Python still has to
compile then. `test` is the one test that has to notice the mistake. Three more fields may be there: "folder": "deploy" when the
test runs in that folder and not at the top, "root": true when it needs root, and "ends_with" for a semantic error other than a failed assertion:
{"exception": "module.QualName", "message": "exact message", "review": "nonempty independent review reference"}.
Legacy bare exception names and "too long" require a separately reviewed migration. Every operational timeout is red.

.github/protected.toml has to name each list. Then gates lets nobody change it or take it away in one step: a new list comes with
one pull request, and an old mistake gets weaker or goes away only with two. A repository without a list is green on a supported
runner.

First each test runs without its mistake, and it has to pass. Then it runs with it, and it has to end as the entry says. runner.py
reports the exact loaded/started/stopped identity, phase and outcome in one strict JSON witness. Any loading, setup,
teardown, cleanup, skip, additional outcome, crash, malformed witness or timeout is red. The descriptor provides framing,
not authenticity against arbitrary candidate Python in-process; protected tests, independent review and actual job proof are separate.

On a machine of GitHub each run has a room of its own, and four are open at a time. In there are its own processes, its own /tmp
and its own network without a way out, and the disk can only be read. The test is an ordinary user without any rights. It gets
four variables and no token. When it ends, everything in its room ends. With "root": true it is root in there, and these tests
run after all others, one by one. Root mode requires a dedicated disposable job without credentials or a token; this program cannot
verify that job boundary. The job is a machine of its own that is thrown away, so it cannot touch any other check.

Elsewhere there are no rooms, and a line says so. There the tests run one after the other with the same four variables, and nobody
can ask for root. They share the network and all files, and a process that leaves the group of its test can stay. Unisolated GitHub
Actions and other CI are red, even without a list; only GitHub-hosted rooms or a non-CI local machine can be green without one.
"""
import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FOLDER = ".github/planted"
PROTECTED = ".github/protected.toml"
MORE = {"folder": "", "root": False, "ends_with": "failed"}  # these three need not be there
KINDS = {"file": str, "test": str, "name": str, "old": str, "new": str, "folder": str, "root": bool}
BAD = {
    "builtins.Exception", "builtins.BaseException", "builtins.RuntimeError", "builtins.AssertionError",
    "builtins.SystemExit", "builtins.KeyboardInterrupt", "builtins.GeneratorExit", "builtins.TimeoutError",
    "subprocess.TimeoutExpired", "subprocess.SubprocessError", "subprocess.CalledProcessError", "builtins.MemoryError",
    "builtins.ImportError", "builtins.ModuleNotFoundError", "builtins.SyntaxError", "builtins.OSError",
    "builtins.SystemError", "builtins.RecursionError", "builtins.EOFError", "builtins.StopIteration",
    "builtins.StopAsyncIteration",
}
REPORT = {
    "version": int, "requested": str, "loaded": str, "loaded_count": int, "started": list, "stopped": list,
    "tests_run": int, "phase": str, "outcome": str, "exception_type": str, "exception_message": str,
}
NULLABLE = {"loaded", "exception_type", "exception_message"}
INCONCLUSIVE = "inconclusive: copy/cleanup"  # neither an identifier nor "too long", so no entry can allow it
# Both go along as a text, so it does not matter what can be seen from inside of a room.
ROOM, RUNNER = (Path(__file__).with_name(name).read_text() for name in ("room.sh", "runner.py"))
OWN = ["sudo", "-n", "unshare", "--pid", "--fork", "--kill-child", "--mount-proc", "--net", "--ipc", "--mount",
       "sh", "-ec", ROOM, "room", sys.executable]
NO_RIGHTS = ["setpriv", f"--reuid={os.getuid()}", f"--regid={os.getgid()}", "--clear-groups", "--no-new-privs",
             "--inh-caps=-all", "--ambient-caps=-all", "--bounding-set=-all"]


class Limit:
    def __init__(self, seconds, start=None):
        self.end = (time.monotonic() if start is None else start) + seconds

    def left(self):
        left = self.end - time.monotonic()
        if left <= 0:
            raise TimeoutError("deadline")
        return left


class CleanupError(Exception):
    """The result is inconclusive when a child or pipe cannot be cleaned up."""


def say(line):
    """One line in any case. A line break in a name could begin another one, and GitHub takes some lines for commands."""
    print("".join(sign if sign.isprintable() else repr(sign)[1:-1] for sign in line), flush=True)


def stop(process, rooms=False):
    """Kill the group or room, close our pipe and reap the direct child; even cleanup has bounded waits."""
    try:
        try:
            if not rooms:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            elif process.poll() is None:
                subprocess.run(["sudo", "-n", "kill", "-KILL", "--", f"-{process.pid}"], check=True,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        finally:
            try:
                if process.poll() is None:
                    with contextlib.suppress(ProcessLookupError):
                        process.kill()
            finally:
                try:
                    if process.stdout:
                        process.stdout.close()
                finally:
                    process.wait(timeout=2)
    except subprocess.TimeoutExpired as error:
        raise CleanupError("child cannot be reaped") from error
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise CleanupError("process cleanup failed") from error


def git(limit, *words):
    """Raw Git output, without repository redirection, injected configuration, replacement objects or lazy fetching."""
    limit.left()
    dropped = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
               "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_REPLACE_REF_BASE", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"}
    env = {key: value for key, value in os.environ.items()
           if key not in dropped and not key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    env |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}
    process = subprocess.Popen(["git", "--no-replace-objects", *words], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, env=env, start_new_session=True)
    try:
        output, _ = process.communicate(timeout=limit.left())
        limit.left()
    except BaseException:
        stop(process)
        raise
    if process.returncode:
        stop(process)
        raise subprocess.CalledProcessError(process.returncode, process.args)
    try:
        process.stdout.close()
    except (OSError, ValueError) as error:
        raise CleanupError("cannot close Git output") from error
    return output


def inside(top, name):
    """Where this name leads to in a copy. Over a link in the repository it could lead out of it."""
    path = Path(os.path.realpath(top / name))
    if not path.is_relative_to(top):
        raise OSError(f"{name} leads out of the copy")
    return path


def is_test(file):
    """A test, or a list of mistakes. No mistake is planted there."""
    return bool(re.search(r"(?i)(^|/)(test_[^/]*\.py|[^/]*_test\.py|tests/.*)$|^\.github/planted/", os.path.normpath(file)))


def dotted(name):
    parts = name.split(".")
    return len(parts) > 1 and all(part.isidentifier() for part in parts)


def semantic(end):
    if type(end) is not dict or set(end) != {"exception", "message", "review"}:
        return False
    if any(type(value) is not str for value in end.values()):
        return False
    return dotted(end["exception"]) and end["exception"] not in BAD and bool(end["review"].strip())


def is_right(entry):
    if type(entry) is not dict:
        return False
    entry = MORE | entry
    if set(entry) != {*KINDS, "ends_with"}:
        return False
    if any(type(entry[field]) is not kind for field, kind in KINDS.items()):
        return False
    if not dotted(entry["test"]) or not path_ok(entry["file"]) or not (entry["folder"] == "" or path_ok(entry["folder"])):
        return False
    if entry["old"] == entry["new"] or is_test(entry["file"]):
        return False
    return entry["ends_with"] == "failed" or semantic(entry["ends_with"])


def no_word_twice(pairs):
    """Duplicate keys at any depth are an error, never a nullable value or a last-key-wins object."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def path_ok(name):
    parts = name.split("/")
    return bool(name) and not os.path.isabs(name) and not Path(name).drive and "\\" not in name and all(
        part not in ("", ".", "..") and part.lower() != ".git" for part in parts)


class Tree:
    """The inventory and verified raw blobs of one pinned commit."""

    def __init__(self, limit):
        self.format = git(limit, "rev-parse", "--show-object-format").decode("ascii").strip()
        if self.format not in ("sha1", "sha256"):
            raise ValueError("unknown object format")
        oid_length = hashlib.new(self.format).digest_size * 2
        self.commit = git(limit, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
        if len(self.commit) != oid_length or not re.fullmatch(r"[0-9a-f]+", self.commit):
            raise ValueError("HEAD is not one commit object ID")
        self.files = {}
        data = git(limit, "ls-tree", "-r", "-z", "--full-tree", self.commit)
        if data and not data.endswith(b"\0"):
            raise ValueError("incomplete tree")
        for record in data.split(b"\0")[:-1]:
            limit.left()
            meta, raw_path = record.split(b"\t", 1)
            mode, kind, oid = meta.split(b" ")
            name, oid = os.fsdecode(raw_path), oid.decode("ascii")
            if mode not in (b"100644", b"100755") or kind != b"blob":
                raise ValueError(f"non-regular file: {name}")
            if not path_ok(name) or name in self.files or not re.fullmatch(r"[0-9a-f]+", oid):
                raise ValueError(f"unsafe tree entry: {name}")
            if len(oid) != oid_length:
                raise ValueError(f"wrong object ID: {name}")
            self.files[name] = (mode.decode("ascii"), oid)

    def blob(self, path, limit):
        if path not in self.files:
            raise ValueError(f"not in the pinned tree: {path}")
        data = git(limit, "cat-file", "blob", self.files[path][1])
        limit.left()
        header = f"blob {len(data)}\0".encode()
        if hashlib.new(self.format, header + data).hexdigest() != self.files[path][1]:
            raise ValueError(f"wrong blob bytes: {path}")
        limit.left()
        return data

    def checkout(self, top, limit):
        limit.left()
        top.mkdir()
        for name, (mode, _) in self.files.items():
            limit.left()
            data = self.blob(name, limit)
            limit.left()  # between the blob and every file operation
            path = inside(top, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
                output.write(data)
            limit.left()
            os.chmod(path, 0o755 if mode == "100755" else 0o644)
            limit.left()


def read_list(path, names, tree, limit):
    """The entries of one list. When it is not right, this is a ValueError that says so. A name stands only once in all lists."""
    wrong = f"RED: {path} is not a valid list in HEAD"
    try:
        entries = json.loads(tree.blob(path, limit).decode("utf-8"), object_pairs_hook=no_word_twice, parse_constant=no_constant)
    except (subprocess.CalledProcessError, ValueError, RecursionError) as error:
        raise ValueError(wrong) from error
    if not re.fullmatch(re.escape(FOLDER) + r"/[^/]+\.json", path) or not isinstance(entries, list) or not entries:
        raise ValueError(wrong)
    for number, entry in enumerate(entries, 1):
        if type(entry) is dict and type(entry.get("ends_with")) is str and entry["ends_with"] != "failed":
            raise ValueError(f"{wrong}, entry {number}: legacy ends_with needs reviewed migration")
        if not is_right(entry) or entry["name"] in names:
            raise ValueError(f"{wrong}, entry {number}")
        names.add(entry["name"])
    return [MORE | entry for entry in entries]


def protected(tree, limit):
    """The files that only change in two steps. When the page is not right, there are none."""
    try:
        files = tomllib.loads(tree.blob(PROTECTED, limit).decode("utf-8")).get("files")
    except (subprocess.CalledProcessError, ValueError):
        return []
    return files if isinstance(files, list) else []


def read_lists(paths, rooms, tree, limit):
    """The entries of all lists, and one line for each reason why nothing may run."""
    entries, reasons, names, safe = [], [], set(), protected(tree, limit)
    for path in paths:
        if path not in safe:
            reasons.append(f"RED: {PROTECTED} does not name {path} in files")
        try:
            entries += read_list(path, names, tree, limit)
        except ValueError as why:
            reasons.append(str(why))
    if not rooms:
        reasons += [f"RED: root is only for machines of GitHub: {entry['name']}" for entry in entries if entry["root"]][:1]
    return entries, reasons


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


def no_constant(word):
    raise ValueError(word)


def parse_report(raw, code, requested):
    """Only the complete, strict witness protocol is data; legacy text and every framing error are inconclusive."""
    try:
        if code != 0 or not raw or len(raw) > 16384 or raw[-1:] != b"\n" or b"\n" in raw[:-1] or raw[:-1].strip() != raw[:-1]:
            return None
        value = json.loads(raw[:-1].decode("utf-8"), object_pairs_hook=no_word_twice, parse_constant=no_constant)
    except (ValueError, UnicodeError, RecursionError):
        return None
    if type(value) is not dict or set(value) != set(REPORT):
        return None
    for field, kind in REPORT.items():
        if type(value[field]) is not kind and not (field in NULLABLE and value[field] is None):
            return None
    if any(any(type(item) is not str for item in value[field]) for field in ("started", "stopped")):
        return None
    return value if value["requested"] == requested and value["version"] == 1 else None


def collect(process, end):
    """Read at most 16 KiB plus one byte; EOF and child exit share this one absolute deadline."""
    data = bytearray()
    os.set_blocking(process.stdout.fileno(), False)
    while True:
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError("witness")
        if not select.select([process.stdout], [], [], left)[0]:
            raise TimeoutError("witness")
        try:
            part = os.read(process.stdout.fileno(), 16385 - len(data))
        except BlockingIOError:
            continue
        if not part:
            break
        data += part
        if len(data) > 16384:
            raise ValueError("oversized witness")
    try:
        process.wait(timeout=max(0, end - time.monotonic()))
    except subprocess.TimeoutExpired as error:
        raise TimeoutError("witness") from error
    if time.monotonic() > end:
        raise TimeoutError("witness")
    return bytes(data)


def run_test(entry, top, seconds, rooms):
    """The parsed witness, or a red word. No inherited pipe can make cleanup wait indefinitely."""
    own = "/tmp" if rooms else str(top.parent)
    words = ["env", "-i", f"PATH={os.environ.get('PATH', os.defpath)}", f"LANG={os.environ.get('LANG', 'C.UTF-8')}", f"HOME={own}",
             f"TMPDIR={own}", sys.executable, "-IBc", RUNNER, entry["test"]]
    if rooms:
        words = [*OWN, str(top), entry["folder"], *([] if entry["root"] else NO_RIGHTS), *words]
    process = None
    try:
        end = time.monotonic() + seconds
        process = subprocess.Popen(words, cwd=inside(top, entry["folder"]), start_new_session=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        answer = parse_report(collect(process, end), process.returncode, entry["test"])
    except (TimeoutError, subprocess.TimeoutExpired):
        answer = INCONCLUSIVE
    except (OSError, ValueError, subprocess.SubprocessError):
        answer = INCONCLUSIVE
    finally:
        if process is not None:
            stop(process, rooms)
    return answer


def try_entry(entry, tree, seconds, rooms, mistake, failed):
    """How its test ends in a copy of its own, with its mistake or without it."""
    if failed.is_set():
        return INCONCLUSIVE
    try:
        limit = Limit(seconds)
        with tempfile.TemporaryDirectory(prefix="planted-") as place:
            top = Path(os.path.realpath(place), "copy")
            tree.checkout(top, limit)
            if failed.is_set():
                return INCONCLUSIVE
            limit.left()
            if mistake and not plant_mistake(entry, top):
                return "not planted"
            limit.left()
            if failed.is_set():
                return INCONCLUSIVE
            try:
                return run_test(entry, top, seconds, rooms)
            except TimeoutError:
                raise
            except (OSError, ValueError):  # its folder is not there, or its name cannot be one
                return "no answer"
    except (OSError, ValueError, subprocess.SubprocessError, CleanupError):
        failed.set()  # pending entries must not start more copies or tests after the first such failure
        return INCONCLUSIVE


def whole(answer, entry):
    if type(answer) is not dict or answer["version"] != 1:
        return False
    wanted = entry["test"]
    return (answer["loaded"] == wanted and answer["loaded_count"] == 1 and answer["started"] == [wanted]
            and answer["stopped"] == [wanted] and answer["tests_run"] == 1)


def passed(answer, entry):
    return (whole(answer, entry) and answer["outcome"] == "passed" and answer["phase"] == "finished"
            and answer["exception_type"] is None and answer["exception_message"] is None)


def noticed(answer, entry):
    if not whole(answer, entry) or answer["phase"] != "body":
        return False
    wanted = entry["ends_with"]
    if wanted == "failed":
        return (answer["outcome"] == "failed" and answer["exception_type"] == "builtins.AssertionError"
                and type(answer["exception_message"]) is str)
    return (answer["outcome"] == "exception" and answer["exception_type"] == wanted["exception"]
            and answer["exception_message"] == wanted["message"])


def what_to_say(entry, answer):
    what = f"{entry['name']} | {entry['test']}"
    if answer == "not planted":
        return f"RED: cannot be planted: {entry['name']}"
    if type(answer) is not dict:
        return f"RED: inconclusive test result ({answer}): {what}"
    if not noticed(answer, entry):
        return f"RED: inconclusive or undeclared outcome {answer['outcome']} in {answer['phase']}: {what}"
    wanted = entry["ends_with"]
    suffix = "" if wanted == "failed" else f" ({wanted['exception']})"
    return f"noticed {what}{suffix}"


def try_all(entries, tree, seconds, rooms):
    if not rooms:
        say("there are no rooms on this machine, so the tests run one after the other")
    count, failed = 0, threading.Event()
    for root, at_once in (False, 4 if rooms else 1), (True, 1):
        some = [entry for entry in entries if entry["root"] == root]
        with ThreadPoolExecutor(at_once) as pool:
            baseline = pool.map(lambda entry: try_entry(entry, tree, seconds, rooms, False, failed), some)
            for entry, answer in zip(some, baseline):
                if not passed(answer, entry):
                    failed.set()
                    say(f"RED: baseline is not exactly one completed successful test: {entry['test']}")
                    return 1
            mutated = pool.map(lambda entry: try_entry(entry, tree, seconds, rooms, True, failed), some)
            for entry, answer in zip(some, mutated):
                say(what_to_say(entry, answer))
                if not noticed(answer, entry):
                    failed.set()
                    return 1
                count += 1
    say(f"{count} of {len(entries)} planted mistakes are noticed")
    return 0 if count == len(entries) else 1


def main():
    started = time.monotonic()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=120, help="time bound for startup, each copy and each test")
    seconds, rooms = parser.parse_args().seconds, os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    if not math.isfinite(seconds) or seconds <= 0:
        say("RED: --seconds must be finite and positive")
        return 1
    ci = any(name in os.environ for name in ("GITHUB_ACTIONS", "CI", "RUNNER_ENVIRONMENT"))
    if not rooms and ci:
        say("RED: unisolated GitHub Actions and other CI are not supported, even without a list")
        return 1
    try:
        limit = Limit(seconds, started)
        tree = Tree(limit)
        paths = [name for name in tree.files if name == FOLDER or name.startswith(FOLDER + "/")]
        if not paths:
            limit.left()
            say(f"no list of planted mistakes, because there is no {FOLDER}")
            return 0
        entries, reasons = read_lists(paths, rooms, tree, limit)
        for reason in reasons:
            say(reason)
        if reasons:
            return 1
        with tempfile.TemporaryDirectory(prefix="planted-") as place:
            head = Path(os.path.realpath(place), "head")
            tree.checkout(head, limit)
            return try_all(entries, tree, seconds, rooms)
    except Exception as error:
        say(f"RED: inconclusive startup, copy or cleanup ({type(error).__name__})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
