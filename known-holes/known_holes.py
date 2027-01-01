#!/usr/bin/env python3
"""Does a library or a downloaded program that this repository uses have a known hole? Every exception ends.

It asks osv-scanner about each lock file that git knows, in a pull request and in its base, with one copy of the
database for both. It only reads. The exceptions of a repository stand in its .github/known-holes.toml:

    [[hole]]
    number = "RUSTSEC-2020-0071"    # any number that the database has for this hole
    kind = "crates.io"              # or npm, Go, Swift, PyPI, GIT
    name = "time"                   # for Swift and GIT the address, like github.com/apple/swift-nio
    lock = "calendar/Cargo.lock"    # the same hole in another lock file needs an entry of its own
    versions = ["0.1.40"]           # all that have this hole there now, and maybe the next one
    needed_by = "our calendar"
    reason = "we never ask for the local time"
    last_day = 2027-02-15           # at most 60 days away

An entry counts only for what the base has too: the same hole, in the same version of the library, in the same lock file.
So a pull request cannot bring a hole and excuse it, and before a lock file moves, its hole has to be repaired. If a new
version still has the hole, a pull request of its own adds it to the entry first. Then the base has it, and it may come.
A database that was not changed in the last 7 days is red. Only the one for Swift changes seldom, so its age is just named.
Whether a lock file fits its manifest is not looked at here: cargo --locked and npm ci do that.

A file can also download a program from the releases at GitHub. When programs.py knows it, osv-scanner is asked about it like
about a library, and the file with the address stands in the place of the lock file. Every other program needs an entry:

    [[program]]
    name = "example/tool"
    tags = ["v0.3.0"]               # exactly these, in every file
    looked_after_by = "The owner of this repository"
    reason = "our language has no other compiler"
    last_day = 2027-02-15           # at most 60 days away

It counts only when the base has this program with this tag too, or when an entry of the base names this tag. So for a new
tag the entry comes first, in a pull request of its own. No entry excuses an address that leaves the version open.

OSV itself is asked about both kinds of programs too, by the repository and the tag, because it knows holes that no database of
osv-scanner has. Such a hole has the kind GIT, and the tag is its version. Only a name that programs.py or an entry has goes there,
and never that of one of our own repositories, because it may be a private one. GITHUB_REPOSITORY_OWNER says who we are. OSV says
the same when it knows no hole and when it does not know the repository. So it is also asked about an old version that has holes
for sure, and its silence about a program with an entry proves nothing.
"""

import argparse
import datetime
import email.utils
import functools
import hashlib
import http.client
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
import zipfile
import zlib
from collections import namedtuple
from pathlib import Path, PurePosixPath

sys.dont_write_bytecode = True  # nothing new may lie in the folder of the action
sys.path.append(str(Path(__file__).resolve().parent))  # python3 -I leaves it out
import programs

os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"  # git shows what a commit has, and not what somebody put in its place
SCANNER = "https://github.com/google/osv-scanner/releases/download/v2.8.1/osv-scanner_linux_amd64"
VERSION = SCANNER.split("/")[-2].removeprefix("v")
CHECKSUM = "57f5f728d1d2e5fe74c38e9e900d3ce707316b206360cfc3a798eb997d183b1f"
DATABASE = "https://osv-vulnerabilities.storage.googleapis.com"
OSV = "https://api.osv.dev/v1/query"
SURE = "caddyserver/caddy", "v2.4.6"  # this one has known holes, and they stay
LONGEST = 5_000_000  # bytes in an answer of OSV. The longest one that we have seen has 3.2 million
NEEDED = {"id", "aliases", "withdrawn", "summary", "affected", "package", "ecosystem", "name", "versions", "ranges", "type", "events"}
NEEDED |= {"introduced", "fixed", "last_affected", "database_specific", "informational"}

LIST = PurePosixPath(".github/known-holes.toml")
FIELDS = {"number": str, "kind": str, "name": str, "lock": str, "versions": list, "needed_by": str, "reason": str, "last_day": datetime.date}
PROGRAM = {"name": str, "tags": list, "looked_after_by": str, "reason": str, "last_day": datetime.date}
MOST_DAYS = 60

