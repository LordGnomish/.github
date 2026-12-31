"""What stands in the lock files of a repository, and what osv-scanner says about it. What does not fit is a sentence for licences.py.

Requirements need their checksums (--hash). Without them osv-scanner works out what else pip would bring, and names that too.
"""

import hashlib
import http.client
import json
import posixpath
import re
import subprocess
import tempfile
import tomllib
import urllib.request
from collections import Counter, namedtuple
from pathlib import Path

VERSION = "2.8.1"
ADDRESS = "https://github.com/google/osv-scanner/releases/download/v2.8.1/osv-scanner_linux_amd64"
CHECKSUM = "57f5f728d1d2e5fe74c38e9e900d3ce707316b206360cfc3a798eb997d183b1f"
Library = namedtuple("Library", "name version licences violations where")  # where is None, or a text when it comes from somewhere else
CRATES = "registry+https://github.com/rust-lang/crates.io-index", "sparse+https://index.crates.io/"
OTHERS = """Package.resolved go.mod uv.lock poetry.lock Pipfile.lock pdm.lock pnpm-lock.yaml yarn.lock bun.lock bun.lockb
composer.lock Gemfile.lock gradle.lockfile packages.lock.json pubspec.lock mix.lock package.lock flake.lock MODULE.bazel.lock""".split()
FIXED = re.compile(r"([a-z0-9][\w.-]*)\s*(?:\[[^]]*\])?\s*==\s*(\d[\w.!+-]*)\s*(?:;.*)?", re.ASCII | re.IGNORECASE)
ANOTHER_FORM = (ValueError, KeyError, TypeError, AttributeError, RecursionError)  # the last one is for brackets that never end


def requirement_lines(text):
    """The lines of a requirements file as pip sees them, without comments and checksums."""
    text = "\n".join(text.splitlines())  # there are more line ends than one
    text = re.sub(r"(?m)^\s*#.*", "", text)  # such a comment ends with its line, even after a backslash
    lines = text.replace("\\\n", " ").split("\n")
    return [line for one in lines if (line := re.sub(r"\s#.*|\s--hash=\S+", "", one).strip())]


def requirement_pairs(text):
    """The pairs, and every line that is none. [more] behind a name and a condition behind ; do not matter."""
    found = {line: FIXED.fullmatch(line) for line in requirement_lines(text)}
    pairs = [((re.sub(r"[-_.]+", "-", one[1].lower()), one[2]), None) for one in found.values() if one]
    return pairs, [line for line, one in found.items() if not one]


def doubt(path, line, locks):
    """What is wrong with a line of requirements that is no pair. Options are harmless, when they bring nothing from elsewhere."""
    if not line.startswith("-"):
        return "leaves the version open"
    words = re.sub(r"[\"'\\]", "", line)  # pip takes an option in quotes too, behind another one, and by its beginning
    for option, what in re.findall(r"(?:^|\s)(-[rceif]|--(?:requirem|c|ed|i|py|ex|f)[\w-]*[\s=])\s*(\S*)", words):
        place = posixpath.normpath(posixpath.join(posixpath.dirname(path), what))
        if option.startswith(("-r", "-c", "--r", "--c")):
            fine = place in locks
        elif option.startswith(("-e", "--ed")):
            fine = re.fullmatch(r"(?!\.\.(\W|$)|/)[\w./-]+([\[#].*)?", place)
        else:
            fine = what.rstrip("/") == "https://pypi.org/simple"
        if not fine:
            return "brings something at which nobody looks"
    return None


def cargo_pairs(text):
    found = [one for one in tomllib.loads(text).get("package", []) if one.get("source") is not None]
    return [((one.get("name"), one.get("version")), None if one["source"] in CRATES else str(one["source"])) for one in found], []


def npm_pairs(text):
    packages = json.loads(text)["packages"]
    keys = [key for key, one in packages.items() if key and one.get("link") is not True]
    return [(npm_pair(key, packages[key]), npm_place(key, packages)) for key in keys], []


