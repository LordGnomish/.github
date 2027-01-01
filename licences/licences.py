#!/usr/bin/env python3
"""Red when a library of this repository has a licence that is not on the list, or when nobody can say what its licence is.

lock_files.py reads the lock files that git has in HEAD, and asks osv-scanner about them. Nobody knows the licence of a
library that comes from somewhere else than crates.io, npm or PyPI, because osv-scanner speaks about its namesake there.
There are other files with libraries at which nobody looks yet, so each of them is red. So is a manifest that names
libraries when no lock file says which ones come. Whether a lock file fits its manifest is not looked at here: cargo
--locked and npm ci do that. The exceptions stand in .github/licences.toml:

    [[library]]
    lock = "crates/Cargo.lock"
    name = "strange"
    version = "0.2.3"
    licence = "GPL-3.0-only"  # or UNKNOWN, or "UNKNOWN, from git+https://example.com/strange#1111" with exactly this place
    reason = "Only a tool for the tests. Nothing of it goes out."
    waits_until = 2027-01-20

    [[file]]
    path = "MODULE.bazel.lock"
    sha256 = "..."  # of exactly this content
    reason = "Looked through by hand: the rules of Bazel and nothing else."
    waits_until = 2027-01-20

An entry is for exactly this and for nothing else. It counts only when exactly the same one stands in the base too. So
nobody brings a library and excuses it in one step: the entry comes first, in a pull request of its own. While nothing
needs it, it waits until its day, and that is at most 30 days away. After that it is red until somebody deletes it.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True  # nothing may lie beside the files that checks.toml names
sys.path.append(str(Path(__file__).resolve().parent))  # python3 -I leaves this folder out
import lock_files
import manifests

LIST = ".github/licences.toml"
THINGS = {"library": ["lock", "name", "version", "licence"], "file": ["path", "sha256"]}  # what an entry is for
SPDX = r"(?!AND|OR|WITH|NONE|NOASSERTION|LicenseRef-)[a-zA-Z0-9.-]+"  # one name in an expression, and no name begins like these
# MPL-2.0 is on the list because it asks only that changed files of the library itself
# stay open, and we change none. A licence WITH an exception counts only when exactly this pair stands here.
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


def git(*words):
    return subprocess.run(["git", *words], check=True, stdout=subprocess.PIPE).stdout.decode(errors="backslashreplace")


def content(path):
    """What git has in HEAD, as the bytes that it is."""
    return subprocess.run(["git", "cat-file", "blob", f"HEAD:{path}"], check=True, stdout=subprocess.PIPE).stdout


def thing(kind, entry):
    """What an entry is for. Another form is a ValueError."""
    fields = [*THINGS[kind], "reason", "waits_until"]
    if not isinstance(entry, dict) or sorted(entry) != sorted(fields):
        raise ValueError(f"an entry of [[{kind}]] has {', '.join(fields)} and nothing else, and not {entry}")
    if type(entry["waits_until"]) is not datetime.date:  # for isinstance a date with a time is a date, too
        raise ValueError(f"waits_until has to be a day: {entry}")
    if not all(isinstance(entry[field], str) and entry[field].strip() for field in fields[:-1]):
        raise ValueError(f"everything but waits_until has to be a text with something in it: {entry}")
    return kind, *(entry[field] for field in THINGS[kind])


def read_list(commit):
    """The entries in this commit, each one under what it is for, and why the list is not right. Then it has no entry."""
    done = subprocess.run(["git", "cat-file", "blob", f"{commit}:{LIST}"], capture_output=True, check=False)
    entries = {}
    try:
        for kind, found in tomllib.loads(done.stdout.decode()).items():  # when there is no list, this is empty
            if kind not in THINGS or not isinstance(found, list):
                raise ValueError(f"it has [[library]] and [[file]], and not {kind}")
            for entry in found:
                if (what := thing(kind, entry)) in entries:
                    raise ValueError(f"two entries are for {' '.join(what[1:])}")
                entries[what] = entry
    except (ValueError, RecursionError) as why:
        return {}, str(why)
    return entries, None


def is_good(licence):
    """Is this an SPDX expression with which the list is content? AND needs every side, and OR needs one. Anything else is not good."""
    words = re.findall(r"[()]|[^ ()]+", licence)
    try:
        return read(words, ["OR", "AND"]) and not words
    except (ValueError, IndexError, RecursionError):
        return False


def read(words, signs):
    """Takes one expression out of these words. AND binds closer than OR, so it is read inside of it."""
    if not signs:
        return read_one(words)
    sides = [read(words, signs[1:])]
    while words[:1] == signs[:1]:
        words.pop(0)
        sides.append(read(words, signs[1:]))
    return any(sides) if signs[0] == "OR" else all(sides)


def read_one(words):
    """One licence, perhaps WITH an exception, or an expression in brackets."""
    word = words.pop(0)
    if word == "(":
        good = read(words, ["OR", "AND"])
        if words.pop(0) != ")":
            raise ValueError("a bracket stays open")
        return good
    if words[:1] == ["WITH"]:
        word = " ".join([word, *words[:2]])
        del words[:2]
    if not re.fullmatch(rf"{SPDX}\+?( WITH {SPDX})?", word):
        raise ValueError(f"no licence: {word}")
    return word in LICENCES


def unread(paths, others, locks):
    """The files that need an entry, each with its content and the reason: nobody reads them yet, or no lock file is there for them."""
    files = {path: (content(path), "nobody looks at the licences in such a file yet") for path in others}
    named = {path: content(path) for path in paths if manifests.rule(path)}
    return files | {path: (named[path], why) for path, why in manifests.without_lock(named, [*locks, *others])}



"""Cargo manifests and lock files: owning workspace, exact edges, and frozen resolution."""

import re
import subprocess
import tempfile
import tomllib
from pathlib import Path


CARGO = "Cargo.toml"
LOCK = "Cargo.lock"
HEX64 = re.compile(r"[0-9a-f]{64}")
CRATES = lock_files.CRATES
TABLES = re.compile(r"((dev|build|optional|peer)[-_]?)?dependencies", re.IGNORECASE)
EDGE = re.compile(r"(?P<name>[A-Za-z0-9_-]+)(?: (?P<version>[0-9][^ ()]*))?(?: \((?P<source>[^()]+)\))?\Z")


def as_text(text):
    return text.decode() if isinstance(text, bytes) else text


def as_bytes(text):
    return text if isinstance(text, bytes) else text.encode()


def folder_of(path):
    return path.rpartition("/")[0]


def upwards(path):
    folder = folder_of(path)
    while folder:
        yield folder
        folder = folder.rpartition("/")[0]
    yield ""


def rel_to(folder, root):
    if not root:
        return folder or "."
    if folder == root:
        return "."
    return folder[len(root) + 1:] if folder.startswith(root + "/") else folder


def inside(folder, place):
    if not isinstance(place, str) or place.startswith("/") or "\\" in place:
        return None
    parts = []
    for one in f"{folder}/{place}".split("/"):
        if one in ("", "."):
            continue
        if one == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(one)
    return "/".join(parts)


def member_matches(pattern, rel):
    if not isinstance(pattern, str):
        return False
    pattern = pattern.removeprefix("./")
    if pattern.startswith("/") or ".." in pattern.split("/"):
        return False
    if rel == ".":
        return pattern == "."
    safe = pattern.replace("**", "\0")
    signs = re.escape(safe).replace(r"\*", "[^/]*").replace(r"\?", "[^/]").replace("\0", ".*")
    return re.fullmatch(signs, rel) is not None


def declared(workspace, rel):
    if not isinstance(workspace, dict):
        return False
    members, exclude = workspace.get("members", []), workspace.get("exclude", [])
    if not isinstance(members, list) or not isinstance(exclude, list):
        return False
    return (any(member_matches(one, rel) for one in members)
            and not any(member_matches(one, rel) for one in exclude))


def parse(files):
    docs, bad = {}, []
    for path, text in files.items():
        try:
            docs[path] = tomllib.loads(as_text(text))
        except (ValueError, UnicodeDecodeError, RecursionError) as error:
            bad.append((path, f"nobody can read {path} ({type(error).__name__}: {error})"))
    return docs, bad


def manifest_name(folder):
    return f"{folder}/{CARGO}" if folder else CARGO


def lock_name(folder):
    return f"{folder}/{LOCK}" if folder else LOCK


def owners(path, doc, docs):
    found = []
    folder = folder_of(path)
    pkg = doc.get("package")
    if isinstance(pkg, dict) and "workspace" in pkg:
        target = inside(folder, pkg.get("workspace"))
        if target is None:
            return [], f"{path} names a workspace path that does not stay inside the repository"
        if manifest_name(target) not in docs:
            return [], f"{path} names a workspace, and there is no {CARGO} there"
        found.append(target)
    for root in upwards(path):
        one = manifest_name(root)
        if one not in docs:
            continue
        workspace = docs[one].get("workspace")
        if not isinstance(workspace, dict):
            continue
        if root == folder or declared(workspace, rel_to(folder, root)):
            if root not in found:
                found.append(root)
    return found, None


def deps_of(doc):
    parts = [doc]
    target = doc.get("target")
    if isinstance(target, dict):
        parts += [part for part in target.values() if isinstance(part, dict)]
    for part in parts:
        if not isinstance(part, dict):
            continue
        for key, table in part.items():
            if TABLES.fullmatch(key) and isinstance(table, dict):
                for name, one in table.items():
                    yield name, one


def resolve_edge(ref, packages):
    match = EDGE.fullmatch(ref) if isinstance(ref, str) else None
    if match is None:
        return None
    name, version, source = match.group("name"), match.group("version"), match.group("source")
    found = []
    for one in packages:
        if not isinstance(one, dict) or one.get("name") != name:
            continue
        if version is not None and str(one.get("version")) != version:
            continue
        if source is not None and one.get("source") != source:
            continue
        found.append(one)
    return found[0] if len(found) == 1 else None


def lock_problems(lock, doc, excused):
    for table in ("patch", "replace"):
        if doc.get(table):
            yield lock, f"{lock} has a [{table}] table, and that is not allowed"
    packages = doc.get("package", [])
    if not isinstance(packages, list):
        yield lock, f"{lock} has a package list that is no list of records"
        return
    seen = set()
    for one in packages:
        if not isinstance(one, dict) or not isinstance(one.get("name"), str) or not isinstance(one.get("version"), str):
            yield lock, f"{lock} has a package that is no record with a name and a version as text"
            continue
        source = one.get("source")
        if source is not None and not isinstance(source, str):
            yield lock, f"the source of {one['name']} {one['version']} in {lock} is no text"
            continue
        key = (one["name"], one["version"], source)
        if key in seen and source is not None:
            yield lock, f"{lock} has {one['name']} {one['version']} more than once"
        seen.add(key)
        if isinstance(source, str) and (lock, one["name"], one["version"], source) not in excused:
            if source in CRATES and not HEX64.fullmatch(one["checksum"] if isinstance(one.get("checksum"), str) else ""):
                yield lock, f"the checksum of {one['name']} {one['version']} in {lock} is not a full lowercase SHA-256"
        refs = one.get("dependencies", [])
        if refs in (None, []):
            continue
        if not isinstance(refs, list):
            yield lock, f"{lock} has a dependencies field that is no list"
            continue
        good = []
        for ref in refs:
            if not isinstance(ref, str) or EDGE.fullmatch(ref) is None:
                yield lock, f"{lock} has a dependency edge that is not an exact name, version and source"
                continue
            good.append(ref)
            if resolve_edge(ref, packages) is None:
                yield lock, f"{lock} has the dependency edge {ref}, and it does not name exactly one package"
        if len(good) != len(set(good)):
            yield lock, f"{lock} has the same dependency edge more than once"


CARGO_TOOLS = ("/usr/bin/cargo", "/usr/local/bin/cargo")  # pinned places, never the PATH of the caller
# GitHub's Ubuntu runners keep cargo in the rustup toolchain of the runner user, not in /usr/bin.
CARGO_TOOLCHAINS = ("/home/runner/.rustup/toolchains", "/usr/local/rustup/toolchains", "/usr/share/rust/.rustup/toolchains")
PROOF_FILES = 20000
PROOF_BYTES = 64 * 1024 * 1024
PROOF_OUTPUT = 8 * 1024 * 1024


def cargo_tool():
    """The pinned cargo, or None. A link is followed, and what it leads to has to be a program."""
    places = [Path(place) for place in CARGO_TOOLS]
    for folder in CARGO_TOOLCHAINS:
        places += sorted(Path(folder).glob("*/bin/cargo"))
    for place in places:
        real = place.resolve()
        if real.is_file() and os.access(real, os.X_OK):
            return str(real)
    return None


def frozen_proof(root, tracked, lock, lock_doc):
    """Does the pinned cargo, offline and with its own empty home, resolve exactly what the lock file says?

    It gets the tracked files as git has them, and no invented source. It fails closed when there is no pinned cargo,
    when the files are too many, or when cargo does not end, and its answer counts only when the packages agree."""
    tool = cargo_tool()
    if tool is None:
        return "there is no pinned cargo for the frozen resolution, so nothing proves the lock file"
    if len(tracked) > PROOF_FILES or sum(len(one) for one in tracked.values()) > PROOF_BYTES:
        return "the tracked files are too many for the frozen resolution, so nothing proves the lock file"
    with tempfile.TemporaryDirectory(prefix="cargo-proof-") as tmp:
        dest = Path(tmp) / "tree"
        home = Path(tmp) / "home"
        home.mkdir()
        for file, data in tracked.items():
            target = dest / file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(as_bytes(data))
        run_at = dest / root if root else dest
        if not (run_at / CARGO).is_file():
            return "no Cargo.toml at the owning workspace for the frozen resolution"
        out, err = Path(tmp) / "out", Path(tmp) / "err"
        try:
            with open(out, "wb") as stdout, open(err, "wb") as stderr:
                done = subprocess.run(
                    [tool, "metadata", "--locked", "--offline", "--format-version", "1"],
                    cwd=run_at, stdout=stdout, stderr=stderr, timeout=60,
                    env={"PATH": f"{Path(tool).parent}:/usr/bin:/bin", "HOME": str(home), "CARGO_HOME": str(home / ".cargo"),
                         "CARGO_NET_OFFLINE": "true", "CARGO_TERM_COLOR": "never"},
                )
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"the frozen Cargo resolution did not finish ({type(error).__name__})"
        if out.stat().st_size > PROOF_OUTPUT or err.stat().st_size > PROOF_OUTPUT:
            return "the frozen Cargo resolution answered too much, so nothing proves the lock file"
        if done.returncode != 0:
            lines = [line.strip() for line in err.read_text(errors="replace").splitlines() if line.strip().startswith("error")]
            short = (lines[0] if lines else "cargo metadata failed").replace(f"{dest}/", "")
            return f"the frozen locked Cargo resolution failed: {short}"
        try:
            answer = json.loads(out.read_bytes())
            resolved = {(one["name"], str(one["version"]), one.get("source")) for one in answer["packages"]}
        except (ValueError, KeyError, TypeError):
            return "the frozen Cargo resolution gave no list of packages, so nothing proves the lock file"
    packages = lock_doc.get("package", [])
    locked = {(one.get("name"), str(one.get("version")), one.get("source")) for one in packages if isinstance(one, dict)}
    # Every package that cargo resolves is in the lock file. The lock file may also hold packages for other platforms.
    if extra := sorted(resolved - locked, key=str):
        names = ", ".join(f"{name} {version}" for name, version, _ in extra[:5])
        return f"cargo resolves {names}, and {lock} does not have exactly these packages"
    return None


def cargo_findings(tomls, locks, excused, tracked=None):
    tracked = {**tomls, **locks} if tracked is None else tracked
    docs, bad = parse(tomls)
    lock_docs, lock_bad = parse(locks)
    yield from bad
    yield from lock_bad
    for lock, doc in lock_docs.items():
        yield from lock_problems(lock, doc, excused)
    owned = set()
    proved = set()
    for path, doc in sorted(docs.items()):
        yield from manifest_problems(path, doc, docs, tomls, locks, lock_docs, owned, proved, tracked)
    for lock, doc in lock_docs.items():
        packages = doc.get("package", [])
        if not isinstance(packages, list):
            continue
        for one in packages:
            if not isinstance(one, dict) or one.get("source") is not None:
                continue
            name, version = one.get("name"), one.get("version")
            if isinstance(name, str) and isinstance(version, str) and (lock, name, version) not in owned:
                yield lock, f"{lock} has {name} {version} with no source, and no tracked manifest owns it"


def manifest_problems(path, doc, docs, tomls, locks, lock_docs, owned, proved, tracked):
    for table in ("patch", "replace"):
        if doc.get(table):
            yield path, f"it has a [{table}] table, and that is not allowed"
    found, why = owners(path, doc, docs)
    if why:
        yield path, why
        return
    if len(found) > 1:
        yield path, f"{path} belongs to more than one workspace, and that is ambiguous"
        return
    folder = folder_of(path)
    owner = found[0] if found else folder
    lock = lock_name(owner)
    child = lock_name(folder)
    member_of_parent = bool(found) and found[0] != folder
    if member_of_parent and child in locks and child != lock:
        yield path, f"{child} does not replace the {LOCK} of the owning workspace"
        return
    if lock not in locks:
        vendored = f"{folder}/.cargo-checksum.json" if folder else ".cargo-checksum.json"
        if vendored not in tracked:
            yield path, f"the owning workspace of {path} has no {lock}"
        return
    pkg = doc.get("package")
    if isinstance(pkg, dict) and isinstance(pkg.get("name"), str) and isinstance(pkg.get("version"), str):
        owned.add((lock, pkg["name"], pkg["version"]))
    elif not isinstance(doc.get("workspace"), dict):
        yield path, f"{path} names no package and no workspace"
    ldoc = lock_docs.get(lock)
    if not isinstance(ldoc, dict):
        return
    packages = ldoc.get("package", [])
    if not isinstance(packages, list):
        return
    local = None
    if isinstance(pkg, dict) and isinstance(pkg.get("name"), str) and isinstance(pkg.get("version"), str):
        own = [one for one in packages if isinstance(one, dict) and "source" not in one
               and one.get("name") == pkg["name"] and one.get("version") == pkg["version"]]
        if len(own) == 1:
            local = own[0]
        else:
            yield path, f"{lock} has {len(own)} packages of our own named {pkg['name']} {pkg['version']}, and exactly one must be there"
    for name, spec in deps_of(doc):
        if isinstance(spec, str):
            spec = {"version": spec}
        if not isinstance(spec, dict):
            yield path, f"the dependency {name} is no version and no table"
            continue
        if "git" in spec:
            yield path, f"{name} names a git source, and that is not crates.io"
            continue
        if "path" in spec:
            place = inside(folder, spec.get("path"))
            if place is None or manifest_name(place) not in docs:
                yield path, f"the path dependency {name} does not lead to a tracked Cargo.toml inside the repository"
            continue
        if local is None:
            continue
        real = spec.get("package") if isinstance(spec.get("package"), str) else name
        refs = local.get("dependencies", [])
        if not isinstance(refs, list):
            yield path, f"{lock} has no dependency list for our package"
            continue
        matched = []
        for ref in refs:
            match = EDGE.fullmatch(ref) if isinstance(ref, str) else None
            if match and match.group("name") == real:
                matched.append(ref)
        if not matched:
            yield path, f"{lock} does not say that our package depends on {real}"
    # Every owning lock is proved, also one with only local packages, and a workspace root without a package of its own.
    if lock not in proved:
        proved.add(lock)
        why = frozen_proof(owner, tracked, lock, ldoc)
        if why:
            yield path, why


def with_cargo(paths, files, locks, entries, base):
    """Add Cargo findings. An exception excuses a foreign source only when the trusted base already has it."""
    tomls = {path: content(path) for path in paths if path.rsplit("/", 1)[-1] == "Cargo.toml"}
    cargo_locks = {path: content(path) for path in locks if path.rsplit("/", 1)[-1] == "Cargo.lock"}
    tracked = {path: content(path) for path in paths if path and not path.endswith("/")}
    excused = {(what[1], what[2], what[3], what[4][len("UNKNOWN, from "):]) for what in entries
               if what[0] == "library" and isinstance(what[4], str) and what[4].startswith("UNKNOWN, from ")
               and base.get(what) == entries[what]}
    for path, why in cargo_findings(tomls, cargo_locks, excused, tracked):
        if path in files:
            inside, before = files[path]
            files[path] = inside, f"{before}; {why}"
        else:
            files[path] = content(path), why
    return files


def needs(files, known):
    """Everything that is red without an exception: what the entry has to be for, and the sentence."""
    for path, (inside, why) in files.items():
        checksum = hashlib.sha256(inside).hexdigest()
        yield ("file", path, checksum), f"{path}: {why}. Its SHA-256 is {checksum}"
    for lock, libraries in known.items():
        for one in libraries:
            what, name = ("library", lock, one.name, one.version), f"{one.name} {one.version}"
            if one.where is not None:
                sentence = f"{lock}: {name} comes from somewhere else ({one.where}), so nobody knows its licence"
                yield (*what, f"UNKNOWN, from {one.where}"), sentence  # another place is another library
            elif not one.licences or "UNKNOWN" in one.licences + one.violations:
                yield (*what, "UNKNOWN"), f"{lock}: nobody knows the licence of {name}"
            for licence in [*one.violations, *one.licences]:
                # osv-scanner takes no pair with WITH on its list, so for those only ours counts
                believed = " WITH " in licence or licence not in one.violations
                if licence != "UNKNOWN" and not (believed and is_good(licence)):
                    yield (*what, licence), f"{lock}: {name} has the licence {licence}, and that is not on the list"


def judge(needed, entries, base):
    """The sentences that stay red, because no entry is for them, or because it does not count yet."""
    for what, sentence in needed.items():
        if what not in entries:
            yield sentence
        elif entries[what] != base.get(what):
            yield f"{sentence}. The entry for it is new here. It counts as soon as the base has it"


def waiting(entries):
    """For each of these entries that nothing needs: whether it is red, and the sentence."""
    today = datetime.date.today()
    for what, entry in entries.items():
        until, name = entry["waits_until"], f"{LIST}: the entry for {' '.join(what[1:])}"
        if until < today:
            yield True, f"{name} is not needed. Delete it"
        elif until > today + datetime.timedelta(days=30):
            yield True, f"{name} may wait for 30 days at most"
        else:
            yield False, f"{name} waits until {until}"


def summary(known, checksum):
    """One line for each lock file, and one for the program that has looked at them."""
    for lock, libraries in known.items():
        count = Counter(licence for one in libraries for licence in set(one.licences) or {"UNKNOWN"})
        yield ", ".join([f"{lock}: {len(libraries)} libraries", *(f"{licence} {number}" for licence, number in sorted(count.items()))])
    if known:
        yield f"osv-scanner {lock_files.VERSION}, SHA-256 {checksum}"


def show(line):
    """Prints a line as it is meant. A name in it can come from anywhere, and it brings no line, no colour and no command."""
    line = "".join(sign if sign.isprintable() else ascii(sign)[1:-1] for sign in line)
    print(line.replace("##[", "## [").replace("::", ": :"))  # GitHub takes both for the beginning of a command


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scanner", default=lock_files.ADDRESS, help="only for the tests")
    parser.add_argument("--sha256", default=lock_files.CHECKSUM, help="only for the tests")
    given = parser.parse_args()
    paths = git("ls-tree", "-r", "-z", "--name-only", "--full-tree", "HEAD").split("\0")
    locks, others = lock_files.sort_files(paths)
    known, red = lock_files.look_at({path: content(path) for path in locks}, LICENCES, given.scanner, given.sha256)
    files = unread(paths, others, [path for path in locks if known.get(path) != []])  # a lock file without a library fixes nothing
    lines = [] if locks or files else ["no lock file, and no manifest that names a library"]
    entries, why = read_list("HEAD")
    if why is not None:
        red.append(f"{LIST} is not right: {why}")
    # GitHub shows a pull request as if it were merged, so there the base is the first parent. The base of main is main itself.
    base, _ = read_list("HEAD^1" if os.environ.get("GITHUB_REF", "").startswith("refs/pull/") else "HEAD")
    files = with_cargo(paths, files, locks, entries, base)
    needed = dict(needs(files, known))
    red += judge(needed, entries, base)
    nobody_knows = {("library", lock) for lock in locks if lock not in known}
    for is_red, sentence in waiting({what: one for what, one in entries.items() if what not in needed and what[:2] not in nobody_knows}):
        (red if is_red else lines).append(sentence)
    for line in [*(f"RED: {one}" for one in red), *lines, *summary(known, given.sha256)]:
        show(line)
    return bool(red)


if __name__ == "__main__":
    sys.exit(main())