# Each lock file with the folder of its database. All files with requirements belong to PyPI.
LOCKS = {"Cargo.lock": "crates.io", "package-lock.json": "npm", "npm-shrinkwrap.json": "npm", "go.mod": "Go", "Package.resolved": "SwiftURL"}
REQUIREMENTS = re.compile(r"(requirements[^/]*|(^|/)requirements/[^/]+)\.txt$")
# The lines of requirements that leave nothing open. pip reads every option of a line, also in quotes and by its first letters.
# With --no-require-hashes a library may bring others that do not stand here, and pip puts a value in the place of ${NAME}.
# At another index, or in a folder like the one of --find-links, another library can have the same name.
CLEAR = re.compile(
    r"""[a-z0-9][\w.-]* (\[[\w,. -]*\])? \s*==\s* \d[\w.!+-]* \s*(;(?!.*\s-)[^$]*)?  # one version, and perhaps for which machines
    | (-e\s*|--editable[\s=]+)(?!\S*\.\.)\.[^\s"'\\$]* | \.(\[[^\s$]*\])?  # a folder of our own
    | --(no-index|no-binary|only-binary|prefer-binary|require-hashes|pre|all-releases|only-final|use-feature)
        ([\s=]+(?!-)[^\s"'\\$]+)?  # one option that brings no library""",
    re.VERBOSE | re.IGNORECASE | re.ASCII,
)

# Each manifest with the lock file that it needs beside it or above it, and with its form.
MANIFESTS = {"Cargo.toml": ("Cargo.lock", tomllib.loads), "pyproject.toml": ("requirements.txt", tomllib.loads)}
MANIFESTS |= {"package.json": ("package-lock.json", json.loads), "Package.swift": ("Package.resolved", str), "project.pbxproj": ("Package.resolved", str)}
# Xcode puts its lock file deep into the project, and requirements can have a folder. They speak for the folder above.
DEEP = re.compile(r"[^/]*\.(xcodeproj|xcworkspace)/.*|requirements/[^/]*$")
# How a manifest names libraries: in tables, or in the words of Swift and Xcode.
TABLES = re.compile(r"((dev|build|optional|peer)[-_]?)?dependencies|dependency-groups|requires", re.IGNORECASE)
SWIFT = re.compile(r"\.package\([^)]*\b(url|id):|XCRemoteSwiftPackageReference")

# The harmless lines in the log of osv-scanner. The source of this version has no others for a run like ours.
HARMLESS = r"""Starting filesystem walk for root: /|No package sources found|Filtered \d+ local/unscannable package/s from the scan\.
Scanned (?:{copy}) file and found \d+ packages?|Skipping call analysis on '(?:{copy})' as it is disabled in offline mode
End status: \d+ dirs visited, \d+ inodes visited, \d+ Extract calls, [\d.hmnsµ]+ elapsed, [\d.hmnsµ]+ wall time
Loaded (\S+) local db from {place}/osv-scalibr/\1/all\.zip"""

# A known hole. The library has its kind before its name, and the numbers are all that the database has for the hole.
Hole = namedtuple("Hole", "library version lock numbers")


class Commit:
    """What git knows in one commit: every file, for each lock file the folder of its database, the downloads, and the exceptions."""

    def __init__(self, name):
        self.name = f"{name} ({git('rev-parse', name).strip()})"
        listing = git("ls-tree", "-r", "-z", "--full-tree", name)
        self.files = {PurePosixPath(path): content for content, path in re.findall(r"\d+ blob (\w+)\t([^\0]+)\0", listing)}
        self.locks = {path: LOCKS.get(path.name, "PyPI") for path in self.files if path.name in LOCKS or REQUIREMENTS.search(str(path))}
        self.downloads = programs.find(name, stop)
        self.entries, self.program_entries = self.read(LIST, both_kinds) if LIST in self.files else ([], [])

    def read(self, path, form=str):
        try:
            return form(git("cat-file", "blob", self.files[path]))
        except (ValueError, KeyError) as error:
            stop(f"{path} in {self.name} cannot be read: {error!r}")