def npm_pair(key, one):
    """Without the field name it is what stands behind the last node_modules/ of the key, or else behind the last /."""
    return one.get("name", key.split("node_modules/" if "node_modules/" in key else "/")[-1]), one.get("version")


def npm_place(key, packages):
    """Where a library comes from, or None for npm itself. An address of npm with another name or version in it is for a namesake."""
    # What is bundled has no address: it lies inside of the package of its parent, npm never asks for it, and so it comes from there.
    while key and packages[key].get("inBundle") is True and "resolved" not in packages[key]:
        key = key.rpartition("/node_modules/")[0]
    name, version = npm_pair(key, packages[key])
    where = str(packages[key].get("resolved", "the lock file has no address"))
    return None if where == f"https://registry.npmjs.org/{name}/-/{name.split('/')[-1]}-{version}.tgz" else where


def listed(value, kind):
    """The value, when it is a list with nothing but this kind in it."""
    if not isinstance(value, list) or not all(isinstance(one, kind) for one in value):
        raise TypeError(f"no list of {kind.__name__}")
    return value


def reader(path):
    """What reads such a lock file, or None when it is no lock file."""
    *folders, name = path.split("/")
    if name.endswith(".txt") and ("requirements" in name or "constraints" in name or folders[-1:] == ["requirements"]):
        return requirement_pairs
    return {"Cargo.lock": cargo_pairs, "package-lock.json": npm_pairs, "npm-shrinkwrap.json": npm_pairs}.get(name)


def sort_files(paths):
    """Two sorted lists out of these paths: the lock files, and the other files at which nobody looks yet."""
    return sorted(filter(reader, paths)), sorted(path for path in paths if path.split("/")[-1] in OTHERS)


def read_locks(locks, problems):
    """The pairs of each lock file with which all is well, and where each one comes from: None, or the place when it is somewhere else."""
    read = {}
    for path, content in locks.items():
        try:
            places, others = reader(path)(content.decode())
            pairs = dict(sorted(places, key=lambda one: one[1] is not None))  # of a library that stands there twice the worse place counts
            if wrong := [pair for pair in pairs if not all(isinstance(text, str) and text for text in pair)]:
                raise ValueError(f"no name or no version: {wrong}")
        except ANOTHER_FORM as error:
            problems.append(f"{path} cannot be read: {type(error).__name__}: {error}")
            continue
        doubts = [f"{path}: the line {line!r} {why}" for line in others if (why := doubt(path, line, locks))]
        problems += doubts
        if not doubts:
            read[path] = pairs
    return read


def fetch(address, checksum):
    """osv-scanner itself. A program with another checksum is not even written down."""
    try:
        with urllib.request.urlopen(address, timeout=60) as answer:
            program = answer.read()
    except (OSError, http.client.HTTPException) as error:
        raise RuntimeError(f"{address} could not be fetched: {error!r}") from error
    if (digest := hashlib.sha256(program).hexdigest()) != checksum:
        raise RuntimeError(f"osv-scanner does not start, because its checksum is {digest} and not {checksum}")
    return program


def ask(program, contents, allowed):
    """The path of each copy, and what osv-scanner says about them. Nothing of it stays behind."""
    words = f"scan source --all-packages --allow-no-lockfiles --licenses={','.join(allowed)} --format=json --verbosity=info".split()
    copies = []
    with tempfile.TemporaryDirectory() as folder:
        scanner = Path(folder, "osv-scanner")
        scanner.write_bytes(program)
        scanner.chmod(0o700)
        for number, (path, content) in enumerate(contents.items()):
            name = path.split("/")[-1]
            if name.endswith(".txt"):  # osv-scanner does not know requirements/any.txt, and it wants to have the file behind a -r
                name, content = "requirements.txt", re.sub(rb"(?m)^[ \t]*(-r|--requirem)(.*\\\n)*.*", b"", content)
            copy = Path(folder, str(number), name)
            copy.parent.mkdir()  # one for each copy, so that nothing beside it counts
            copy.write_bytes(content)
            copies.append(str(copy))
        return copies, subprocess.run([scanner, *words, *(f"--lockfile={copy}" for copy in copies)], capture_output=True, timeout=300)


