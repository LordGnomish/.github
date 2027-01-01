"""Which manifests name a library that no lock file has for them? The kinds are those of known-holes and some more.

A lock file has to belong to its manifest, and it shows that itself: a Cargo.lock says what each package of our own needs, a
package-lock.json repeats the package.json of each folder with its ranges, and requirements have the same names in them. For
each package without a source in a Cargo.lock there has to be a Cargo.toml with its name in the commit.
"""

import configparser
import functools
import json
import re
import tomllib

from lock_files import ANOTHER_FORM, doubt, kind_of, plain, requirement_libraries, requirement_lines

PYTHON = "requirements*.txt uv.lock", "poetry.lock pdm.lock"
RULES = {  # the lock files that count beside a manifest and above it, those that count only beside it, and how it names a library
    "Cargo.toml": ("Cargo.lock", "", tomllib.loads),
    "package.json": ("package-lock.json npm-shrinkwrap.json yarn.lock pnpm-lock.yaml bun.lock bun.lockb", "", json.loads),
    "pyproject.toml": (*PYTHON, tomllib.loads),
    "setup.py": (*PYTHON, ""),  # it is a program, so it can name everything
    "setup.cfg": (*PYTHON, r"^\s*(install|setup|tests)[-_]requires?\s*[=:]|^\[options\.extras_require\]"),
    "Package.swift": ("Package.resolved", "", r"^(?!\s*//).*\.package\([^)]*\b(url|id):"),
    "project.pbxproj": ("Package.resolved", "", "XCRemoteSwiftPackageReference"),
    "pubspec.yaml": ("pubspec.lock", "", "^(dev_)?dependencies:"),
    "MODULE.bazel": ("", "MODULE.bazel.lock", r"^\s*bazel_dep\s*\("),
    "Pipfile": ("", "Pipfile.lock", r"^\[(dev-)?packages\]\s*(#.*\n\s*)*[\w\"']"),
    "Gemfile": ("", "Gemfile.lock", r"^\s*gem(spec)?\b"),
    "composer.json": ("", "composer.lock", r'"require(-dev)?"\s*:\s*\{[^}]*"[^"/]+/[^"]+"\s*:'),
}
TABLES = re.compile(r"((dev|build|optional|peer)[-_]?)?dependencies|dependency-groups|requires", re.IGNORECASE)
read_toml = functools.cache(tomllib.loads)  # one Cargo.lock is there for many manifests


def rule(path):
    """The rule for this file, or None when it is no manifest. For requirements-dev.in only requirements-dev.txt is enough."""
    name = path.split("/")[-1]
    if name.endswith(".in") and kind_of(path[:-2] + "txt"):
        return "", name[:-2] + "txt", r"^\s*[^\s#]"
    return RULES.get(name)


def upwards(path):
    """The folder of this file, and then each one above it. The last one is the top, and that is an empty text."""
    folder = path.rpartition("/")[0]
    return [folder[: at.start()] for at in re.finditer("^|/|$", folder)][::-1]


def homes(path):
    """Under which names and for which folders a lock file counts. Xcode has it deep in the project, and requirements can have a folder."""
    folder, _, name = path.rpartition("/")
    yield name.replace(".lock.txt", ".txt"), folder
    folder, _, name = re.sub(r"[^/]*\.(xcodeproj|xcworkspace)/(.*/)?|(?<![^/])requirements/(?=[^/]*$)", "", path).rpartition("/")
    yield "requirements*.txt" if name.endswith(".txt") and "constraints" not in name else name, folder


def names_library(form, text):
    """Does this manifest name a library that is not a folder of our own?"""
    return bool(re.search(form, text, re.MULTILINE)) if isinstance(form, str) else in_tables(form(text))


def in_tables(manifest):
    """Is there such a table with something in it, at any depth?"""
    parts = [(name, part) for name, part in manifest.items() if isinstance(part, dict | list)]
    tables = [part.values() if isinstance(part, dict) else part for name, part in parts if TABLES.fullmatch(name)]
    foreign = [one for table in tables for one in table if not (isinstance(one, dict) and "path" in one)]
    return bool(foreign) or any(in_tables(part) for _, part in parts if isinstance(part, dict))


def cargo(path, contents, locks):
    """What a Cargo.toml names, and what each lock file says that its package needs."""
    ours = read_toml(contents[path].decode()).get("package", {}).get("name")
    packages = [[one for one in read_toml(text)["package"] if one["name"] == ours and "source" not in one] for text in locks.values()]
    return {*cargo_names(path, contents)}, [{line.split()[0] for one in some for line in one.get("dependencies", [])} for some in packages]


def cargo_names(path, contents):
    """The real name of each library in a Cargo.toml. A folder of our own is none. What the workspace shares can stand further up."""
    above = [read_toml(contents[one].decode()) for folder in upwards(path) if (one := f"{folder}/Cargo.toml".lstrip("/")) in contents]
    shared = next((one["workspace"].get("dependencies", {}) for one in above if "workspace" in one), {})
    parts = [above[0], *above[0].get("target", {}).values()]
    for name, one in [pair for part in parts for key, table in part.items() if TABLES.fullmatch(key) for pair in table.items()]:
        one = shared[name] if isinstance(one, dict) and "workspace" in one else one
        one = one if isinstance(one, dict) else {}  # only a version
        if "path" not in one:
            yield one.get("package", name)