def both_kinds(text):
    """The entries for holes, and those for programs."""
    return [[dict(entry) for entry in tomllib.loads(text).get(kind, [])] for kind in ("hole", "program")]


def git(*words):
    return subprocess.run(["git", *words], check=True, stdout=subprocess.PIPE).stdout.decode(errors="backslashreplace")


def stop(why):
    """The end, and red. What nobody could look at never counts as no holes."""
    print(f"RED: {why}. So nobody knows whether there is a hole.")
    sys.exit(1)


def swift_pins(text):
    """A Package.resolved for osv-scanner. It passes over the old form and over addresses for ssh, without a word."""
    resolved, pins = json.loads(text), []
    for pin in resolved.get("object", resolved)["pins"]:
        address = pin.get("location") or pin["repositoryURL"]
        address = re.sub(r"^(\w+://)?([^/@]*@)?(www\.)?", "", address).replace(":", "/").rstrip("/")
        pins.append({"location": address.lower(), "state": {"version": pin["state"].get("version")}})
    return json.dumps({"pins": pins})


def requirement_lines(text):
    """The lines of a requirements file as pip sees them, without comments and checksums."""
    for line in text.split("\n")[:2]:  # here a comment can tell pip how to read the whole file
        if (other := re.match(r"#.*?coding[:=]\s*([-\w.]+)", line)) and other[1].lower() not in ("utf-8", "utf8"):
            raise ValueError(f"pip reads it as {other[1]}")
    text = "\n".join(text.splitlines())  # there are more line ends than one
    text = re.sub(r"(?m)^\s*#.*", "", text)  # such a comment ends with its line, even after a backslash
    lines = text.replace("\\\n", " ").split("\n")
    return [line for one in lines if (line := re.sub(r"\s#.*|\s--hash=[^\s$]+", "", one).strip())]


def names_library(manifest):
    """Does a manifest name a library that is not a folder of our own?"""
    if isinstance(manifest, str):
        return SWIFT.search(re.sub(r"(?m)^\s*//.*", "", manifest))
    parts = [(name, part) for name, part in manifest.items() if isinstance(part, dict | list)]
    tables = [part.values() if isinstance(part, dict) else part for name, part in parts if TABLES.fullmatch(name)]
    foreign = [one for table in tables for one in table if not (isinstance(one, dict) and "path" in one)]
    return bool(foreign) or any(names_library(part) for _, part in parts if isinstance(part, dict))


def unknown(commit, libraries):
    """Every place where nobody knows what gets into the program, or cannot ask for it, in words."""
    homes = {(commit.locks[lock], PurePosixPath(DEEP.sub("x", str(lock))).parent) for lock, _ in libraries}  # an empty lock file fixes nothing
    for path in commit.files:
        if path.name in MANIFESTS:
            needed, form = MANIFESTS[path.name]
            locked = any((LOCKS.get(needed, "PyPI"), folder) in homes for folder in path.parents)
            if not locked and names_library(commit.read(path, form)):
                yield f"{path} names a library, but there is no {needed} with libraries beside it or above it"
    for path in (lock for lock, kind in commit.locks.items() if kind == "PyPI"):
        for line in commit.read(path, requirement_lines):
            other = re.fullmatch(r"(?:-r|-c|--requirement|--constraint)[\s=]*(.+)", line)
            known = other and PurePosixPath(os.path.normpath(path.parent / other[1])) in commit.locks  # it is looked at by itself
            if not known and not CLEAR.fullmatch(line):
                yield f"{path} leaves open what comes with this line: {line}"
    for lock, library in libraries:
        package = library["package"]
        if not package["version"][:1].isdigit() and "source=LOCAL" not in package.get("purl", ""):
            yield f"{lock} has {package['name']} without a version that the database can be asked for"