def read_log(done, copies, problems):
    """For each copy the numbers in its lines `Scanned …`. Every other line has to be a harmless one."""
    numbers = {copy: [] for copy in copies}
    for line in done.stderr.decode(errors="backslashreplace").splitlines():
        scanned = re.fullmatch(r"Scanned (.+) file and found (\d+) packages?", line)
        if scanned and scanned[1] in copies:
            numbers[scanned[1]].append(scanned[2])
        elif not re.fullmatch("Starting filesystem walk for root: /|No package sources found|End status: .*", line):
            problems.append(f"osv-scanner says: {line}")
    return numbers


def read_answer(done, copies, problems):
    """For each copy the libraries that osv-scanner names."""
    if done.returncode not in (0, 1):  # its answer can still be JSON with half of the libraries in it
        raise RuntimeError(f"osv-scanner ended with {done.returncode}, and only 0 or 1 is right")
    found = {copy: [] for copy in copies}
    try:
        for result in listed(json.loads(done.stdout)["results"], dict):
            libraries = found.setdefault(result["source"]["path"], [])
            for item in listed(result["packages"], dict):
                name, version = listed([item["package"]["name"], item["package"]["version"]], str)
                licences, violations = (listed(item.get(field, []), str) for field in ("licenses", "license_violations"))
                libraries.append(Library(name, version, licences, violations, None))
    except ANOTHER_FORM as error:
        raise RuntimeError(f"osv-scanner did not answer in its form: {type(error).__name__}: {error}") from error
    problems += [f"osv-scanner names a file that nobody has asked about: {path}" for path in found if path not in copies]
    return found


def placed(one, pairs):
    """The library. When it comes from somewhere else, nobody knows its licence, because osv-scanner speaks about its namesake."""
    for (name, version), where in pairs.items():
        if where is not None and version == one.version:
            # what npm has out of git comes under the address of the repository, in small letters
            if one.name == name or one.name.startswith("https://") and one.name[8:].lower() in where.replace(":", "/").lower():
                return Library(name, version, ["UNKNOWN"], [], where)
    return one


def misfits(pairs, numbers, libraries):
    """Whatever osv-scanner says about a lock file and does not fit to what stands in it."""
    named = Counter((one.name, one.version) for one in libraries)
    if len(numbers) != 1:
        yield f"osv-scanner has to look at it once, and it says so {len(numbers)} times"
    elif numbers != [str(len(pairs))]:
        yield f"{len(pairs)} libraries stand in it, and osv-scanner has found {numbers[0]}"
    yield from (f"{' '.join(one)} stands in it, and osv-scanner says nothing about it" for one in sorted(pairs.keys() - named.keys()))
    yield from (f"osv-scanner names {' '.join(one)}, and it does not stand in it" for one in sorted(named.keys() - pairs.keys()))
    yield from (f"osv-scanner names {' '.join(one)} {times} times" for one, times in sorted(named.items()) if times > 1)


def look_at(locks, allowed, address, checksum):
    """locks is a dict: the path of each lock file, and its content as bytes. allowed is the list of the good licences.
    Gives back two things. known is a dict: the path of each lock file for which the answer of osv-scanner fits, and the list
    of its libraries. problems is a list of sentences, one for each thing that is wrong.
    """
    known, problems = {}, []
    read = read_locks(locks, problems)
    if not read:
        return known, problems
    try:
        copies, done = ask(fetch(address, checksum), {path: locks[path] for path in read}, allowed)
        numbers = read_log(done, copies, problems)
        found = read_answer(done, copies, problems)
    except subprocess.TimeoutExpired:
        return known, [*problems, "osv-scanner has not ended after 300 seconds"]
    except (RuntimeError, OSError) as why:  # so nothing of the answer counts
        return known, [*problems, str(why)]
    for copy, (path, pairs) in zip(copies, read.items(), strict=True):
        libraries = [placed(one, pairs) for one in found[copy]]
        wrong = [f"{path}: {why}" for why in misfits(pairs, numbers[copy], libraries)]
        problems += wrong
        if not wrong:
            known[path] = libraries
    return known, problems
