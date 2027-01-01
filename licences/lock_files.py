"""What stands in the lock files of a repository, and what osv-scanner says about it. What does not fit is a sentence for licences.py.

A library is its kind, its name, its version and its place, and it needs its whole checksum, because without it anything can come.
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
WHOLE = r"(?-i:--hash=(?:sha256:[0-9a-f]{64}|sha384:[0-9a-f]{96}|sha512:[0-9a-f]{128}))"
FIXED = re.compile(rf"([a-z0-9][\w.-]*)\s*(?:\[[^]]*\])?\s*==\s*(\d[\w.!+-]*)\s*(?:;.*?)?(\s+{WHOLE})+", re.ASCII | re.IGNORECASE)
NO_CHECKSUM = "the lock file has no whole checksum"
# Only behind one of these does osv-scanner see the commit of a library.
GIT = r"(?:git|git\+ssh|git\+https|ssh)://.+#|(?:github|gitlab|bitbucket):.+#|https://.+\.git#|https://codeload\.github\.com/.+/tar\.gz/"
ANOTHER_FORM = (ValueError, KeyError, TypeError, AttributeError, RecursionError)  # the last one is for brackets that never end


def requirement_lines(text):
    """The lines of a requirements file as pip sees them, without comments."""
    if re.search(r"coding[:=](?!\s*(?i:utf-?8))", text):  # in a comment this tells pip how to read the file
        raise ValueError("pip reads it in another encoding than utf-8")
    text = "\n".join(text.splitlines())  # there are more line ends than one
    text = re.sub(r"(?m)^\s*#.*", "", text)  # such a comment ends with its line, even after a backslash
    lines = text.replace("\\\n", " ").split("\n")
    return [line for one in lines if (line := re.sub(r"\s#.*", "", one).strip())]


def plain(name):
    """The name of a library as PyPI spells it."""
    return re.sub(r"[-_.]+", "-", name.lower())


def requirement_libraries(text):
    """The libraries, and every line that is none. [more] behind a name and a condition behind ; do not matter."""
    found = [(line, FIXED.fullmatch(line)) for line in requirement_lines(text)]
    return [(plain(one[1]), one[2], None) for _, one in found if one], [line for line, one in found if not one]


def doubt(path, line, locks):
    """What is wrong with a line of requirements that is no library. Options are harmless, when they bring nothing from elsewhere."""
    if not line.startswith("-"):
        return "is not one version with its whole checksum (NAME==VERSION --hash=sha256:...)"
    # pip takes an option in quotes too, behind another one, and by its beginning. A $ can bring any other one,
    # and with --no-require-hashes a library can bring something that does not stand here.
    words = re.sub(r"[\"'\\]", "", line)
    for option, what in re.findall(r"(?:^|\s)(-[rceif]\s*|--(?:requirem|c|ed|i|py|ex|f)[\w-]*(?:=|\s+)|--no-r|\S*\$)(\S*)", words):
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


def cargo_libraries(text):
    found = [one for one in tomllib.loads(text).get("package", []) if one.get("source") is not None]
    return [(one.get("name"), one.get("version"), cargo_place(one)) for one in found], []


def cargo_place(one):
    """Where a library comes from, or None for crates.io itself. Without its checksum anything can come."""
    if one["source"] not in CRATES:
        return str(one["source"])
    return None if re.fullmatch("[0-9a-f]{64}", str(one.get("checksum"))) else NO_CHECKSUM


def npm_libraries(text):
    packages = json.loads(text)["packages"]
    keys = [key for key, one in packages.items() if key and one.get("link") is not True]
    return [(*npm_pair(key, packages[key]), npm_place(key, packages)) for key in keys], []


def npm_pair(key, one):
    """Without the field name it is what stands behind the last node_modules/ of the key, or else behind the last /."""
    return one.get("name", key.split("node_modules/" if "node_modules/" in key else "/")[-1]), one.get("version")


def npm_place(key, packages):
    """Where a library comes from, or None for npm itself. An address of npm with another name or version in it is for a namesake."""
    # What is bundled has no address and no checksum: it lies inside of the package of its parent, so it comes from there, and the
    # checksum of its parent is one for it too.
    while key and packages[key].get("inBundle") is True and "resolved" not in packages[key]:
        key = key.rpartition("/node_modules/")[0]
    name, version = npm_pair(key, packages[key])
    where = str(packages[key].get("resolved", "the lock file has no address"))
    if where != f"https://registry.npmjs.org/{name}/-/{name.split('/')[-1]}-{version}.tgz":
        return where
    whole = re.search(r"(?<!\S)sha512-[A-Za-z0-9+/]{86}==(?!\S)", str(packages[key].get("integrity")))
    return None if whole else NO_CHECKSUM


def listed(value, kind):
    """The value, when it is a list with nothing but this kind in it."""
    if not isinstance(value, list) or not all(isinstance(one, kind) for one in value):
        raise TypeError(f"no list of {kind.__name__}")
    return value


READERS = {"crates.io": cargo_libraries, "npm": npm_libraries, "PyPI": requirement_libraries}


def kind_of(path):
    """What osv-scanner calls the libraries in such a lock file, or None when it is no lock file."""
    *folders, name = path.split("/")
    if name.endswith(".txt") and ("requirements" in name or "constraints" in name or folders[-1:] == ["requirements"]):
        return "PyPI"
    return {"Cargo.lock": "crates.io", "package-lock.json": "npm", "npm-shrinkwrap.json": "npm"}.get(name)


def sort_files(paths):
    """Two sorted lists out of these paths: the lock files, and the other files at which nobody looks yet."""
    return sorted(filter(kind_of, paths)), sorted(path for path in paths if path.split("/")[-1] in OTHERS)


def called(kind, library):
    """What osv-scanner knows a library by: kind, name, version, commit. What npm has out of git is GIT for it, and has another name."""
    name, version, where = library
    commit = re.fullmatch(f"(?:{GIT})([0-9a-f]{{40}})", where or "")
    return ("GIT", "", version, commit[1]) if kind == "npm" and commit else (kind, name, version, commit[1] if commit else "")


def read_locks(locks, problems):
    """For each lock file with which all is well the number that osv-scanner has to count, and the libraries under what it calls them."""
    read = {}
    for path, content in locks.items():
        kind = kind_of(path)
        try:
            libraries, others = READERS[kind](content.decode())
            if wrong := [one[:2] for one in libraries if not all(isinstance(text, str) and text for text in one[:2])]:
                raise ValueError(f"no name or no version: {wrong}")
        except ANOTHER_FORM as error:
            problems.append(f"{path} cannot be read: {type(error).__name__}: {error}")
            continue
        doubts = [f"{path}: the line {line!r} {why}" for line in dict.fromkeys(others) if (why := doubt(path, line, locks))]
        problems += doubts
        if not doubts:
            stands = {}
            for library in dict.fromkeys(libraries):
                stands.setdefault(called(kind, library), []).append(library)
            # for npm it counts each one once, and in the other files as often as it stands there
            read[path] = len(stands) if kind == "npm" else len(libraries), stands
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
    plain = ",".join(licence for licence in allowed if " " not in licence)  # it takes no licence WITH an exception
    words = f"scan source --all-packages --allow-no-lockfiles --licenses={plain} --format=json --verbosity=info".split()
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
        words += [f"--lockfile={copy}" for copy in copies]
        return copies, subprocess.run([scanner, *words], cwd=folder, capture_output=True, timeout=300)  # a file called scan makes it warn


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
    """For each copy the libraries that osv-scanner names, with what it calls them."""
    if done.returncode not in (0, 1):  # its answer can still be JSON with half of the libraries in it
        raise RuntimeError(f"osv-scanner ended with {done.returncode}, and only 0 or 1 is right")
    found = {copy: [] for copy in copies}
    try:
        for result in listed(json.loads(done.stdout)["results"], dict):
            libraries = found.setdefault(result["source"]["path"], [])
            for item in listed(result["packages"], dict):
                package = {"commit": ""} | item["package"]
                kind, name, version, commit = listed([package[field] for field in ("ecosystem", "name", "version", "commit")], str)
                licences, violations = (listed(item.get(field, []), str) for field in ("licenses", "license_violations"))
                what = kind, "" if kind == "GIT" else name, version, commit
                libraries.append((what, Library(name, version, licences, violations, None)))
    except ANOTHER_FORM as error:
        raise RuntimeError(f"osv-scanner did not answer in its form: {type(error).__name__}: {error}") from error
    problems += [f"osv-scanner names a file that nobody has asked about: {path}" for path in found if path not in copies]
    return found


def placed(library, one):
    """A library with its licences. When it comes from somewhere else, nobody knows them, because osv-scanner speaks about its namesake."""
    name, version, where = library
    return one._replace(name=name) if where is None else Library(name, version, ["UNKNOWN"], [], where)


def misfits(number, stands, numbers, said):
    """Whatever osv-scanner says about a lock file and does not fit to what stands in it."""
    if len(numbers) != 1:
        yield f"osv-scanner has to look at it once, and it says so {len(numbers)} times"
    elif numbers != [str(number)]:
        yield f"{number} libraries stand in it, and osv-scanner has found {numbers[0]}"
    named = Counter(what for what, _ in said)
    for name, version, _ in [library for what in stands if what not in named for library in stands[what]]:
        yield f"{name} {version} stands in it, and osv-scanner says nothing about it"
    for what, one in dict(said).items():
        if what not in stands:
            yield f"osv-scanner names {one.name} {one.version} of {what[0]}, and it does not stand in it"
        if named[what] > 1:
            yield f"osv-scanner names {one.name} {one.version} {named[what]} times"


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
    for copy, (path, (number, stands)) in zip(copies, read.items(), strict=True):
        wrong = [f"{path}: {why}" for why in misfits(number, stands, numbers[copy], found[copy])]
        problems += wrong
        if not wrong:
            said = dict(found[copy])
            known[path] = [placed(library, said[what]) for what, libraries in stands.items() for library in libraries]
    return known, problems