def fetch(address, question=None):
    """What lies at an address, or what it answers to a question, and when it was changed there."""
    try:
        with urllib.request.urlopen(address, question, timeout=60) as answer:
            start = answer.read(LONGEST + 1) if question else b""
            if len(start) > LONGEST:
                stop(f"The answer of {address} is longer than {LONGEST} bytes")
            return start + answer.read(), answer.headers["Last-Modified"]  # only a read to the end sees that something is missing
    except (OSError, http.client.HTTPException) as error:
        stop(f"{address} could not be fetched completely: {error!r}")


def get_scanner(address, place):
    """osv-scanner, ready to start. A program with another checksum is not even written down."""
    program, _ = fetch(address)
    if (checksum := hashlib.sha256(program).hexdigest()) != CHECKSUM:
        stop(f"osv-scanner does not start, because its checksum is {checksum} and not {CHECKSUM}")
    scanner = place / "osv-scanner"
    scanner.write_bytes(program)
    scanner.chmod(0o700)
    print(f"osv-scanner {VERSION}, SHA-256 {checksum}")
    return scanner


def shorten(fields):
    """A part of an advisory with only what is needed. osv-scanner drops an advisory with a field that it does not know, without a word."""
    if fields.get("ecosystem") == "SwiftURL":
        fields["name"] = fields["name"].lower()  # the name is an address, so capital letters make no difference
    return {name: value for name, value in fields.items() if name in NEEDED}


def get_database(kind, address, place):
    """Puts the database for one kind of library where osv-scanner looks for it."""
    copy = place / "osv-scalibr" / kind / "all.zip"
    if copy.exists():  # so the second commit is asked against the same copy
        return
    copy.parent.mkdir(parents=True)
    content, changed = fetch(f"{address}/{kind}/all.zip")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as pack, zipfile.ZipFile(copy, "w") as short:
            for name in pack.namelist() or stop(f"The database for {kind} is empty"):
                short.writestr(name, json.dumps(json.loads(pack.read(name), object_hook=shorten)))
    except (zipfile.BadZipFile, zlib.error, ValueError) as error:
        stop(f"The database for {kind} is cut off or broken: {error!r}")
    now, checksum = datetime.datetime.now(datetime.UTC), hashlib.sha256(content).hexdigest()
    print(f"Database for {kind}: fetched {now:%Y-%m-%d %H:%M:%S} UTC, last changed {changed}, SHA-256 {checksum}")
    date = email.utils.parsedate_tz(changed)
    # Five minutes, because the clock of a machine may be a little late, and a database is often only seconds old.
    if kind != "SwiftURL" and not (date and -5 * 60 <= now.timestamp() - email.utils.mktime_tz(date) <= 7 * 24 * 60 * 60):
        stop(f"The database for {kind} does not say that it was changed in the last 7 days")


def copy_locks(commit, place):
    """Puts each lock file into a folder of its own, away from every osv-scanner.toml. Returns which copy is which lock file."""
    copies = {}
    forms = {"SwiftURL": swift_pins, "PyPI": lambda text: "\n".join(filter(CLEAR.fullmatch, requirement_lines(text)))}
    for path, kind in commit.locks.items():
        copy = Path(tempfile.mkdtemp(prefix=f"{len(copies):04}-", dir=place), "requirements.txt" if kind == "PyPI" else path.name)
        copies[str(copy)] = path
        copy.write_text(commit.read(path, forms.get(kind, str)))
        if kind == "Go" and (sums := path.with_name("go.sum")) in commit.files:
            copy.with_name("go.sum").write_text(commit.read(sums))  # before Go 1.17 only this file names every library
    return copies


