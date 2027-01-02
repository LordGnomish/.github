"""Which manifests name a library, and no lock file says which one comes? For Rust, npm, Swift and pyproject.toml as in known-holes."""

import json
import re
import tomllib

from lock_files import kind_of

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


def rule(path):
    """The rule for this file, or None when it is no manifest. For requirements-dev.in only requirements-dev.txt is enough."""
    name = path.split("/")[-1]
    if name.endswith(".in") and kind_of(path[:-2] + "txt"):
        return "", name[:-2] + "txt", r"^\s*[^\s#]"
    return RULES.get(name)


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


def without_lock(manifests, locks):
    """What is wrong with each of these manifests, path and content, when only these lock files are there."""
    there = {home for path in locks for home in homes(path)}
    for path, content in manifests.items():
        above, beside, form = rule(path)
        folder = path.rpartition("/")[0]
        enough = {(lock, folder[: at.start()]) for lock in above.split() for at in re.finditer("^|/|$", folder)}
        enough |= {(lock, folder) for lock in beside.split()}
        try:
            if path.split("/")[-1] == "Cargo.toml" and enough & there:
                names_library(form, content.decode())  # a lock file beside it does not make an unreadable manifest readable
            if not enough & there and names_library(form, content.decode()):
                needed = f"{above.split()[0]} with libraries beside it or above it" if above else f"{beside} with libraries beside it"
                yield path, f"it names a library, but there is no {needed}"
        except (ValueError, AttributeError, RecursionError) as error:
            yield path, f"nobody can read which libraries it names ({type(error).__name__}: {error})"
