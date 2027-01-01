"""An osv-scanner that is played, and a small repository in which the check starts as the action does it.

It speaks and ends like the real one, version 2.8.1. It reads each copy that it is asked about, and says exactly what fits to
it. Only a library with a telling name makes it say something else: left-out is not in its answer, and strange has the licence
GPL-3.0-only. The variable QUIET gives licences to libraries, and nobody hears that they are not on the list. One habit is
not played: where checksums are missing, the real one also names what else pip would bring.
"""

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ACTION = dict(re.findall(r"(?m)^ +(run|path|working-directory|fetch-depth): (.*?)(?: #.*)?$", (HERE / "action.yml").read_text()))
LIST = ".github/licences.toml"
DIGEST = "0123456789abcdef" * 4  # as long as a SHA-256
SCANNER = r'''#!/usr/bin/env python3
import json
import os
import re
import sys
import time
import tomllib
from pathlib import Path

LICENCES = {"strange": ["GPL-3.0-only"], "half-good": ["MIT", "GPL-3.0-only"], "unknown": ["UNKNOWN"], "empty": [], "without": None}
LICENCES |= {"mixed": ["MIT AND GPL-3.0-only"], "with-an-exception": ["Apache-2.0 WITH LLVM-exception"], "disputed": ["ISC"]}
QUIET = json.loads(os.environ.get("QUIET", "{}"))


def say(line):
    print(line, file=sys.stderr)


def library(kind, name, version, place):
    """Kind, name, version and commit, as the real one names it. What npm has out of git is GIT with the address of its repository."""
    git = re.fullmatch(r"(?:git\+(?:ssh|https)://(?:git@)?|https://codeload\.)(.*?)(?:(?:\.git)?#|/tar\.gz/)([0-9a-f]{40})", place)
    if git and kind == "npm":
        kind, name = "GIT", "https://" + git[1].replace(":", "/")
    return kind, name, version, git[2] if git else ""


def libraries(copy, text):
    """Each library, as often as the real one counts it."""
    if copy.name == "Cargo.lock":
        found = [one for one in tomllib.loads(text).get("package", []) if "source" in one]
        return [library("crates.io", one["name"], one["version"], one["source"]) for one in found]
    if copy.name in ("package-lock.json", "npm-shrinkwrap.json"):
        found = [(re.sub("^(.*node_modules/|.*/)", "", key), one) for key, one in json.loads(text)["packages"].items() if key]
        found = [(name, one) for name, one in found if not one.get("link")]
        return sorted({library("npm", one.get("name", name), one["version"], one.get("resolved", "")) for name, one in found})
    if "requirements" not in copy.name:
        say(f'could not determine extractor suitable to this file: "{copy}"')
        sys.exit(127)
    found = []
    for line in text.replace("\\\n", " ").splitlines():
        line = re.sub(r"(^|\s)#.*|\s--hash=\S+", "", line).strip()
        if line.startswith("-r"):
            say(f'openAndExtractFromFile("{line[2:].strip()}"): no such file or directory')
        elif line and not line.startswith("-"):
            name, version = re.split(r"\s*(?:\[.*\])?\s*==\s*", line.partition(";")[0].strip())
            found.append(library("PyPI", re.sub("[-_.]+", "-", name).lower(), version, ""))
    return found


copies = [Path(word.removeprefix("--lockfile=")) for word in sys.argv[1:] if word.startswith("--lockfile=")]
texts = [copy.read_text() for copy in copies]
with open(os.environ["PLAYED"], "a") as played:
    print(json.dumps([sys.argv[1:], texts]), file=played)
if Path("scan").exists():
    say("Warning: `scan` exists as both a subcommand of OSV-Scanner and as a file on the filesystem.")
say("Starting filesystem walk for root: /")
results, names, code = [], set(), 0
for copy, text in zip(copies, texts):
    found, packages = libraries(copy, text), []
    here = {name for _, name, _, _ in found}
    names |= here
    number = len(found) - ("one-less" in here) + ("one-more" in here)
    for _ in range(1 - ("never-seen" in here) + ("seen-twice" in here)):
        say(f"Scanned {copy} file and found {number} package{'' if number == 1 else 's'}")
    for kind, name, version, commit in dict.fromkeys(found):
        one = {"package": {"name": name, "version": "9.9.9" if name == "newer" else version}}
        one["package"] |= {"ecosystem": "npm" if name == "another-kind" else kind} | ({"commit": commit} if commit else {})
        if (licences := ["UNKNOWN"] if kind == "GIT" else (LICENCES | QUIET).get(name, ["MIT"])) is not None:
            one["licenses"] = licences
        if name not in QUIET and (wrong := [licence for licence in licences or [] if licence != "MIT"]):
            one["license_violations"], code = wrong, 1
        packages += [one] * (1 - (name == "left-out") + (name == "named-twice"))
    if "with-a-ghost" in here:
        packages.append({"package": {"name": "gh\nRED: o\x1b[31mst", "version": "1", "ecosystem": "crates.io"}})
    if packages:
        results.append({"source": {"path": str(copy), "type": "lockfile"}, "packages": packages})
if "with-a-file" in names:
    results.append({"source": {"path": "/somewhere/else"}, "packages": []})
if "slow" in names:
    time.sleep(5)
if "talking" in names:
    say("extraction failed on ##[group]something")
if not results:
    say("No package sources found")
say("End status: 0 dirs visited, 1 inodes visited, 1 Extract calls, 1ms elapsed, 1ms wall time")
answer = os.environb.get(b"ANSWER", json.dumps({"results": results}).encode())
sys.stdout.buffer.write(answer.replace(b"COPY", str(copies[0]).encode()))
sys.exit(next((int(name.removeprefix("ends-with-")) for name in names if name.startswith("ends-with-")), code))
'''


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def cargo(*names, source="registry+https://github.com/rust-lang/crates.io-index", ours="ours", checksum=DIGEST):
    """A Cargo.lock with a package of our own that needs these libraries, and with the libraries."""
    text = f'[[package]]\nname = "{ours}"\nversion = "0.1.0"\n' + (f"dependencies = {json.dumps(names)}\n" if names else "")
    some = f'version = "1.0.0"\nsource = "{source}"\nchecksum = "{checksum}"\n'
    return text + "".join(f'[[package]]\nname = "{name}"\n{some}' for name in names)