def run(scanner, copies):
    """What osv-scanner answers, and which files it has looked at. Its answer leaves out a lock file without a library, but its log names every one."""
    words = ["--offline", "--all-packages", "--allow-no-lockfiles", "--verbosity=info", "--format=json", *(f"--lockfile={copy}" for copy in copies)]
    place = {"OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY": str(scanner.parent)}
    # In its own folder, because it warns when a file has the name of one of its commands, like scan.
    done = subprocess.run([scanner, "scan", "source", *words], cwd=scanner.parent, env=place, capture_output=True, text=True, check=False)
    # For a hole it ends with 1, even if it could not look at something else, like a library from git. Only its log tells that.
    harmless = HARMLESS.replace("\n", "|").format(place=re.escape(str(scanner.parent)), copy="|".join(map(re.escape, copies)))
    if (bad := [line for line in done.stderr.splitlines() if not re.fullmatch(harmless, line)]) or done.returncode not in (0, 1):
        files = ", ".join(f"{Path(copy).parent.name} is {path}" for copy, path in copies.items())
        stop(f"osv-scanner could not look at everything ({files}): {' '.join(bad) or done.returncode}")
    return json.loads(done.stdout)["results"], re.findall(r"(?m)^Scanned (.+) file and found \d+ packages?$", done.stderr)


def make_locks(downloads, place, number):
    """Puts a lock file for each download into a folder of its own, numbered from here on. Returns the file and the program of each copy."""
    made = {}
    for download, call in ((download, call) for download in downloads for call in programs.calls(download)):
        name, text = programs.FORMS[call[0]]
        copy = Path(tempfile.mkdtemp(prefix=f"{number + len(made):04}-", dir=place), name)
        copy.write_text(text.format(*call[1:]))
        made[str(copy)] = PurePosixPath(download.file), call
    return made


def may_ask(name, keepers):
    """May OSV hear this name? Only if somebody has looked at it and it is not one of our own. A variable can stand for one of those."""
    ours = os.environ.get("GITHUB_REPOSITORY_OWNER") or stop("GITHUB_REPOSITORY_OWNER does not say which repositories are our own")
    plain = re.fullmatch(r"([\w.-]+)/[\w.-]+", name)
    return plain and plain[1] != ours.lower() and name in {*programs.TABLE, *(kept for kept, _ in keepers)}


@functools.cache
def ask_osv(address, name, tag, who):
    """The numbers of each hole that OSV has for a tag of a repository at GitHub. Both commits get the same answer."""
    question = {"package": {"ecosystem": "GIT", "name": f"https://github.com/{name}"}, "version": tag}
    content, _ = fetch(address, json.dumps(question).encode())
    try:
        answer = json.loads(content)
        holes = [sorted([one["id"]] + one.get("aliases", [])) for one in answer.get("vulns", []) if not one.get("withdrawn")]
        if answer.keys() - {"vulns"} or {type(number) for numbers in holes for number in numbers} - {str}:  # next_page_token: only a part
            raise ValueError(content[:200])
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        stop(f"The answer of {address} about {name} {tag} is cut off or broken: {error!r}")
    doubt = f", and perhaps it does not know this program. {who} looks after it" if who and not holes else ""
    print(f"OSV has {len(holes)} advisories about {name} {tag}{doubt}")
    return holes


def osv_holes(download, address, holes, who):
    """The holes that OSV has for a download, but not those that osv-scanner has named already for this version in this file."""
    if not ask_osv(address, *SURE, None):
        stop(f"{address} does not know the holes of {' '.join(SURE)} any more")
    file = PurePosixPath(download.file)
    mine = [(f"{kind} {name}", version, file) for kind, name, version in programs.calls(download)]
    known = {number for hole in holes if hole[:3] in mine for number in hole.numbers}
    for name in sorted({download.name, download.as_written}):  # OSV has most names in small letters, and some as they are at GitHub
        for numbers in ask_osv(address, name, download.tag, who):
            if not known & set(numbers):
                yield Hole(f"GIT github.com/{download.name}", download.tag, file, numbers)
            known |= set(numbers)


def look_at(commit, scanner, copies, made):
    """The libraries that osv-scanner finds in all these files, each with its copy. A made one has to have its program, and nothing else."""
    files = copies | {copy: file for copy, (file, _) in made.items()}
    results, looked = run(scanner, files)
    answers = [(source["source"]["path"].replace("/go.sum", "/go.mod"), library) for source in results for library in source["packages"]]
    if wrong := [str(path) for copy, path in files.items() if looked.count(copy) != 1]:
        stop(f"osv-scanner did not look exactly once at {', '.join(wrong)} in {commit.name}")
    for copy, (file, call) in made.items():
        said = [tuple(map(library["package"].get, ("ecosystem", "name", "version"))) for path, library in answers if path == copy]
        if said != [call]:
            stop(f"osv-scanner was asked about {' '.join(call)} for {file} in {commit.name}, and it has looked at {said}")
    return answers


