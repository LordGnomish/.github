#!/usr/bin/env python3
"""Red when a library of a lock file has a licence that is not on the list.

The lock files are the ones that git knows in HEAD; each is copied into a folder of its own
for osv-scanner, so that nothing beside it counts. A Package.resolved of Swift is red:
osv-scanner knows no licences for Swift. The exceptions stand in .github/licences.toml:

    [[library]]
    lock = "Cargo.lock"
    name = "strange"
    licence = "GPL-3.0-only"
    reason = "someone has looked at it"

An entry has exactly lock, name, licence and reason; for Swift name is "*". Nobody excuses himself:
.github/licences.toml has to be one of the files in .github/protected.toml, so it changes only in the
two steps that gates.py describes. An entry that nothing needs is red.
"""

import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from collections import Counter
from pathlib import Path

import tomllib

VERSION = "2.8.1"
ADDRESS = "https://github.com/google/osv-scanner/releases/download/v2.8.1/osv-scanner_linux_amd64"
CHECKSUM = "57f5f728d1d2e5fe74c38e9e900d3ce707316b206360cfc3a798eb997d183b1f"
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
NAMES = ("Cargo.lock", "package-lock.json", "npm-shrinkwrap.json", "go.mod", "uv.lock")
FIELDS = ("lock", "name", "licence", "reason")
ENTRIES = ".github/licences.toml"
PROTECTED = ".github/protected.toml"
SCANNED = re.compile(r"^Scanned (.*) file and found \d+ packages$", re.MULTILINE)


def stop(why):
    print(f"RED: {why}")
    sys.exit(1)


def git(*words):
    return subprocess.run(["git", *words], check=True, stdout=subprocess.PIPE).stdout.decode(errors="backslashreplace")


def lock_files():
    locks, swifts = [], []
    for name in git("ls-tree", "-r", "--name-only", "HEAD").splitlines():
        base = name.rsplit("/", 1)[-1]
        if base == "Package.resolved":
            swifts.append(name)
        elif base in NAMES or fnmatch.fnmatchcase(base, "requirements*.txt"):
            locks.append(name)
    return sorted(locks), sorted(swifts)


def read_toml(path):
    try:
        return tomllib.loads(Path(path).read_text())
    except FileNotFoundError:
        return {}
    except ValueError as error:
        stop(f"{path} cannot be read: {error!r}")


def read_entries():
    found = read_toml(ENTRIES)
    if found and ENTRIES not in read_toml(PROTECTED).get("files", []):
        stop(f"{ENTRIES} has to be one of the files in {PROTECTED}, so that nobody excuses himself")
    if found.keys() - {"library"}:
        stop(f"{ENTRIES} has [[library]] and nothing else")
    for entry in found.get("library", []):
        if set(entry) != set(FIELDS) or not all(isinstance(value, str) and value.strip() for value in entry.values()):
            stop(f"an entry of {ENTRIES} has not exactly lock, name, licence and reason: {entry!r}")
    return [tuple(entry[field] for field in FIELDS) for entry in found.get("library", [])]


def get_scanner(address, checksum, place):
    try:
        with urllib.request.urlopen(address, timeout=60) as answer:
            program = answer.read()
    except OSError as error:
        stop(f"{address} could not be fetched: {error!r}")
    digest = hashlib.sha256(program).hexdigest()
    if digest != checksum:
        stop(f"osv-scanner does not start, because its checksum is {digest} and not {checksum}")
    scanner = place / "osv-scanner"
    scanner.write_bytes(program)
    scanner.chmod(0o700)
    print(f"osv-scanner {VERSION}, SHA-256 {digest}")
    return scanner


def scan(address, checksum, locks):
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        words = [
            str(get_scanner(address, checksum, work)),
            "scan",
            "source",
            "--all-packages",
            "--allow-no-lockfiles",
            "--licenses=" + ",".join(LICENCES),
            "--format=json",
            "--verbosity=info",
        ]
        copies = []
        for number, lock in enumerate(locks):
            copy = work / str(number) / lock.rsplit("/", 1)[-1]
            copy.parent.mkdir()
            shutil.copyfile(lock, copy)
            copies.append((lock, copy))
            words.append("--lockfile=" + str(copy))
        done = subprocess.run(words, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return done, name, copies


def norm(path, root):
    if not os.path.isabs(path):
        path = os.path.join(root, path)
    return os.path.normpath(path)


def matches(entry, row):
    if entry[0] != row[0]:
        return False
    if row[2] is None:  # a Swift row, or a lock file that was not looked at
        return row[1] == "*" and entry[1] == "*"
    return (entry[1] == row[1] or entry[1] == "*") and entry[2] == row[2]


def package_rows(lock, package):
    info = package.get("package", {})
    name, version = info.get("name", ""), info.get("version", "")
    rows = []
    if not package.get("licenses") or "UNKNOWN" in package["licenses"]:
        rows.append((lock, name, "UNKNOWN", f"{lock}: nobody knows the licence of {name} {version}"))
    for violation in package.get("license_violations", []):
        rows.append((lock, name, violation, f"{lock}: {name} {version} has the licence {violation}, and that is not on the list"))
    return rows


def results_of(done):
    """The answer of osv-scanner, and everything that it has said beside it."""
    out, err = done.stdout.decode(errors="backslashreplace"), done.stderr.decode(errors="backslashreplace")
    if done.returncode not in (0, 1):
        print("\n".join((out + err).splitlines()[-20:]))
        stop(f"osv-scanner ended with {done.returncode}, and only 0 or 1 is right")
    try:
        return json.loads(out)["results"], err
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        stop(f"osv-scanner did not answer with JSON: {error!r}")


def look_at(address, checksum, locks):
    """What is wrong in each lock file, and one line about it."""
    done, work, copies = scan(address, checksum, locks)
    results, err = results_of(done)
    scanned = {norm(path, work) for path in SCANNED.findall(err)}
    rows, lines = [], []
    for lock, copy in copies:
        if norm(str(copy), work) not in scanned:
            rows.append((lock, None, None, f"osv-scanner did not look at {lock}"))
        found = [one.get("packages", []) for one in results if norm(one["source"]["path"], work) == norm(str(copy), work)]
        packages = [package for some in found for package in some]
        for package in packages:
            rows.extend(package_rows(lock, package))
        count = Counter(licence for package in packages for licence in package.get("licenses", []))
        lines.append(", ".join([f"{lock}: {len(packages)} libraries", *(f"{name} {n}" for name, n in sorted(count.items()))]))
    return rows, lines


def main():
    words = sys.argv[1:]
    address = words[words.index("--scanner") + 1] if "--scanner" in words else ADDRESS
    checksum = words[words.index("--sha256") + 1] if "--sha256" in words else CHECKSUM
    locks, swifts = lock_files()
    entries = read_entries()
    if not locks and not swifts:
        print("no lock file, so no library")
    rows, lines = look_at(address, checksum, locks) if locks else ([], [])
    rows += [(swift, "*", None, f"{swift}: osv-scanner knows no licences for Swift") for swift in swifts]
    red = [row[3] for row in rows if not any(matches(entry, row) for entry in entries)]
    for entry in entries:
        if not any(matches(entry, row) for row in rows):
            red.append(f"{ENTRIES}: {entry[0]} {entry[1]} {entry[2]} is not needed any more. Delete it")
    print(*(f"RED: {why}" for why in red), *lines, sep="\n")
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main())