def npm(name, version="1"):
    """What a package-lock.json has for a library that comes from npm."""
    address = f"https://registry.npmjs.org/{name}/-/{name.split('/')[-1]}-{version}.tgz"
    return {"version": version, "resolved": address, "integrity": f"sha512-{'A+/0' * 21}Aa=="}


def day(number):
    """So many days from today. It is looked up each time, because the tests can begin before midnight and end after it."""
    return datetime.datetime.now(datetime.UTC).date() + datetime.timedelta(days=number)


def entry(kind="library", **changes):
    """A good entry for the library strange or for a go.mod, with these changes. None takes a field away."""
    fields = {"lock": "Cargo.lock", "name": "strange", "version": "1.0.0", "licence": "GPL-3.0-only"}
    fields = fields if kind == "library" else {"path": "go.mod", "sha256": sha256("module any")}
    fields |= {"reason": "Looked at.", "waits_until": day(0)} | changes
    values = {name: json.dumps(value) if isinstance(value, str) else value for name, value in fields.items() if value is not None}
    return f"[[{kind}]]\n" + "".join(f"{name} = {value}\n" for name, value in values.items())


class Played(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.place = Path(folder.name)
        (self.place / "scanner").write_text(SCANNER)
        (self.place / "python3").symlink_to(sys.executable)  # so that the action takes the same Python as the tests
        clock = "now = time.monotonic\ntime.monotonic = lambda: now() * 100\nsys.argv = sys.argv[1:]\n"
        (self.place / "fast.py").write_text(f'import runpy, sys, time\n{clock}runpy.run_path(sys.argv[0], run_name="__main__")\n')
        # No setting of this machine, like signing, and a new git does no tidying up later on.
        settings = "[user]\nname = Somebody\nemail = somebody@example.com\n[maintenance]\nauto = false\n"
        (self.place / "settings").write_text(settings)
        self.env = {"PATH": f"{self.place}:{os.environ['PATH']}", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": f"{self.place}/settings"}

    def repository(self, main, change):
        """A folder in which the action has checked out main with these files, or a pull request that changes some."""
        root, work = (Path(tempfile.mkdtemp(dir=self.place)) for _ in range(2))

        def git(*words):
            subprocess.run(["git", *words], cwd=root, env=self.env, check=True, capture_output=True)

        def commit(files):
            for path, text in files.items():
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_bytes(text if isinstance(text, bytes) else text.encode())
            git("add", "--all")
            git("commit", "--allow-empty", "--message=Something")

        git("init", "--initial-branch=main")
        commit({"ours/Cargo.toml": "package.name = 'ours'"} | main)  # the package of our own in each Cargo.lock
        if change is not None:  # main goes back, and the change is merged into it, as GitHub does it for a look
            commit(change)
            git("reset", "--hard", "HEAD^")
            git("merge", "--no-ff", "--no-edit", "ORIG_HEAD")
        git("clone", f"--depth={ACTION['fetch-depth']}", f"file://{root}", work / ACTION["path"])
        (work / ACTION["path"] / ".github").mkdir(exist_ok=True)
        for path in "Cargo.lock", "uv.lock", "scan", LIST:  # these only lie there, and git does not know them like this
            (work / ACTION["path"] / path).write_text("something else")
        return work

    def expect(self, reasons, main, change=None, said=None, address=None, checksum=None, options=None, fast=False, **more):
        """The check is red for exactly these reasons, and beside them it says exactly this. A reason with … at its end goes on.
        When it goes fast, its clock runs a hundred times as fast as the one of the played osv-scanner. The options say another
        osv-scanner than this one."""
        work = self.repository(main, change)
        (work / "tmp").mkdir()
        env = self.env | {"GITHUB_ACTION_PATH": str(HERE), "TMPDIR": f"{work}/tmp", "PLAYED": f"{work}/played"} | more
        env["GITHUB_REF"] = "refs/heads/main" if change is None else "refs/pull/1/merge"
        played = f"--scanner={address or f'file://{self.place}/scanner'} --sha256={checksum or sha256(SCANNER)}"
        line = f"{ACTION['run']} {played if options is None else options}"
        line = line.replace("python3 -I", f"python3 -I {self.place}/fast.py") if fast else line
        place = work / ACTION["working-directory"]
        done = subprocess.run(["bash", "-c", line], cwd=place, env=env, capture_output=True, text=True, check=False)
        lines = done.stdout.splitlines()
        red = [line for line in lines if line.startswith("RED: ")]
        self.assertEqual((done.returncode, len(red), done.stderr), (bool(reasons), len(reasons), ""), done.stdout)
        for reason, line in zip(sorted(reasons), sorted(red), strict=True):
            whole = f"RED: {reason}"
            self.assertEqual(line[: len(whole) - 1] + "…" if whole.endswith("…") else line, whole)
        self.assertEqual(lines[: len(red)], red)
        if said is not None:
            self.assertEqual(lines[len(red) :], said)
        self.assertEqual([*(work / "tmp").iterdir(), *HERE.glob("__pycache__/lock_files*")], [])  # nothing stays behind
        self.calls = [json.loads(call) for call in (work / "played").read_text().splitlines()] if (work / "played").exists() else []