def ask(commit, scanner, given, keepers):
    """The libraries in the lock files of a commit, each with its lock file. Then the holes, also of the downloads, and the unmaintained."""
    copies = copy_locks(commit, scanner.parent)
    made = make_locks(commit.downloads, scanner.parent, len(copies))
    for kind in sorted({*commit.locks.values(), *(call[0] for _, call in made.values())}):
        get_database(kind, given.database, scanner.parent)
    answers = look_at(commit, scanner, copies, made)
    libraries = [(copies[copy], library) for copy, library in answers if copy not in made]
    print(f"{commit.name}: {len(libraries)} libraries in {len(copies)} lock files: {', '.join(map(str, copies.values()))}")
    if commit.downloads:
        print(f"{commit.name} downloads {', '.join(f'{one.name} {one.tag} ({one.file})' for one in commit.downloads)}")
    holes, unmaintained = sort_out(libraries + [(made[copy][0], library) for copy, library in answers if copy in made])
    for download in commit.downloads:
        if programs.fixed(download.tag) and may_ask(download.name, keepers):
            holes += osv_holes(download, given.osv, holes, keepers.get((download.name, download.tag)))
    return libraries, holes, unmaintained


def sort_out(libraries):
    """The holes, and apart from them the libraries that nobody looks after any more."""
    holes, unmaintained = [], []
    for lock, library in libraries:
        package = library["package"]
        name = f"{package['ecosystem'].removesuffix('URL')} {package['name']}"
        advisories = {one["id"]: one for one in library.get("vulnerabilities", [])}
        for group in library.get("groups", []):  # one group is one hole, with all its numbers
            hole = Hole(name, package["version"], lock, group["aliases"])
            (unmaintained if only_unmaintained([advisories[number] for number in group["ids"]]) else holes).append(hole)
    return holes, unmaintained


def only_unmaintained(advisories):
    """Do they say no more than that nobody looks after a library? RustSec has a mark for that. GitHub copies only the title."""
    marks = [(place.get("database_specific", {}).get("informational"), one.get("summary")) for one in advisories for place in one["affected"]]
    return all(("unmaintained", one.get("summary")) in marks for one in advisories)


def meant(entry, holes):
    """The holes that an entry is for."""
    wanted = f"{entry['kind']} {entry['name']}".lower(), entry["lock"]
    return [hole for hole in holes if (hole.library.lower(), str(hole.lock)) == wanted and entry["number"] in hole.numbers]


def fault(entry, fields, today):
    """What is wrong with an entry that needs these fields, in words, or nothing if it is right."""
    if missing := [field for field, form in fields.items() if type(entry.get(field)) is not form or not str(entry[field]).strip()]:
        return f"has nothing usable as {', '.join(missing)}"
    if entry["last_day"] < today:
        return "is over"
    if entry["last_day"] > today + datetime.timedelta(days=MOST_DAYS):
        return f"has a last day that is more than {MOST_DAYS} days away"
    return None


def named(commit, today):
    """Who looks after a program with a tag, for each one that the entries of a commit name, as far as they are right."""
    right = [entry for entry in commit.program_entries if not fault(entry, PROGRAM, today)]
    return {(entry["name"].lower(), str(tag)): entry["looked_after_by"] for entry in right for tag in entry["tags"]}