def npm(path, contents, locks):
    """What a package.json names, and what each lock file repeats of it for this folder."""
    folders = {lock: upwards(path)[0].removeprefix(upwards(lock)[0]).strip("/") for lock in locks}
    repeated = [json.loads(text)["packages"].get(folders[lock], {}) for lock, text in locks.items()]
    return npm_names(json.loads(contents[path].decode())), [npm_names(one) for one in repeated]


def npm_names(manifest):
    """Each library with its range and its kind. For npm one that is optional too is only optional."""
    kinds = {kind: manifest.get(kind, {}) for kind in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")}
    kinds["dependencies"] = {name: one for name, one in kinds["dependencies"].items() if name not in kinds["optionalDependencies"]}
    return {f"{name} {one} ({kind})" for kind, some in kinds.items() for name, one in some.items()}


def python(path, contents, locks):
    """What a Python manifest names, and what stands in all of these requirements together."""
    names = {*python_names(path, contents)} - {"python"}  # Poetry has the version of Python among the libraries
    return names, [{name for text in locks.values() for name, _, _ in requirement_libraries(text)[0]}]


def python_names(path, contents):
    """The names in a Python manifest. A line with an option has none, but it may not bring anything at which nobody looks."""
    for line in python_lines(path.split("/")[-1], contents[path].decode()):
        if name := re.match(r"[a-z0-9][\w.-]*", line, re.ASCII | re.IGNORECASE):
            yield plain(name[0])
        elif not line.startswith("-"):
            raise ValueError(f"no name in {line!r}")
        elif why := doubt(path, line, contents):
            raise ValueError(f"the line {line!r} {why}")


def python_lines(name, text):
    """The requirements in a Python manifest, as they stand there."""
    if name == "setup.py":
        raise ValueError("it is a program")
    if name != "setup.cfg":
        return requirement_lines(text) if name.endswith(".in") else list(in_project(tomllib.loads(text)))
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(text)
    options = {f"{table.name}.{key}": value for table in parser.values() for key, value in table.items()}
    some = [one for key, one in options.items() if re.search(r"^options\.extras_require\.|\.(install|setup|tests)[-_]requires?$", key)]
    return [line.strip() for one in some for line in one.split("\n" if "\n" in one else ";") if line.strip()]


def in_project(manifest):
    """The requirements in the tables of a pyproject.toml, at any depth. In a table of Poetry the key is the name."""
    for name, part in manifest.items():
        if TABLES.fullmatch(name):
            for key, some in part.items() if isinstance(part, dict) else [("", part)]:
                for one in some if isinstance(some, list) else [some if isinstance(some, dict) else {"version": some}]:
                    if isinstance(one, str):
                        yield one
                    elif not one.keys() & {"path", "include-group"}:
                        yield key
        elif isinstance(part, dict):
            yield from in_project(part)


def verdict(path, manifests, locks):
    """What is wrong with this manifest, or None. Only a lock file that we read can show that it belongs to the manifest."""
    above, beside, form = rule(path)
    enough = {(lock, folder) for lock in above.split() for folder in upwards(path)} | {(lock, upwards(path)[0]) for lock in beside.split()}
    count = [lock for lock, text in locks.items() if text != b"" and enough & {*homes(lock)}]
    known = {lock: locks[lock].decode() for lock in count if locks[lock] is not None}
    if known:
        read = {"Cargo.toml": cargo, "package.json": npm}.get(path.split("/")[-1], python)
        wanted, found = read(path, manifests | locks, known)
        lost = min((wanted - one for one in found), key=len)
        return f"it names {', '.join(sorted(lost))}, and that does not stand for it in {' or '.join(known)}" if lost else None
    if any(map(kind_of, count)) or not names_library(form, manifests[path].decode()):
        return None  # a lock file that we cannot read is red by itself
    if count:
        return f"it names a library, and nobody can compare it with {' or '.join(count)} yet"
    needed = f"{above.split()[0]} with libraries beside it or above it" if above else f"{beside} with libraries beside it"
    return f"it names a library, but there is no {needed}"


def wrong(manifests, locks):
    """What is wrong with each of these manifests. Both have paths and contents, and a lock file that nobody can read has None.

    An empty one counts for no manifest.
    """
    for path in manifests:
        try:
            if why := verdict(path, manifests, locks):
                yield path, why
        except (*ANOTHER_FORM, configparser.Error) as error:
            yield path, f"nobody can read which libraries it names ({type(error).__name__}: {error})"


def strangers(manifests, locks):
    """Each package of Cargo without a source whose name no Cargo.toml here has: its lock file, its name and its version."""
    ours = {package_name(content) for path, content in manifests.items() if path.split("/")[-1] == "Cargo.toml"}
    for lock, text in locks.items():
        for one in read_toml(text.decode()).get("package", []) if kind_of(lock) == "crates.io" else []:
            if "source" not in one and str(one.get("name")) not in ours:
                yield lock, str(one.get("name")), str(one.get("version"))


def package_name(content):
    """The name of the package in a Cargo.toml, or None. When nobody can read it, wrong says so."""
    try:
        return str(read_toml(content.decode())["package"]["name"])
    except ANOTHER_FORM:
        return None