def look_after(head, base, today):
    """What is red about the entries for programs, and about the downloads that osv-scanner is not asked about, in words."""
    for entry in head.program_entries:
        name = f"The entry for the program {str(entry.get('name', 'without a name')).lower()}"
        if why := fault(entry, PROGRAM, today):
            yield f"{name} {why}"
        else:
            print(f"{name} is used until {entry['last_day']}. {entry['looked_after_by']} looks after it")
    now, before = named(head, today), {(one.name, one.tag) for one in base.downloads} | named(base, today).keys()
    for download in head.downloads:
        file, name, tag, _ = download
        if not programs.fixed(tag):
            yield f"{file} leaves open which version of {name} it downloads. Write the whole tag into the address"
        elif name in programs.TABLE:
            if not programs.calls(download):
                yield f"{file} downloads {name} {tag}, and osv-scanner can only be asked about a version like 1.2.3"
        elif (name, tag) not in now:
            yield f"{file} downloads {name} {tag}, and nobody looks after it: programs.py does not know it, and no entry has this tag"
        elif (name, tag) not in before:
            yield f"{file} downloads {name} {tag}. The entry for it is new here. It counts as soon as the base has it"


def mistake(entry, holes, before, today):
    """Why an entry does not count for these holes, in words, or nothing if it does. Before are the holes of the base."""
    if why := fault(entry, FIELDS, today):
        return why
    if not (mine := meant(entry, holes)):
        return "is for a hole that is not there. Delete it"
    for hole in mine:
        old = {one.version for one in before if (one.library, one.lock) == (hole.library, hole.lock) and set(one.numbers) & set(hole.numbers)}
        if not old:
            return "is for a hole that the base does not have there. No entry excuses it. For a move: repair the hole first, then move the file"
        if hole.version not in old:
            way = "Repair the hole, or first bring the entry with this version, in a pull request of its own"
            why = "That works because an entry may name a version before it comes, and then the base has the entry"
            return f"does not count for {hole.version}, which the base does not have there. {way}. {why}"
    if not (versions := {hole.version for hole in mine}) <= set(map(str, entry["versions"])):
        return f"has to name all versions that have this hole now: {', '.join(sorted(versions))}"
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    # GitHub shows a pull request as if it were merged, so there the base is the first parent. On main the base is main itself.
    parser.add_argument("--base", default="HEAD^1" if os.environ.get("GITHUB_REF", "").startswith("refs/pull/") else "HEAD", help="where the change goes")
    parser.add_argument("--scanner", default=SCANNER, help="the address of osv-scanner, its checksum is always compared")
    parser.add_argument("--database", default=DATABASE, help="the address with a folder for each kind of library")
    parser.add_argument("--osv", default=OSV, help="the address that is asked about the tags of repositories at GitHub")
    given = parser.parse_args()
    head, today = Commit("HEAD"), datetime.datetime.now(datetime.UTC).date()
    with tempfile.TemporaryDirectory() as folder:
        scanner = get_scanner(given.scanner, Path(folder))
        libraries, holes, unmaintained = ask(head, scanner, given, keepers := named(head, today))
        base = Commit(given.base) if (head.entries or head.program_entries) and given.base != "HEAD" else head
        # Only an entry for a hole needs the holes of the base. Without one, a base that nobody can look at can be repaired.
        before = ask(base, scanner, given, keepers)[1] if head.entries and base is not head else [*holes]
    for entry in base.entries:
        if not mistake(entry, before, before, today):  # then every version that it names is one that the base has
            before += [hole._replace(version=str(version)) for hole in meant(entry, before) for version in entry["versions"]]
    red, excused = [*unknown(head, libraries), *look_after(head, base, today)], []
    for entry in head.entries:
        name = f"The entry {entry.get('number')} for {entry.get('kind')} {entry.get('name')} in {entry.get('lock')}"
        if why := mistake(entry, holes, before, today):
            red.append(f"{name} {why}")
        else:
            print(f"{name} is used until {entry['last_day']}")
            excused += meant(entry, holes)
    for hole in unmaintained:
        print(f"{hole.library} {hole.version} in {hole.lock} has nobody any more who looks after it: {', '.join(hole.numbers)}")
    red += [f"{hole.library} {hole.version} in {hole.lock} has a known hole: {', '.join(hole.numbers)}" for hole in holes if hole not in excused]
    for why in red:
        print(f"RED: {why}")
    return bool(red)


if __name__ == "__main__":
    sys.exit(main())
