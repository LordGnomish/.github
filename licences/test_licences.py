"""Is the check red when it should be, and for exactly this reason? played.py says how the played osv-scanner is told what to do."""

import datetime
import unittest
import json
import os
import shutil
import socket
import threading
from pathlib import Path

import licences
import manifests
from played import HERE, LIST, SCANNER, TODAY, Played, cargo, day, entry, joined, npm, sha256

GOOD = "Apache-2.0,MIT,MIT-0,BSD-2-Clause,BSD-3-Clause,ISC,Zlib,0BSD,CC0-1.0,Unlicense,Unicode-3.0,BSL-1.0,MPL-2.0"
WORDS = ["scan", "source", "--all-packages", "--allow-no-lockfiles", f"--licenses={GOOD}", "--format=json", "--verbosity=info"]
GO = f"go.mod: nobody looks at the licences in such a file yet. Its SHA-256 is {sha256('module any')}"
LAST = f"osv-scanner 2.8.1, SHA-256 {sha256(SCANNER)}"
FINE = {"Cargo.lock": cargo("fine")}
ONE = "Cargo.lock: 1 libraries, MIT 1"
PIP = "fine==1 --hash=sha256:a"
COMMIT, OTHER = "0123456789" * 4, "9876543210" * 4
NOWHERE = "file:///nothing/there"
NAMING = {  # each kind of manifest, with texts that name a library
    "Cargo.toml": ["[dependencies]\nany = '1'", "[target.any.dev-dependencies]\nany.version = '1'", "[a.dependencies.any]\ngit = 'any'"],
    "package.json": [f'{{"{kind}ependencies": {{"any": "1"}}}}' for kind in ("d", "devD", "peerD", "optionalD")],
    "pyproject.toml": ["project.dependencies = ['any']", "build-system.requires = ['any']", "dependency-groups.all = ['any']"],
    "setup.py": ["any"],
    "setup.cfg": ["install_requires =\n any", " setup-requires: any", "tests_require=any", "[options.extras_require]\nall = any"],
    "Package.swift": ['any, .package(\n  name: "any", url: "any")', '.package(id: "any")'],
    "project.pbxproj": ["any = XCRemoteSwiftPackageReference"],
    "pubspec.yaml": ["name: any\ndependencies:\n  any: ^1.0.0", "dev_dependencies:\n  any: any"],
    "MODULE.bazel": ["any\n bazel_dep (name = 'any')"],
    "Pipfile": ["[packages]\nany = '*'", "[dev-packages]  # why\n# any\n\n'any' = '*'"],
    "Gemfile": ["gem 'any'", "any\n  gemspec"],
    "composer.json": ['{"require": {"php": "8", "any/any": "1"}}', '{"require-dev" : {"any/any": "1"}}'],
    "a-requirements.in": ["# why\n any"],
    "constraints.in": ["any"],
    "requirements/any.in": ["any"],
}
PYTHON = "requirements.txt a-requirements-b.txt requirements/any.txt uv.lock", "poetry.lock pdm.lock"
SWIFT = "Package.resolved Any.xcodeproj/any/any/Package.resolved Any.xcworkspace/any/Package.resolved", ""
LOCKS = {  # what is enough beside a manifest and above it, and what is enough only beside it
    "Cargo.toml": ("Cargo.lock", ""),
    "package.json": ("package-lock.json npm-shrinkwrap.json yarn.lock pnpm-lock.yaml bun.lock bun.lockb", ""),
    **dict.fromkeys(["pyproject.toml", "setup.py", "setup.cfg"], PYTHON),
    **dict.fromkeys(["Package.swift", "project.pbxproj"], SWIFT),
    "pubspec.yaml": ("pubspec.lock", ""),
    **{name: ("", f"{name}.lock") for name in ("MODULE.bazel", "Pipfile", "Gemfile")},
    "composer.json": ("", "composer.lock"),
    "a-requirements.in": ("", "a-requirements.txt a-requirements.lock.txt"),
    "constraints.in": ("", "constraints.txt"),
    "requirements/any.in": ("", "requirements/any.txt"),
}


def unlisted(name, licence="GPL-3.0-only"):
    """The reason for a library of the Cargo.lock with a licence that is not good."""
    return f"Cargo.lock: {name} 1.0.0 has the licence {licence}, and that is not on the list"


def foreign(name, place):
    """The reason for a library that is not from crates.io, npm or PyPI."""
    return f"{name} comes from somewhere else ({place}), so nobody knows its licence"


def unlocked(path, text):
    """The reason for a manifest that names a library, when no lock file is enough for it."""
    kind = next(name for name in LOCKS if f"/{path}".endswith(f"/{name}"))
    above, beside = LOCKS[kind]
    needed = "requirements*.txt" if above.startswith("requirements") else (above or beside).split()[0].split("/")[-1]
    needed += f" with libraries beside it{' or above it' if above else ''}"
    return f"{path}: it names a library, but there is no {needed}. Its SHA-256 is {sha256(text)}"


class TheLockFiles(Played):
    def test_each_kind_of_lock_file(self):
        web = {"": {"name": "ours", "version": "1"}, "node_modules/part": {"resolved": "own/part", "link": True}}
        web |= {"node_modules/a": npm("a"), "node_modules/b/node_modules/a": npm("a"), "node_modules/@b/a": npm("@b/a")}
        web |= {"node_modules/b": {"name": "real"} | npm("real"), "node_modules/b/node_modules/c": {"version": "1", "inBundle": True}}
        web["node_modules/b/node_modules/c/node_modules/@d/e"] = {"version": "1", "inBundle": True}
        text = "# coding: UTF8\n--index-url https://pypi.org/simple\n-i https://pypi.org/simple/  # why\n--require-hashes\n"
        text += "Big_and..Small == 1.0 \\\n    --hash=sha256:a \\\n    --hash=sha256:b  # via\n"
        text += "more[a, b]==2.0+cpu ; python_version > '3' --hash=sha256:a\n"
        copies = dict.fromkeys(("a/package-lock.json", "b/npm-shrinkwrap.json"), json.dumps({"packages": web}))
        copies |= {"c/Cargo.lock": joined(cargo("fine"), cargo("good", source="sparse+https://index.crates.io/")), "constraints.txt": PIP}
        copies |= {"dev-requirements.txt": f"\n-c ./constraints.txt\n-e .\n-e own/part[more]\n{PIP}\n{PIP}", "requirements.txt": text}
        copies |= {"requirements/any.txt": PIP, "sub/requirements-all.txt": "\n--pre -r ../requirements.txt\n--editable ../own"}
        files = dict(copies)  # only a -r at the beginning of a line is not in a copy: osv-scanner would look there for the file behind it
        files["dev-requirements.txt"] = "-r requirements.txt" + files["dev-requirements.txt"]
        files["sub/requirements-all.txt"] = "  -r \\\n  ../requirements/any.txt" + files["sub/requirements-all.txt"]
        said = [f"{path}: {number} libraries, MIT {number}" for path, number in zip(files, (5, 5, 2, 1, 1, 2, 1), strict=False)]
        # good comes from the sparse index, and the vendored source of the fixture cannot stand in for that index
        sparse = ["c/Cargo.toml: the frozen locked Cargo resolution failed (missing offline package). Its SHA-256 is …"]
        self.expect(sparse, files, said=[*said, "sub/requirements-all.txt: 0 libraries", LAST])
        [[words, texts]] = self.calls
        folders = {Path(word.removeprefix("--lockfile=")).parent for word in words[7:]}
        self.assertEqual((words[:7], len(folders), texts), (WORDS, 8, [*copies.values()]))

    def test_a_library_from_somewhere_else(self):
        places = {"any": f"https://example.com/{COMMIT}/any.tgz", "git": f"git+ssh://git@example.com:X/Git.git#{COMMIT}"}
        places |= {"namesake": "https://registry.npmjs.org/other/-/other-1.tgz", "older": "https://registry.npmjs.org/older/-/older-0.tgz"}
        places |= {"file": "file:vendor/file.tgz", "load": f"https://codeload.github.com/X/load/tar.gz/{OTHER}"}
        places["local"] = f"git+file:///srv/local.git#{COMMIT}"
        web = {f"node_modules/{name}": {"version": "1", "resolved": where} for name, where in places.items()}
        web |= {f"node_modules/{name}": {"version": "1", "inBundle": True} for name in ("top", "any/node_modules/inside")}
        web |= {"": {"name": "ours"}, "own/part": {"version": "1"}, "node_modules/a": npm("a")}
        web["node_modules/any/node_modules/any"] = npm("any", version="2")
        web["node_modules/a/node_modules/own"] = {"version": "1", "inBundle": True, "resolved": "z"}
        places |= {"inside": places["any"], "own": "z"} | dict.fromkeys(("part", "top"), "the lock file has no address")
        fork = f"git+https://example.com/fork?branch={OTHER}#{COMMIT}"
        files = {"Cargo.lock": joined(cargo("fine"), cargo("fork", source=fork)), "package-lock.json": json.dumps({"packages": web})}
        names = {f"package-lock.json: {name} 1": where for name, where in places.items()} | {"Cargo.lock: fork 1.0.0": fork}
        reasons = [foreign(name, where) for name, where in names.items()]
        said = ["Cargo.lock: 2 libraries, MIT 1, UNKNOWN 1", "package-lock.json: 13 libraries, MIT 2, UNKNOWN 11", LAST]
        frozen = ["Cargo.toml: unsupported external source 'git+https://example.com/fork…"]
        self.expect([*reasons, *frozen], files, said=said)
        text = entry(name="fork", licence=f"UNKNOWN, from {fork}")
        for name, where in places.items():
            text += entry(lock="package-lock.json", name=name, version="1", licence=f"UNKNOWN, from {where}")
        self.expect(frozen, files | {LIST: text}, said=said)

    def test_an_entry_for_another_place(self):
        """One name and one version from four places are four libraries. An entry is for one of them, and one without a place for none."""
        places = "registry+https://example.com/index", *(f"git+https://example.com/fork#{commit}" for commit in (COMMIT, OTHER))
        files = {"Cargo.lock": joined(cargo("strange"), *(cargo("strange", source=place) for place in places))}
        reasons = [*(foreign("Cargo.lock: strange 1.0.0", place) for place in places), unlisted("strange")]
        for number, licence in enumerate([*(f"UNKNOWN, from {place}" for place in places), "GPL-3.0-only", "UNKNOWN"]):
            with self.subTest(licence=licence):
                waits = [f"{LIST}: the entry for Cargo.lock strange 1.0.0 UNKNOWN waits until {TODAY}"] * (number == 4)
                left = [reason for place, reason in enumerate(reasons) if place != number]
                said = [*waits, "Cargo.lock: 4 libraries, GPL-3.0-only 1, UNKNOWN 3", LAST]
        ambiguous = ["Cargo.lock: Cargo.lock has the dependency edge strange, and it does not name exactly one package. …",
                     "Cargo.toml: the frozen locked Cargo resolution failed (lockfile rejected). Its SHA-256 is …"]
        for number, licence in enumerate([*(f"UNKNOWN, from {place}" for place in places), "GPL-3.0-only", "UNKNOWN"]):
            with self.subTest(licence=licence):
                waits = [f"{LIST}: the entry for Cargo.lock strange 1.0.0 UNKNOWN waits until {TODAY}"] * (number == 4)
                left = [reason for place, reason in enumerate(reasons) if place != number]
                said = [*waits, "Cargo.lock: 4 libraries, GPL-3.0-only 1, UNKNOWN 3", LAST]
                self.expect([*left, *ambiguous], files | {LIST: entry(licence=licence)}, said=said)

    def test_one_library_and_none(self):
        files = FINE | {"a/Cargo.lock": cargo(), "b/Cargo.lock": "", "requirements.txt": "# nothing"}
        self.expect([], files, said=[ONE, *(f"{path}: 0 libraries" for path in list(files)[1:]), LAST])
        self.expect([], {"Cargo.lock": ""}, said=["Cargo.lock: 0 libraries", LAST])

    def test_every_other_file(self):
        names = "Package.resolved go.mod uv.lock poetry.lock Pipfile.lock pdm.lock pnpm-lock.yaml yarn.lock bun.lock bun.lockb".split()
        names += "composer.lock Gemfile.lock gradle.lockfile packages.lock.json pubspec.lock mix.lock package.lock flake.lock".split()
        files = {f"any/{name}": f"{name} content" for name in [*names, "MODULE.bazel.lock"]}
        reasons = [GO.replace("go.mod", path).replace(sha256("module any"), sha256(text)) for path, text in files.items()]
        self.expect(reasons, files, said=[], address=NOWHERE)

    def test_a_lock_file_that_cannot_be_read(self):
        source = '[[package]]\nsource = "any"\n'
        crates = [b"\xff", "[[package", "package = 5", "[package]\nname = 'a'", f"{source}name = 'a'"]
        crates += [f"{source}name = ''\nversion = '1'", f"{source}name = 5\nversion = '1'"]
        webs = ["{", "[]", '{"dependencies": {}}', '{"packages": []}', '{"packages": {"a": "1"}}', '{"packages": {"a": {}}}']
        webs += ['{"packages": {"a": {"version": "1", "name": 5}}}', "[" * 99999]
        files = {f"{number}/Cargo.lock": text for number, text in enumerate([*crates, "a = " + "[" * 5000])}
        files |= {f"{number}/package-lock.json": text for number, text in enumerate(webs)}
        files |= {"requirements.txt": b"\xff", "a/requirements.txt": f"# coding: utf-7\n{PIP}"}  # for pip +AAo- is a new line there
        unreadable = [f"{path} cannot be read: …" for path in files]
        # the Cargo check reads the same lock files again, and an inventory that is no list of records is red there too
        unreadable += [f"{number}/Cargo.lock: nobody can read {number}/Cargo.lock (…" for number in (0, 1, 7)]
        unreadable += [f"{number}/Cargo.lock: {number}/Cargo.lock has a package list that is no list of records. …" for number in (2, 3)]
        unreadable += [f"{number}/Cargo.lock: {number}/Cargo.lock has a package that is no record with a name and a version as text. …" for number in (4, 6)]
        self.expect(unreadable, files | FINE, said=[ONE, LAST])

    def test_requirements_that_leave_something_open(self):
        lines = ["six", "six>=1.0", "six==1.*", "six==v1.0", "six==1.0,<2", "six===1.0", "six==1.0 1", "six @ https://example.com", "./own"]
        lines = [f"{line} --hash=sha256:a" for line in lines]
        lines += ["six==1.0", "six==1.0 ; any", "six==1.0 --hash sha256:a", "six==1.0--hash=sha256:a"]
        reasons = [f"requirements.txt: the line {line!r} is not one version with its checksum (NAME==VERSION --hash=...)" for line in lines]
        others = ["-r a.txt", "-c a.txt", "--requirement=any.txt", "-r ../requirements.txt", "--constraint https://example.com/a.txt"]
        others += ["--pre -r a.txt", "--pre '-r' a.txt", "--requirem a.txt", "--cons=a.txt", "-r requirements.txt -r a.txt"]  # for pip, too
        others += ["-e git+https://example.com/six#egg=six", "-e ../own", "-e /own", "-e own -e ..", "--pre --edit=https://example.com"]
        others += ["-e ..[more]", "-r=requirements.txt", "-i https://example.com", "--index-url=http://pypi.org/simple", "-f ./wheels"]
        others += ["--extra-index-url https://pypi.org/simple/x", "--no-index --find-links own"]
        others += ["--ex https://example.com", "--py=https://example.com", "--ex= https://pypi.org/simple"]
        others += ["--no-require-hashes", "--pre --no-r", "--pre ${ANY}", "--trusted-host=${ANY}"]
        reasons += [f"requirements.txt: the line {line!r} brings something at which nobody looks" for line in others]
        files = FINE | {"requirements.txt": "\n".join([*lines, *others, PIP]), "requirements/any.txt": ""}
        self.expect(reasons, files, said=[ONE, "requirements/any.txt: 0 libraries", LAST])


class TheManifests(Played):
    def test_no_lock_file(self):
        files = {"README.md": "any", "requirements/more/any.txt": "any", "any.in": "any", "Cargo.lock.old": "any", "old-go.mod": "any"}
        files |= {"Cargo.toml": "[dependencies]\nown.path = 'any'\n[lib]\na = 'any'", "package.json": '{"a": {"b": 1}, "dependencies": {}}'}
        files |= {"pyproject.toml": "[tool.any]\nall = ['any']", "setup.cfg": "[metadata]\nname = any", "project.pbxproj": "any"}
        files["pubspec.yaml"] = "name: any\n# dependencies:\n"
        files |= {"Package.swift": '  // .package(url: "any")\n.package(path: "any"), url: Any', "Gemfile": "source 'any'\n# gem 'any'"}
        files |= {"MODULE.bazel": "module(name = 'any')\n# bazel_dep(name = 'any')", "Pipfile": "[packages]\n# any\n\n[any]\na = '3'"}
        files |= {"composer.json": '{"require": {"php": "8", "ext-any": "*"}, "a/b": "1"}', "requirements.in": "# why\n\n"}
        self.expect(["Cargo.toml: the owning workspace of Cargo.toml has no Cargo.lock. …"], files,
                    said=["no lock file, and no manifest that names a library"], address=NOWHERE)

    def test_a_manifest_that_names_a_library(self):
        files = {f"{number}/{name}": text for name, texts in NAMING.items() for number, text in enumerate(texts)}
        reasons = [unlocked(path, text) for path, text in files.items()]
        # The Cargo reasons keep their full SHA-256, and say in addition that the owning workspace has no lock file.
        reasons = [reason.replace(". Its SHA-256", f"; the owning workspace of {path} has no {path[:-len('Cargo.toml')]}Cargo.lock. Its SHA-256")
                   if path.endswith("Cargo.toml") else reason for path, reason in zip(files, reasons)]
        self.expect(reasons, files, said=[], address=NOWHERE)

    def test_which_lock_file_is_enough(self):
        """One beside the manifest, and for some kinds one above it. Never one below it, or in a folder with nearly the same name."""
        web = json.dumps({"packages": {"node_modules/fine": npm("fine")}})
        read = {"Cargo.lock": cargo("fine"), "package-lock.json": web, "npm-shrinkwrap.json": web}
        files, reasons, entries = {}, [], []
        for number, (name, (above, beside)) in enumerate(LOCKS.items()):
            for lock in f"{above} {beside}".split():
                place, text = f"{number}/{lock.replace('/', '-')}", NAMING[name][0]
                paths = f"{place}/{name}", f"{place}/deep/er/{name}", f"{place}-b/{name}"
                locks = f"{place}/{lock}", f"{place}-b/deep/{lock}"
                files |= dict.fromkeys(paths, text) | dict.fromkeys(locks, read.get(lock, PIP if lock.endswith(".txt") else "any"))
                reasons += [unlocked(path, text) for path in paths[2 if lock in above.split() else 1 :]]
                entries += [entry("file", path=path, sha256=sha256("any")) for path in locks if files[path] == "any"]
        reasons = [reason.replace(". Its SHA-256", f"; the owning workspace of {reason.split(':', 1)[0]} has no "
                                  f"{reason.split(':', 1)[0][:-len('Cargo.toml')]}Cargo.lock. Its SHA-256")
                   if "Cargo.toml:" in reason else reason for reason in reasons]
        reasons += ["0/Cargo.lock-b/deep/Cargo.toml: the frozen locked Cargo resolution failed (manifest parse failed). Its SHA-256 is …",
                    "0/Cargo.lock/Cargo.toml: 0/Cargo.lock/Cargo.toml names no package and no workspace; the frozen locked Cargo resolution "
                    f"failed (manifest parse failed). Its SHA-256 is {sha256(NAMING['Cargo.toml'][0])}",
                    "0/Cargo.lock/deep/er/Cargo.toml: the owning workspace of 0/Cargo.lock/deep/er/Cargo.toml has no 0/Cargo.lock/deep/er/Cargo.lock. "
                    f"Its SHA-256 is {sha256(NAMING['Cargo.toml'][0])}",
                    "0/Cargo.lock/Cargo.lock: 0/Cargo.lock/Cargo.lock has ours 0.1.0 with no source, and no tracked manifest owns it. "
                    f"Its SHA-256 is {sha256(cargo('fine'))}"]
        self.expect(reasons, files | {LIST: "".join(entries)})

    def test_a_lock_file_that_is_not_enough(self):
        """One without a library, one that is only for constraints, and one for other requirements. A broken one is red by itself."""
        files = {"Cargo.lock": cargo(), "Cargo.toml": NAMING["Cargo.toml"][0], "a/requirements.txt": PIP, "a/a-requirements.in": "any"}
        files |= {"constraints.txt": PIP, "pyproject.toml": NAMING["pyproject.toml"][0]}
        reasons = [unlocked(path, files[path]) for path in ("Cargo.toml", "a/a-requirements.in", "pyproject.toml")]
        files |= {"bad/Cargo.lock": "[[", "bad/Cargo.toml": NAMING["Cargo.toml"][0]}
        said = ["Cargo.lock: 0 libraries", *(f"{path}: 1 libraries, MIT 1" for path in ("a/requirements.txt", "constraints.txt")), LAST]
        reasons = [reason.replace(". Its SHA-256", "; Cargo.toml names no package and no workspace; the frozen locked Cargo resolution "
                                  "failed (manifest parse failed). Its SHA-256")
                   if reason.startswith("Cargo.toml:") else reason for reason in reasons]
        more = [f"bad/Cargo.lock: nobody can read bad/Cargo.lock (TOMLDecodeError: Invalid initial character for a key part (at end of document)). "
                f"Its SHA-256 is {sha256('[[')}",
                f"bad/Cargo.toml: bad/Cargo.toml names no package and no workspace. Its SHA-256 is {sha256(NAMING['Cargo.toml'][0])}",
                f"Cargo.lock: Cargo.lock has ours 0.1.0 with no source, and no tracked manifest owns it. Its SHA-256 is {sha256(cargo())}"]
        self.expect([*reasons, "bad/Cargo.lock cannot be read: …", *more], files, said=said)

    def test_a_manifest_that_nobody_can_read(self):
        """With a lock file for it nobody has to, and that can lie at the top."""
        texts = {"Cargo.toml": ["[[", "a = " + "[" * 5000], "package.json": ["{", "[]", "[" * 99999], "Gemfile": [b"\xff"]}
        files = {f"{number}/{name}": text for name, some in texts.items() for number, text in enumerate(some)}
        self.expect([f"{path}: nobody can read which libraries it names (…" for path in files], files, said=[], address=NOWHERE)
        # A lock file beside it does not make an unreadable Cargo.toml readable, and then nothing owns the package ours.
        malformed = [f"{path}: nobody can read which libraries it names (…" for path in ("Cargo.toml", "deep/er/Cargo.toml")]
        malformed += ["Cargo.lock: Cargo.lock has ours 0.1.0 with no source, and no tracked manifest owns it. …"]
        self.expect(malformed, FINE | {"Cargo.toml": "[[", "deep/er/Cargo.toml": "[["}, said=[ONE, LAST])


class TheAnswer(Played):
    def test_what_does_not_fit(self):
        wrong = {"never-seen": ["osv-scanner has to look at it once, and it says so 0 times"]}
        wrong["seen-twice"] = ["osv-scanner has to look at it once, and it says so 2 times"]
        wrong["one-less"] = ["2 libraries stand in it, and osv-scanner has found 1"]
        wrong["one-more"] = ["2 libraries stand in it, and osv-scanner has found 3"]
        wrong["left-out"] = ["left-out 1.0.0 stands in it, and osv-scanner says nothing about it"]
        wrong["with-a-ghost"] = [r"osv-scanner names gh\nRED: o\x1b[31mst 1 of crates.io, and it does not stand in it"]
        wrong["named-twice"] = ["osv-scanner names named-twice 1.0.0 2 times"]
        for name, other in ("newer", "newer 9.9.9 of crates.io"), ("another-kind", "another-kind 1.0.0 of npm"):
            wrong[name] = [f"{name} 1.0.0 stands in it, and osv-scanner says nothing about it"]
            wrong[name] += [f"osv-scanner names {other}, and it does not stand in it"]
        reasons = [f"{name}/Cargo.lock: {why}" for name, whys in wrong.items() for why in whys]
        self.expect(reasons, FINE | {f"{name}/Cargo.lock": cargo(name, "strange") for name in wrong}, said=[ONE, LAST])

    def test_an_end_that_is_not_right(self):
        for code in 2, 127:
            reason = f"osv-scanner ended with {code}, and only 0 or 1 is right"
            self.expect([reason], {"Cargo.lock": cargo("left-out", "strange", f"ends-with-{code}")}, said=[])
        self.expect(["osv-scanner has not ended after 300 seconds"], {"Cargo.lock": cargo("slow")}, said=[], fast=True)

    def test_an_answer_that_is_not_right(self):
        package = '{"package": {"name": "fine", "version": "1.0.0", "ecosystem": "crates.io"}, "licenses": ["MIT"]}'
        good = f'{{"results": [{{"source": {{"path": "COPY"}}, "packages": [{package}]}}]}}'
        self.expect([], FINE, said=[ONE, LAST], ANSWER=good)
        changes = [('"results": [', '"results": {}, "x": ['), ('"results"', '"x"'), ('"packages": [', '"packages": {}, "x": [')]
        changes += [('{"path": "COPY"}', '"COPY"'), ('"fine"', "5"), ('"1.0.0"', "null"), ('["MIT"]', '"MIT"'), ('["MIT"]', "[5]")]
        changes += [('["MIT"]', "null"), ('"licenses"', '"license_violations": "", "licenses"')]
        changes += [('"ecosystem"', '"x"'), ('"crates.io"', "[]"), ('"ecosystem"', '"commit": 5, "ecosystem"')]
        for answer in [*(good.replace(*change) for change in changes), "", good[:-1], good + good, "[]", "null", "[" * 99999, b"\xff"]:
            with self.subTest(answer=answer[:130]):
                self.expect(["osv-scanner did not answer in its form: …"], FINE, said=[], ANSWER=answer)

    def test_something_that_nobody_knows(self):
        reasons = ["osv-scanner says: extraction failed on ## [group]something"]
        reasons += ["osv-scanner names a file that nobody has asked about: /somewhere/else"]
        self.expect(reasons, {"Cargo.lock": cargo("talking", "with-a-file")}, said=["Cargo.lock: 2 libraries, MIT 2", LAST])

    def test_a_licence_that_is_not_good(self):
        reasons = [f"Cargo.lock: nobody knows the licence of {name} 1.0.0" for name in ("unknown", "empty", "without")]
        reasons += [unlisted("strange"), unlisted("half-good"), "a/Cargo.lock: nobody knows the licence of unknown 1.0.0"]
        reasons += [unlisted("mixed", "MIT AND GPL-3.0-only"), unlisted("disputed", "ISC")]  # we would take ISC, but osv-scanner would not
        files = {"Cargo.lock": cargo("unknown", "empty", "without", "fine", "mixed", "half-good", "strange", "disputed")}
        said = ["Cargo.lock: 8 libraries, GPL-3.0-only 2, ISC 1, MIT 2, MIT AND GPL-3.0-only 1, UNKNOWN 3"]
        said += ["a/Cargo.lock: 1 libraries, UNKNOWN 1"]
        self.expect(reasons, files | {"a/Cargo.lock": cargo("unknown")}, said=[*said, LAST])

    def test_an_expression_about_which_osv_scanner_is_quiet(self):
        """AND needs every side, OR needs one, and AND binds closer. What is no expression, or says nothing, is never good."""
        good = ["(MIT)", "GPL-3.0-only OR GPL-2.0+ OR MIT", "MIT OR Something-Strange", "((ISC) AND (GPL-3.0-only OR MIT))"]
        good += ["GPL-3.0-only AND ISC OR MIT", "(GPL-3.0-only AND ISC OR MIT)", "MIT OR ISC AND GPL-3.0-only"]
        wrong = ["GPL-3.0-only", "MIT AND Something-Strange", "Something-Strange AND ISC AND MIT", "GPL-2.0-only OR GPL-3.0-only"]
        wrong += ["(MIT OR ISC) AND GPL-3.0-only", "GPL-3.0-only AND (ISC OR MIT)", "MIT-Modern-Variant", "MIT+", "mit", "MIT or ISC"]
        wrong += ["", " ", "()", "(MIT", "MIT)", "MIT OR (ISC", "(MIT OR) ISC", "(MIT ISC", "MIT ISC", "MIT/ISC", "MIT,", "MIT OR"]
        wrong += ["OR MIT", "MIT OR OR ISC", "MIT OR OR", "MIT OR AND", "MIT\tOR ISC", "(" * 9999 + "MIT" + ")" * 9999, "non-standard"]
        wrong += ["MIT OR NOASSERTION", "NONE OR MIT", "LicenseRef-Own OR MIT", "MIT OR DocumentRef-a:LicenseRef-b", "WITH OR MIT"]
        wrong += ["Apache-2.0 WITH LLVM-exception", "(MIT) WITH LLVM-exception", "MIT OR ISC WITH", "MIT OR ISC WITH AND"]
        wrong += ["MIT OR ISC WITH LicenseRef-Own"]
        quiet = {f"good-{number}": [licence] for number, licence in enumerate(good)} | {"both": ["MIT", "GPL-3.0-only"]}
        quiet |= {f"wrong-{number}": [licence] for number, licence in enumerate(wrong)}
        reasons = [unlisted(f"wrong-{number}", licence.replace("\t", r"\t")) for number, licence in enumerate(wrong)]
        self.expect([*reasons, unlisted("both")], {"Cargo.lock": cargo(*quiet)}, QUIET=json.dumps(quiet))

    def test_a_licence_with_an_exception(self):
        """The list has no such pair today. So this is about a copy of the check that has one, and osv-scanner still does not hear of it."""
        pair = "Apache-2.0 WITH LLVM-exception"
        copy = shutil.copytree(HERE, self.place / "copy")
        program = (copy / "licences.py").read_text()
        (copy / "licences.py").write_text(program.replace('"MPL-2.0",', f'"MPL-2.0", "{pair}",'))
        wrong = {"other": "MIT WITH LLVM-exception", "alone": "LLVM-exception", "newer-one": "Apache-2.0+ WITH LLVM-exception"}
        wrong["another"] = "Apache-2.0 WITH Classpath-exception-2.0"
        quiet = {name: [licence] for name, licence in (wrong | {"both": f"({pair}) AND MIT", "either": f"GPL-3.0-only OR {pair}"}).items()}
        files = {"Cargo.lock": cargo("with-an-exception", *quiet)}
        counted = ", ".join(f"{licence} 1" for licence in sorted([pair, *(licence for [licence] in quiet.values())]))
        said = [f"Cargo.lock: 7 libraries, {counted}", LAST]
        self.expect([unlisted(*one) for one in wrong.items()], files, said=said, QUIET=json.dumps(quiet), GITHUB_ACTION_PATH=str(copy))
        self.assertEqual(self.calls[0][0][:7], WORDS)

    def test_a_name_that_brings_something_into_the_log(self):
        self.expect([], {"::warning::a\nRED: b/Cargo.lock": cargo("fine")}, said=[rf": :warning: :a\nRED: b/{ONE}", LAST])

    def test_another_program(self):
        reason = f"osv-scanner does not start, because its checksum is {sha256(SCANNER)} and not {'0' * 64}"
        self.expect([reason], FINE, said=[], checksum="0" * 64)
        self.assertEqual(self.calls, [])
        (self.place / "text").write_text("no program")
        self.expect(["[Errno 8] …"], FINE, said=[], address=f"file://{self.place}/text", checksum=sha256("no program"))

    def test_a_program_that_does_not_come(self):
        def answer(server):
            with server.accept()[0] as line:
                line.recv(9999)
                line.sendall(f"HTTP/1.1 200 OK\r\nContent-Length: {len(SCANNER) + 1}\r\n\r\n{SCANNER}".encode())

        with socket.create_server(("127.0.0.1", 0)) as server:
            threading.Thread(target=answer, args=[server], daemon=True).start()
            for address in NOWHERE, f"http://127.0.0.1:{server.getsockname()[1]}":  # the second one is cut off
                self.expect([f"{address} could not be fetched: …"], FINE, said=[], address=address)


class TheExceptions(Played):
    def test_first_the_entry_and_then_the_library(self):
        strange = {"Cargo.lock": cargo("strange", "without"), "go.mod": "module any", "Gemfile": "gem 'any'"}
        excused = {LIST: entry() + entry(name="without", licence="UNKNOWN") + entry("file")}
        excused[LIST] += entry("file", path="Gemfile", sha256=sha256("gem 'any'"))
        for main, change in (excused, strange), (strange | excused, {}), (strange | excused, None):
            self.expect([], main, change, said=["Cargo.lock: 2 libraries, GPL-3.0-only 1, UNKNOWN 1", LAST])
        reasons = [unlisted("strange"), "Cargo.lock: nobody knows the licence of without 1.0.0", GO, unlocked("Gemfile", "gem 'any'")]
        new_here = [f"{why}. The entry for it is new here. It counts as soon as the base has it" for why in reasons]
        self.expect(new_here, {}, strange | excused)
        others = excused[LIST].replace("Looked at.", "Looked at it."), excused[LIST].replace(str(TODAY), str(day(1))), excused[LIST] + "[["
        for before in {}, *({LIST: text} for text in others):  # the same for a library that is there already
            self.expect(new_here, strange | before, excused)
        self.expect(reasons, strange | excused, {LIST: ""})

    def test_an_entry_is_for_one_thing(self):
        text = entry(lock="a/Cargo.lock") + entry(name="fine") + entry(version="1.0.1") + entry(licence="MIT")
        text += entry("file") + entry("file", path="a/go.mod", sha256=sha256("module any\n"))
        files = {"Cargo.lock": cargo("strange", "fine"), "a/Cargo.lock": cargo("fine"), "go.mod": "module any\n", LIST: text}
        waiting = ["a/Cargo.lock strange 1.0.0 GPL-3.0-only", "Cargo.lock fine 1.0.0 GPL-3.0-only", "Cargo.lock strange 1.0.1 GPL-3.0-only"]
        waiting += ["Cargo.lock strange 1.0.0 MIT", f"go.mod {sha256('module any')}", f"a/go.mod {sha256('module any\n')}"]
        said = [f"{LIST}: the entry for {what} waits until {TODAY}" for what in waiting]
        said += ["Cargo.lock: 2 libraries, GPL-3.0-only 1, MIT 1", f"a/{ONE}", LAST]
        self.expect([unlisted("strange"), GO.replace(sha256("module any"), sha256("module any\n"))], files, said=said)

    def test_an_entry_that_nothing_needs(self):
        text = "".join(entry(name=f"in{number}", waits_until=day(number)) for number in (-1, 0, 30, 31))
        text += "".join(entry(lock=f"{name}/Cargo.lock", waits_until=day(-1)) for name in ("bad", "gone"))
        text += entry("file", waits_until=day(-1))
        text += entry(waits_until=day(-99)) + entry(name="half-good", waits_until=day(99))  # needed, so their day does not matter
        gone = "Cargo.lock in-1 1.0.0 GPL-3.0-only", "gone/Cargo.lock strange 1.0.0 GPL-3.0-only", f"go.mod {sha256('module any')}"
        reasons = ["bad/Cargo.lock cannot be read: …", *(f"{LIST}: the entry for {what} is not needed. Delete it" for what in gone)]
        reasons += [f"{LIST}: the entry for Cargo.lock in31 1.0.0 GPL-3.0-only may wait for 30 days at most"]
        said = [f"{LIST}: the entry for Cargo.lock in{number} 1.0.0 GPL-3.0-only waits until {day(number)}" for number in (0, 30)]
        files = {"Cargo.lock": cargo("strange", "half-good"), "bad/Cargo.lock": "[[", LIST: text}
        self.expect([*reasons, "bad/Cargo.lock: nobody can read bad/Cargo.lock (…"], files, said=[*said, "Cargo.lock: 2 libraries, GPL-3.0-only 2, MIT 1", LAST])

    def test_a_list_that_is_not_right(self):
        changes = {"more": "x"}, {"reason": None}, {"reason": " "}, {"version": 1}, {"licence": ""}
        changes += {"waits_until": str(TODAY)}, {"waits_until": datetime.datetime(2027, 1, 20)}
        texts = ["[[other]]", *(entry(name="other", **change) for change in changes), entry("file", sha256=None), entry("file", path=" ")]
        texts += [entry("file") * 2, entry(reason="Another one."), entry(waits_until=day(1))]
        texts = [entry() + text for text in texts]  # the first one is right, and it does not count either
        for text in [*texts, "[[library", "library = 5", "[library]", "library = [5]", "a = " + "[" * 5000, b"\xff"]:
            with self.subTest(text=text[-130:]):
                self.expect([f"{LIST} is not right: …", unlisted("strange")], {"Cargo.lock": cargo("strange"), LIST: text})


class TheRealOne(Played):
    def test_a_tiny_project(self):
        """Nothing is played here: the check fetches osv-scanner itself, and deps.dev answers it. OSV_SCANNER can be the path of a copy."""
        if os.environ.get("WITHOUT_OSV_SCANNER"):
            self.skipTest("WITHOUT_OSV_SCANNER is set, so nobody has asked the real osv-scanner")
        copy = os.environ.get("OSV_SCANNER")
        places = [f"git+https://example.com/itoa#{COMMIT}", f"git+ssh://git@example.com/ms.git#{COMMIT}"]
        web = {"node_modules/ms": npm("ms", version="2.1.3"), "node_modules/a/node_modules/ms": {"version": "2.1.3", "resolved": places[1]}}
        files = {"Cargo.lock": joined(cargo("itoa", "wasmtime", "webpki-roots"), cargo("itoa", source=places[0]))}
        files |= {"package-lock.json": json.dumps({"packages": web}), "requirements.txt": "Six==1.16.0 --hash=sha256:a"}
        reasons = [unlisted("wasmtime", "Apache-2.0 WITH LLVM-exception"), unlisted("webpki-roots", "CDLA-Permissive-2.0")]
        reasons += [foreign("Cargo.lock: itoa 1.0.0", places[0]), foreign("package-lock.json: ms 2.1.3", places[1])]
        said = ["Cargo.lock: 4 libraries, Apache-2.0 OR MIT 1, Apache-2.0 WITH LLVM-exception 1, CDLA-Permissive-2.0 1, UNKNOWN 1"]
        said += ["package-lock.json: 2 libraries, MIT 1, UNKNOWN 1", "requirements.txt: 1 libraries, MIT 1"]
        said += ["osv-scanner 2.8.1, SHA-256 57f5f728d1d2e5fe74c38e9e900d3ce707316b206360cfc3a798eb997d183b1f"]
        options = f"--scanner={Path(copy).resolve().as_uri()}" if copy else ""
        reasons += ["Cargo.lock: Cargo.lock has the dependency edge itoa, and it does not name exactly one package. …",
                    "Cargo.toml: the frozen locked Cargo resolution failed (lockfile rejected). Its SHA-256 is …"]
        self.expect(reasons, files, said=said, options=options, **(os.environ | self.env))


    def test_each_registry_keeps_its_own_identity(self):
        """The same name and version from two registries are two libraries through the real pinned scanner and exceptions."""
        one, other = "registry+https://example.com/index", "registry+https://other.example/index"
        files = {"Cargo.lock": joined(cargo("itoa"), cargo("itoa", source=one), cargo("itoa", source=other))}
        ambiguous = ["Cargo.lock: Cargo.lock has the dependency edge itoa, and it does not name exactly one package. …",
                     "Cargo.toml: the frozen locked Cargo resolution failed (lockfile rejected). Its SHA-256 is …"]
        both = [foreign("Cargo.lock: itoa 1.0.0", place) for place in (one, other)]
        real_last = f"osv-scanner {licences.lock_files.VERSION}, SHA-256 {licences.lock_files.CHECKSUM}"
        real_said = ["Cargo.lock: 3 libraries, Apache-2.0 OR MIT 1, UNKNOWN 2", real_last]
        copy = os.environ.get("OSV_SCANNER")
        options = f"--scanner={Path(copy).resolve().as_uri()}" if copy else ""
        self.expect([*both, *ambiguous], files, said=real_said, options=options, **(os.environ | self.env))
        excused = files | {LIST: entry(name="itoa", licence=f"UNKNOWN, from {one}")}
        self.expect([both[1], *ambiguous], excused, said=real_said, options=options, **(os.environ | self.env))

class TheCargoWitnesses(unittest.TestCase):
    """Each point of the Cargo HOLD has a case that is red, and a valid local project stays green."""

    def setUp(self):
        self._old_pins = (licences.CARGO_PIN_SHA256, licences.RUSTC_PIN_SHA256)
        self._old_env = {k: os.environ.get(k) for k in ("LICENCES_CARGO_BIN", "LICENCES_RUSTC_BIN", "LICENCES_CARGO_CACHE", "RUNNER_ENVIRONMENT", "LICENCES_REQUIRE_OS_CONFINEMENT")}

    def tearDown(self):
        licences.CARGO_PIN_SHA256, licences.RUSTC_PIN_SHA256 = self._old_pins
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    OURS = '[package]\nname = "ours"\nversion = "0.1.0"\nedition = "2021"\n'
    LOCK = '[[package]]\nname = "ours"\nversion = "0.1.0"\n'
    SUM = "a" * 64

    def findings(self, tomls, locks, tracked=None):
        files = {**tomls, **locks, "src/lib.rs": ""} if tracked is None else tracked
        return list(licences.cargo_findings(tomls, locks, set(), files))

    def reasons(self, found):
        return [why for _, why in found]

    def test_a_valid_local_project_is_green(self):
        found = self.findings({"Cargo.toml": self.OURS}, {"Cargo.lock": self.LOCK})
        self.assertEqual(found, [])

    def test_an_unreadable_manifest_is_red(self):
        found = self.findings({"Cargo.toml": "[["}, {"Cargo.lock": self.LOCK})
        self.assertTrue(any("nobody can read Cargo.toml" in why for why in self.reasons(found)), found)

    def test_an_unreadable_lock_is_red(self):
        found = self.findings({"Cargo.toml": self.OURS}, {"Cargo.lock": "[["})
        self.assertTrue(any("nobody can read Cargo.lock" in why for why in self.reasons(found)), found)

    def test_a_malformed_manifest_beside_a_lock_is_red(self):
        found = list(manifests.without_lock({"Cargo.toml": "[["}, ["Cargo.lock"]))
        self.assertTrue(any("nobody can read which libraries it names" in why for _, why in found), found)

    def test_an_inventory_that_is_no_list_is_red(self):
        found = self.findings({"Cargo.toml": self.OURS}, {"Cargo.lock": "package = 5\n"})
        self.assertTrue(any("package list that is no list of records" in why for why in self.reasons(found)), found)

    def test_a_package_that_is_no_record_is_red(self):
        found = self.findings({"Cargo.toml": self.OURS}, {"Cargo.lock": "package = [5]\n"})
        self.assertTrue(any("no record with a name and a version" in why for why in self.reasons(found)), found)

    def test_a_crates_io_package_without_a_checksum_is_red(self):
        lock = self.LOCK + '\n[[package]]\nname = "fine"\nversion = "1.0.0"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n'
        found = self.findings({"Cargo.toml": self.OURS}, {"Cargo.lock": lock})
        self.assertTrue(any("checksum of fine 1.0.0" in why for why in self.reasons(found)), found)

    def test_a_package_named_ours_without_a_manifest_is_red(self):
        found = self.findings({}, {"Cargo.lock": self.LOCK})
        self.assertTrue(any("ours 0.1.0 with no source, and no tracked manifest owns it" in why for why in self.reasons(found)), found)

    def test_a_manifest_without_its_owning_lock_is_red(self):
        found = self.findings({"Cargo.toml": self.OURS}, {})
        self.assertTrue(any("has no Cargo.lock" in why for why in self.reasons(found)), found)

    def test_a_path_dependency_that_leaves_the_repository_is_red(self):
        toml = self.OURS + '\n[dependencies]\naway = { path = "../away" }\n'
        found = self.findings({"Cargo.toml": toml}, {"Cargo.lock": self.LOCK})
        self.assertTrue(any("path dependency away" in why for why in self.reasons(found)), found)

    def test_a_path_dependency_inside_the_repository_is_checked(self):
        toml = self.OURS + '\n[dependencies]\npart = { path = "part" }\n'
        part = '[package]\nname = "part"\nversion = "0.1.0"\nedition = "2021"\n'
        lock = self.LOCK + '\n[[package]]\nname = "part"\nversion = "0.1.0"\n'
        tracked = {"Cargo.toml": toml, "Cargo.lock": lock, "src/lib.rs": "", "part/Cargo.toml": part, "part/src/lib.rs": ""}
        found = self.findings({"Cargo.toml": toml, "part/Cargo.toml": part}, {"Cargo.lock": lock}, tracked)
        self.assertFalse(any("path dependency" in why for why in self.reasons(found)), found)

    def test_without_a_pinned_cargo_the_proof_fails_closed(self):
        old, folders = licences.CARGO_TOOLS, licences.CARGO_TOOLCHAINS
        os.environ.pop("LICENCES_CARGO_BIN", None)
        licences.CARGO_TOOLS, licences.CARGO_TOOLCHAINS = ("/nowhere/cargo",), ()
        try:
            found = self.findings({"Cargo.toml": self.OURS}, {"Cargo.lock": self.LOCK})
        finally:
            licences.CARGO_TOOLS, licences.CARGO_TOOLCHAINS = old, folders
        self.assertTrue(any("no pinned cargo" in why for why in self.reasons(found)), found)

    def test_a_fake_vendor_checksum_does_not_excuse_missing_lock(self):
        tracked = {"vendor/fake/Cargo.toml": self.OURS, "vendor/fake/.cargo-checksum.json": "{}"}
        found = self.findings({"vendor/fake/Cargo.toml": self.OURS}, {}, tracked)
        self.assertTrue(any("checksum" in why or "Cargo.lock" in why for why in self.reasons(found)), found)

    def test_a_vendor_checksum_with_tampered_file_is_red(self):
        import hashlib as _hl
        pkg_toml = '[package]\nname = "dep"\nversion = "0.1.0"\nedition = "2021"\n'
        meta = json.dumps({"package": self.SUM, "files": {"Cargo.toml": "b" * 64}})
        tracked = {"vendor/dep/Cargo.toml": pkg_toml, "vendor/dep/.cargo-checksum.json": meta, "vendor/dep/src/lib.rs": ""}
        found = self.findings({"vendor/dep/Cargo.toml": pkg_toml}, {}, tracked)
        self.assertTrue(any("digest mismatch" in why for why in self.reasons(found)), found)

    def test_a_vendor_checksum_not_in_any_lock_is_red(self):
        import hashlib as _hl
        pkg_toml = '[package]\nname = "dep"\nversion = "0.1.0"\nedition = "2021"\n'
        lib_rs = "pub fn ok() -> u32 { 1 }\n"
        meta = json.dumps({
            "package": self.SUM,
            "files": {
                "Cargo.toml": _hl.sha256(pkg_toml.encode()).hexdigest(),
                "src/lib.rs": _hl.sha256(lib_rs.encode()).hexdigest(),
            },
        })
        tracked = {"vendor/dep/Cargo.toml": pkg_toml, "vendor/dep/src/lib.rs": lib_rs, "vendor/dep/.cargo-checksum.json": meta}
        found = self.findings({"vendor/dep/Cargo.toml": pkg_toml}, {}, tracked)
        self.assertTrue(any("no tracked Cargo.lock verifies dep 0.1.0" in why for why in self.reasons(found)), found)

    def test_a_verified_vendored_crate_reachable_from_lock_is_green(self):
        import hashlib as _hl, io as _io, tarfile as _tf, tempfile as _tmp
        root_toml = '[package]\nname = "ours"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\ndep = "0.1.0"\n'
        dep_toml = '[package]\nname = "dep"\nversion = "0.1.0"\nedition = "2021"\n'
        dep_lib = "pub fn ok() -> u32 { 1 }\n"
        buf = _io.BytesIO()
        with _tf.open(fileobj=buf, mode="w:gz") as tar:
            for name, payload in (("dep-0.1.0/Cargo.toml", dep_toml.encode()), ("dep-0.1.0/src/lib.rs", dep_lib.encode())):
                info = _tf.TarInfo(name=name)
                info.size = len(payload)
                tar.addfile(info, _io.BytesIO(payload))
        archive_bytes = buf.getvalue()
        archive_sha = _hl.sha256(archive_bytes).hexdigest()
        meta = json.dumps({
            "package": archive_sha,
            "files": {
                "Cargo.toml": _hl.sha256(dep_toml.encode()).hexdigest(),
                "src/lib.rs": _hl.sha256(dep_lib.encode()).hexdigest(),
            },
        })
        lock = (
            'version = 3\n\n'
            '[[package]]\nname = "dep"\nversion = "0.1.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
            f'checksum = "{archive_sha}"\n\n'
            '[[package]]\nname = "ours"\nversion = "0.1.0"\ndependencies = [\n "dep",\n]\n'
        )
        tracked = {
            "Cargo.toml": root_toml,
            "Cargo.lock": lock,
            "src/lib.rs": "",
            "vendor/dep/Cargo.toml": dep_toml,
            "vendor/dep/src/lib.rs": dep_lib,
            "vendor/dep/.cargo-checksum.json": meta,
        }
        with _tmp.TemporaryDirectory() as cache_dir:
            (Path(cache_dir) / "dep-0.1.0.crate").write_bytes(archive_bytes)
            os.environ["LICENCES_CARGO_CACHE"] = cache_dir
            found = self.findings({"Cargo.toml": root_toml, "vendor/dep/Cargo.toml": dep_toml}, {"Cargo.lock": lock}, tracked)
            self.assertEqual(found, [])

    def test_uncached_registry_dependency_in_empty_home_fails_closed(self):
        root_toml = '[package]\nname = "ours"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\ndep = "0.1.0"\n'
        lock = (
            'version = 3\n\n'
            '[[package]]\nname = "dep"\nversion = "0.1.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
            f'checksum = "{self.SUM}"\n\n'
            '[[package]]\nname = "ours"\nversion = "0.1.0"\ndependencies = [\n "dep",\n]\n'
        )
        found = self.findings({"Cargo.toml": root_toml}, {"Cargo.lock": lock})
        self.assertTrue(any("missing verified crate archive" in why for why in self.reasons(found)), found)

    def test_untrusted_cargo_config_fails_closed(self):
        tracked = {"Cargo.toml": self.OURS, "Cargo.lock": self.LOCK, "src/lib.rs": "", ".cargo/config.toml": "[build]\nrustc-wrapper = \"evil\"\n"}
        found = self.findings({"Cargo.toml": self.OURS}, {"Cargo.lock": self.LOCK}, tracked)
        self.assertTrue(any("untrusted Cargo or toolchain config" in why for why in self.reasons(found)), found)

    def test_self_hosted_runner_without_pin_fails_closed(self):
        old_env = os.environ.get("RUNNER_ENVIRONMENT")
        os.environ["RUNNER_ENVIRONMENT"] = "self-hosted"
        os.environ.pop("LICENCES_CARGO_SHA256", None)
        os.environ.pop("LICENCES_RUSTC_SHA256", None)
        try:
            self.assertIsNone(licences.cargo_tool())
        finally:
            if old_env is None:
                os.environ.pop("RUNNER_ENVIRONMENT", None)
            else:
                os.environ["RUNNER_ENVIRONMENT"] = old_env

    def test_cargo_pin_mismatch_fails_closed(self):
        old_pin = licences.CARGO_PIN_SHA256
        licences.CARGO_PIN_SHA256 = "0" * 64
        try:
            self.assertIsNone(licences.cargo_tool())
        finally:
            licences.CARGO_PIN_SHA256 = old_pin

    def test_a_symlink_in_tracked_tree_fails_closed(self):
        import subprocess as _sp, tempfile as _tf
        with _tf.TemporaryDirectory() as tmp:
            env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e"}
            _sp.run(["git", "init", "-q"], cwd=tmp, env=env, check=True)
            (Path(tmp) / "Cargo.toml").write_text(self.OURS)
            (Path(tmp) / "Cargo.lock").write_text(self.LOCK)
            os.symlink("/etc/passwd", Path(tmp) / "link.rs")
            _sp.run(["git", "add", "."], cwd=tmp, env=env, check=True)
            _sp.run(["git", "commit", "-q", "-m", "init"], cwd=tmp, env=env, check=True)
            old_cwd = os.getcwd()
            os.chdir(tmp)
            try:
                _, problems = licences.audit_tree()
            finally:
                os.chdir(old_cwd)
            self.assertTrue(any("non-regular git entry" in why for _, why in problems), problems)
        import sys as _sys
        for name in ("Cargo.toml", "Cargo.lock", "package.json"):
            with self.subTest(name=name), _tf.TemporaryDirectory() as tmp:
                _sp.run(["git", "init", "-q"], cwd=tmp, env=env, check=True)
                (Path(tmp) / name).symlink_to("absent-fixture-target")
                _sp.run(["git", "add", "."], cwd=tmp, env=env, check=True)
                _sp.run(["git", "commit", "-qm", "nonregular-only"], cwd=tmp, env=env, check=True)
                result = _sp.run([_sys.executable, "-I", "-B", licences.__file__], cwd=tmp, env=env,
                                 capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 1, (result.stdout, result.stderr))
                self.assertIn("non-regular git entry", result.stdout)
                self.assertNotIn("no lock file", result.stdout)
                self.assertEqual(result.stderr, "")
        with _tf.TemporaryDirectory() as tmp:
            _sp.run(["git", "init", "-q"], cwd=tmp, env=env, check=True)
            (Path(tmp) / "README.md").write_text("no dependencies\n")
            _sp.run(["git", "add", "."], cwd=tmp, env=env, check=True)
            _sp.run(["git", "commit", "-qm", "regular-only"], cwd=tmp, env=env, check=True)
            result = _sp.run([_sys.executable, "-I", "-B", licences.__file__], cwd=tmp, env=env,
                             capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
            self.assertIn("no lock file", result.stdout)

    def test_oversized_tracked_tree_fails_closed_before_reading(self):
        import contextlib, io, subprocess, sys, tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e"}
            subprocess.run(["git", "init", "-q"], cwd=tmp, env=env, check=True)
            (Path(tmp) / "Cargo.toml").write_text(self.OURS)
            (Path(tmp) / "Cargo.lock").write_text(self.LOCK)
            subprocess.run(["git", "add", "."], cwd=tmp, env=env, check=True)
            subprocess.run(["git", "commit", "-qm", "oversized-tree"], cwd=tmp, env=env, check=True)
            old = os.getcwd()
            os.chdir(tmp)
            try:
                with patch.object(licences, "PROOF_BYTES", 1), patch.object(sys, "argv", ["licences.py"]), \
                     patch.object(licences, "content", side_effect=AssertionError("blob read forbidden")) as blob, \
                     patch.object(licences.lock_files, "look_at", side_effect=AssertionError("scanner forbidden")) as scanner, \
                     patch.object(licences, "read_list", side_effect=AssertionError("exception lookup forbidden")) as exceptions, \
                     contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertTrue(licences.main())
                blob.assert_not_called()
                scanner.assert_not_called()
                exceptions.assert_not_called()
                self.assertIn("size or count bound", output.getvalue())
            finally:
                os.chdir(old)
        old_limit = licences.PROOF_BYTES
        licences.PROOF_BYTES = 10
        try:
            found = self.findings({"Cargo.toml": self.OURS}, {"Cargo.lock": self.LOCK})
        finally:
            licences.PROOF_BYTES = old_limit
        self.assertTrue(any("too many" in why for why in self.reasons(found)), found)

    def test_bounded_output_limit_kills_runaway_process(self):
        import sys as _sys
        rc, _, _, exceeded = licences._run_bounded(
            [_sys.executable, "-c", "import sys; sys.stdout.write('x' * 50000)"],
            cwd=".", env={"PATH": os.environ["PATH"]}, timeout=10, max_bytes=1024,
        )
        self.assertTrue(exceeded)
        self.assertIsNone(rc)

    def test_empty_or_partial_cargo_metadata_output_fails_closed(self):
        _, why = licences._parse_metadata(b'{"packages": [], "workspace_members": [], "resolve": {"nodes": []}}', "Cargo.lock", {"package": []})
        self.assertIsNotNone(why)
        self.assertIn("empty or partial", why)

    def test_orphan_package_in_cargo_lock_not_resolved_by_cargo_is_red(self):
        # Directly witness _parse_metadata rejecting an unreferenced Cargo.lock entry even if cargo returned only workspace pkgs.
        meta = json.dumps({
            "packages": [{"id": "ours 0.1.0", "name": "ours", "version": "0.1.0", "source": None}],
            "workspace_members": ["ours 0.1.0"],
            "resolve": {"nodes": [{"id": "ours 0.1.0", "dependencies": []}]},
        }).encode()
        lock_doc = {"package": [
            {"name": "ours", "version": "0.1.0"},
            {"name": "orphan", "version": "1.0.0", "source": "registry+https://github.com/rust-lang/crates.io-index"},
        ]}
        _, why = licences._parse_metadata(meta, "Cargo.lock", lock_doc)
        self.assertIsNotNone(why)
        self.assertIn("unreferenced package orphan 1.0.0", why)

    def test_scanner_omitted_wrong_and_duplicate_outputs_fail_closed(self):
        stands = {("crates.io", "a", "1.0.0", ""): [("a", "1.0.0", None)]}
        # Omitted output
        omitted = list(licences.lock_files.misfits(1, stands, ["1"], []))
        self.assertTrue(any("says nothing about it" in msg for msg in omitted), omitted)
        # Wrong/unexpected output
        wrong_lib = licences.lock_files.Library("b", "1.0.0", ["MIT"], [], None)
        wrong = list(licences.lock_files.misfits(1, stands, ["1"], [(("crates.io", "b", "1.0.0", ""), wrong_lib)]))
        self.assertTrue(any("does not stand in it" in msg for msg in wrong), wrong)
        # Duplicate output
        good_lib = licences.lock_files.Library("a", "1.0.0", ["MIT"], [], None)
        dup = list(licences.lock_files.misfits(1, stands, ["1"], [(("crates.io", "a", "1.0.0", ""), good_lib)] * 2))
        self.assertTrue(any("2 times" in msg for msg in dup), dup)

    def test_missing_cargo_pin_fails_closed_without_executing_binary(self):
        from unittest.mock import patch
        licences.CARGO_PIN_SHA256 = None
        licences.RUSTC_PIN_SHA256 = None
        with patch.object(licences.subprocess, "run", side_effect=AssertionError("must not execute cargo without pin")) as run_mock:
            self.assertIsNone(licences.cargo_tool())
        run_mock.assert_not_called()

    def test_vendor_unlisted_extra_file_fails_closed(self):
        import hashlib as _hl
        dep_toml = '[package]\nname = "dep"\nversion = "0.1.0"\nedition = "2021"\n'
        dep_lib = "pub fn ok() -> u32 { 1 }\n"
        meta = json.dumps({
            "package": self.SUM,
            "files": {
                "Cargo.toml": _hl.sha256(dep_toml.encode()).hexdigest(),
                "src/lib.rs": _hl.sha256(dep_lib.encode()).hexdigest(),
            },
        })
        tracked = {
            "vendor/dep/Cargo.toml": dep_toml,
            "vendor/dep/src/lib.rs": dep_lib,
            "vendor/dep/src/extra_unlisted.rs": "// hidden code\n",
            "vendor/dep/.cargo-checksum.json": meta,
        }
        found = self.findings({"vendor/dep/Cargo.toml": dep_toml}, {}, tracked)
        self.assertTrue(any("unlisted file" in why for why in self.reasons(found)), found)

    def test_vendor_duplicate_source_name_version_collision_fails_closed(self):
        import hashlib as _hl
        root_toml = '[package]\nname = "ours"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\ndep = "0.1.0"\n'
        dep_toml = '[package]\nname = "dep"\nversion = "0.1.0"\nedition = "2021"\n'
        dep_lib = "pub fn ok() -> u32 { 1 }\n"
        meta = json.dumps({
            "package": self.SUM,
            "files": {
                "Cargo.toml": _hl.sha256(dep_toml.encode()).hexdigest(),
                "src/lib.rs": _hl.sha256(dep_lib.encode()).hexdigest(),
            },
        })
        lock = (
            'version = 3\n\n'
            '[[package]]\nname = "dep"\nversion = "0.1.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
            f'checksum = "{self.SUM}"\n\n'
            '[[package]]\nname = "ours"\nversion = "0.1.0"\ndependencies = [\n "dep",\n]\n'
        )
        tracked = {
            "Cargo.toml": root_toml, "Cargo.lock": lock, "src/lib.rs": "",
            "vendor/a/Cargo.toml": dep_toml, "vendor/a/src/lib.rs": dep_lib, "vendor/a/.cargo-checksum.json": meta,
            "vendor/b/Cargo.toml": dep_toml, "vendor/b/src/lib.rs": dep_lib, "vendor/b/.cargo-checksum.json": meta,
        }
        found = self.findings(
            {"Cargo.toml": root_toml, "vendor/a/Cargo.toml": dep_toml, "vendor/b/Cargo.toml": dep_toml},
            {"Cargo.lock": lock}, tracked,
        )
        self.assertTrue(any("collides with" in why for why in self.reasons(found)), found)

    def test_verified_crate_archive_cache_positive_and_tampered_negative(self):
        import hashlib as _hl, io as _io, tarfile as _tf, tempfile as _tmp
        dep_toml = b'[package]\nname = "dep"\nversion = "0.1.0"\nedition = "2021"\n'
        dep_lib = b"pub fn ok() -> u32 { 42 }\n"
        buf = _io.BytesIO()
        with _tf.open(fileobj=buf, mode="w:gz") as tar:
            for name, payload in (("dep-0.1.0/Cargo.toml", dep_toml), ("dep-0.1.0/src/lib.rs", dep_lib)):
                info = _tf.TarInfo(name=name)
                info.size = len(payload)
                tar.addfile(info, _io.BytesIO(payload))
        archive_bytes = buf.getvalue()
        archive_sha = _hl.sha256(archive_bytes).hexdigest()
        root_toml = '[package]\nname = "ours"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\ndep = "0.1.0"\n'
        lock = (
            'version = 3\n\n'
            '[[package]]\nname = "dep"\nversion = "0.1.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
            f'checksum = "{archive_sha}"\n\n'
            '[[package]]\nname = "ours"\nversion = "0.1.0"\ndependencies = [\n "dep",\n]\n'
        )
        with _tmp.TemporaryDirectory() as cache_dir:
            crate_path = Path(cache_dir) / "dep-0.1.0.crate"
            crate_path.write_bytes(archive_bytes)
            os.environ["LICENCES_CARGO_CACHE"] = cache_dir
            # Positive: verified .crate archive matching Cargo.lock checksum resolves cleanly offline
            found_ok = self.findings({"Cargo.toml": root_toml}, {"Cargo.lock": lock})
            self.assertEqual(found_ok, [])
            # Negative: single-byte tamper in .crate archive fails closed
            crate_path.write_bytes(archive_bytes + b"X")
            found_bad = self.findings({"Cargo.toml": root_toml}, {"Cargo.lock": lock})
            self.assertTrue(any("crate archive SHA-256 mismatch" in why for why in self.reasons(found_bad)), found_bad)

    def test_bounded_runner_kills_descendant_process_group(self):
        import fcntl as _fcntl, sys as _sys, tempfile as _tmp, time as _time
        with _tmp.TemporaryDirectory() as tmp:
            lock_file = Path(tmp) / "grandchild.lock"
            child_py = f"import fcntl, time; f = open({str(lock_file)!r}, 'w'); fcntl.flock(f, fcntl.LOCK_EX); time.sleep(60)"
            code = (
                "import subprocess, sys, time; "
                f"p = subprocess.Popen([sys.executable, '-c', {child_py!r}]); "
                "time.sleep(0.15); "
                "sys.stdout.write('x' * 50000); sys.stdout.flush(); time.sleep(60)"
            )
            rc, _, _, exceeded = licences._run_bounded(
                [_sys.executable, "-c", code], cwd=tmp, env={"PATH": ""}, timeout=10, max_bytes=1024, rw_bind=tmp,
            )
            self.assertTrue(exceeded)
            self.assertIsNone(rc)
            if lock_file.exists():
                for _ in range(25):
                    try:
                        with open(lock_file, "a") as fh:
                            _fcntl.flock(fh, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                            _fcntl.flock(fh, _fcntl.LOCK_UN)
                        break
                    except BlockingIOError:
                        _time.sleep(0.1)
                else:
                    self.fail("grandchild still holds lock after bounded kill")

    def test_metadata_mismatched_resolve_nodes_or_edges_fails_closed(self):
        lock_doc = {"package": [
            {"name": "ours", "version": "0.1.0", "dependencies": []},
            {"name": "dep", "version": "0.1.0", "source": "registry+https://github.com/rust-lang/crates.io-index"},
        ]}
        # Case 1: package set does not match resolve.nodes set
        meta_mismatch = json.dumps({
            "packages": [
                {"id": "ours 0.1.0", "name": "ours", "version": "0.1.0", "source": None},
                {"id": "dep 0.1.0", "name": "dep", "version": "0.1.0", "source": "registry+https://github.com/rust-lang/crates.io-index"},
            ],
            "workspace_members": ["ours 0.1.0"],
            "resolve": {"nodes": [{"id": "ours 0.1.0", "dependencies": []}]},
        }).encode()
        _, why1 = licences._parse_metadata(meta_mismatch, "Cargo.lock", lock_doc)
        self.assertIsNotNone(why1)
        self.assertIn("does not match its resolve node set", why1)
        # Case 2: resolve.nodes contains edge missing from Cargo.lock
        meta_edge = json.dumps({
            "packages": [
                {"id": "ours 0.1.0", "name": "ours", "version": "0.1.0", "source": None},
                {"id": "dep 0.1.0", "name": "dep", "version": "0.1.0", "source": "registry+https://github.com/rust-lang/crates.io-index"},
            ],
            "workspace_members": ["ours 0.1.0"],
            "resolve": {"nodes": [
                {"id": "ours 0.1.0", "dependencies": ["dep 0.1.0"]},
                {"id": "dep 0.1.0", "dependencies": []},
            ]},
        }).encode()
        _, why2 = licences._parse_metadata(meta_edge, "Cargo.lock", lock_doc)
        self.assertIsNotNone(why2)
        self.assertIn("missing from Cargo.lock", why2)

    def test_valid_disambiguated_multi_registry_identity_positive(self):
        # Unambiguous valid Cargo.lock with disambiguated dependency edges for crates.io vs foreign registry.
        foreign_reg = "registry+https://example.com/index"
        lock = (
            'version = 3\n\n'
            '[[package]]\nname = "itoa"\nversion = "1.0.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
            f'checksum = "{self.SUM}"\n\n'
            '[[package]]\nname = "itoa"\nversion = "1.0.0"\n'
            f'source = "{foreign_reg}"\n\n'
            '[[package]]\nname = "ours"\nversion = "0.1.0"\n'
            'dependencies = [\n'
            ' "itoa 1.0.0 (registry+https://github.com/rust-lang/crates.io-index)",\n'
            f' "itoa 1.0.0 ({foreign_reg})",\n'
            ']\n'
        )
        # Verify lock_problems accepts this unambiguous lock when foreign source is excused
        import tomllib as _tl
        ldoc = _tl.loads(lock)
        excused = {("Cargo.lock", "itoa", "1.0.0", foreign_reg)}
        self.assertEqual(list(licences.lock_problems("Cargo.lock", ldoc, excused)), [])
        # Verify real pinned osv-scanner classifies crates.io itoa as Apache-2.0 OR MIT and foreign itoa as UNKNOWN
        copy = os.environ.get("OSV_SCANNER")
        addr = Path(copy).resolve().as_uri() if copy else licences.lock_files.ADDRESS
        known, problems = licences.lock_files.look_at({"Cargo.lock": lock.encode()}, licences.LICENCES, addr, licences.lock_files.CHECKSUM)
        self.assertEqual(problems, [])
        libs = known["Cargo.lock"]
        self.assertEqual(len(libs), 2)
        by_where = {lib.where: lib for lib in libs}
        self.assertIn(None, by_where)
        self.assertIn(foreign_reg, by_where)
        self.assertTrue(any(licences.is_good(l) for l in by_where[None].licences), by_where[None])
        self.assertEqual(by_where[foreign_reg].licences, ["UNKNOWN"])

    def test_frozen_proof_passes_exact_verified_rustc_and_hermetic_env(self):
        from unittest.mock import patch
        os.environ["CANARY_SECRET"] = "must-never-leak"
        captured = {}
        real_run = licences._run_bounded
        def spy(cmd, cwd, env, timeout=60, max_bytes=licences.PROOF_OUTPUT, **kw):
            captured["cmd"] = cmd
            captured["env"] = dict(env)
            return real_run(cmd, cwd, env, timeout=timeout, max_bytes=max_bytes, **kw)
        try:
            with patch.object(licences, "_run_bounded", side_effect=spy):
                found = self.findings({"Cargo.toml": self.OURS}, {"Cargo.lock": self.LOCK})
            self.assertEqual(found, [])
            env = captured["env"]
            self.assertEqual(env["PATH"], "")
            self.assertNotIn("CANARY_SECRET", env)
            self.assertIn("RUSTC", env)
            self.assertTrue(Path(env["RUSTC"]).name == "rustc", env["RUSTC"])
            self.assertTrue(env["TMPDIR"].startswith(str(Path(env["HOME"]).parent)), env)
            self.assertEqual(env["CARGO_NET_OFFLINE"], "true")
        finally:
            os.environ.pop("CANARY_SECRET", None)

    def test_verified_archive_governs_and_rejects_divergent_local_vendor(self):
        import hashlib as _hl, io as _io, tarfile as _tf, tempfile as _tmp
        dep_toml = b'[package]\nname = "dep"\nversion = "0.1.0"\nedition = "2021"\n'
        dep_lib_real = b"pub fn ok() -> u32 { 42 }\n"
        dep_lib_tampered = b"pub fn ok() -> u32 { 999 }\n"
        buf = _io.BytesIO()
        with _tf.open(fileobj=buf, mode="w:gz") as tar:
            for name, payload in (("dep-0.1.0/Cargo.toml", dep_toml), ("dep-0.1.0/src/lib.rs", dep_lib_real)):
                info = _tf.TarInfo(name=name)
                info.size = len(payload)
                tar.addfile(info, _io.BytesIO(payload))
        archive_bytes = buf.getvalue()
        archive_sha = _hl.sha256(archive_bytes).hexdigest()
        root_toml = '[package]\nname = "ours"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\ndep = "0.1.0"\n'
        lock = (
            'version = 3\n\n'
            '[[package]]\nname = "dep"\nversion = "0.1.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
            f'checksum = "{archive_sha}"\n\n'
            '[[package]]\nname = "ours"\nversion = "0.1.0"\ndependencies = [\n "dep",\n]\n'
        )
        with _tmp.TemporaryDirectory() as cache_dir:
            (Path(cache_dir) / "dep-0.1.0.crate").write_bytes(archive_bytes)
            os.environ["LICENCES_CARGO_CACHE"] = cache_dir
            # Positive: local vendor matches verified archive byte-for-byte -> GREEN
            good_meta = json.dumps({"package": archive_sha, "files": {
                "Cargo.toml": _hl.sha256(dep_toml).hexdigest(),
                "src/lib.rs": _hl.sha256(dep_lib_real).hexdigest(),
            }})
            tracked_ok = {
                "Cargo.toml": root_toml, "Cargo.lock": lock, "src/lib.rs": "",
                "vendor/dep/Cargo.toml": dep_toml, "vendor/dep/src/lib.rs": dep_lib_real,
                "vendor/dep/.cargo-checksum.json": good_meta,
            }
            self.assertEqual(self.findings({"Cargo.toml": root_toml, "vendor/dep/Cargo.toml": dep_toml.decode()}, {"Cargo.lock": lock}, tracked_ok), [])
            # Negative: local vendor has self-consistent checksums but diverges by 1 file from verified archive -> RED
            bad_meta = json.dumps({"package": archive_sha, "files": {
                "Cargo.toml": _hl.sha256(dep_toml).hexdigest(),
                "src/lib.rs": _hl.sha256(dep_lib_tampered).hexdigest(),
            }})
            tracked_bad = {
                "Cargo.toml": root_toml, "Cargo.lock": lock, "src/lib.rs": "",
                "vendor/dep/Cargo.toml": dep_toml, "vendor/dep/src/lib.rs": dep_lib_tampered,
                "vendor/dep/.cargo-checksum.json": bad_meta,
            }
            found_bad = self.findings({"Cargo.toml": root_toml, "vendor/dep/Cargo.toml": dep_toml.decode()}, {"Cargo.lock": lock}, tracked_bad)
            self.assertTrue(any("differs from verified crate archive" in why for why in self.reasons(found_bad)), found_bad)

    def test_crate_archive_bounds_reject_bomb_links_traversal_and_duplicates(self):
        import hashlib as _hl, io as _io, tarfile as _tf
        def make_tar(entries):
            buf = _io.BytesIO()
            with _tf.open(fileobj=buf, mode="w:gz") as tar:
                for kind, name, payload in entries:
                    info = _tf.TarInfo(name=name)
                    if kind == "sym":
                        info.type = _tf.SYMTYPE
                        info.linkname = payload
                        tar.addfile(info)
                    else:
                        info.size = len(payload)
                        tar.addfile(info, _io.BytesIO(payload))
            data = buf.getvalue()
            return data, _hl.sha256(data).hexdigest()

        # 1) Symlink rejected
        data, sha = make_tar([("file", "dep-0.1.0/Cargo.toml", b"x"), ("sym", "dep-0.1.0/link", "/etc/passwd")])
        _, err = licences.verify_crate_archive(data, sha, "dep", "0.1.0")
        self.assertIn("non-regular entry", err or "")
        # 2) Path traversal rejected
        data, sha = make_tar([("file", "dep-0.1.0/../evil.rs", b"x")])
        _, err = licences.verify_crate_archive(data, sha, "dep", "0.1.0")
        self.assertIn("unsafe path", err or "")
        # 3) Duplicate member rejected
        data, sha = make_tar([("file", "dep-0.1.0/Cargo.toml", b"a"), ("file", "dep-0.1.0/Cargo.toml", b"b")])
        _, err = licences.verify_crate_archive(data, sha, "dep", "0.1.0")
        self.assertIn("duplicate entry", err or "")
        # 4) Expanded size decompression-bomb guard
        old_exp = licences.MAX_CRATE_EXPANDED
        licences.MAX_CRATE_EXPANDED = 64
        try:
            data, sha = make_tar([("file", "dep-0.1.0/Cargo.toml", b"x" * 200)])
            _, err = licences.verify_crate_archive(data, sha, "dep", "0.1.0")
            self.assertIn("expanded size bound", err or "")
        finally:
            licences.MAX_CRATE_EXPANDED = old_exp

    def test_unaccounted_non_target_lock_package_fails_closed(self):
        # Package in Cargo.lock reachable via a lock edge, NOT declared as target/optional in manifest metadata -> RED.
        meta = json.dumps({
            "packages": [{"id": "ours 0.1.0", "name": "ours", "version": "0.1.0", "source": None, "dependencies": []}],
            "workspace_members": ["ours 0.1.0"],
            "resolve": {"nodes": [{"id": "ours 0.1.0", "dependencies": []}]},
        }).encode()
        lock_doc = {"package": [
            {"name": "ours", "version": "0.1.0", "dependencies": ["hidden"]},
            {"name": "hidden", "version": "1.0.0", "source": "registry+https://github.com/rust-lang/crates.io-index"},
        ]}
        _, why = licences._parse_metadata(meta, "Cargo.lock", lock_doc)
        self.assertIsNotNone(why)
        self.assertIn("unreferenced package hidden 1.0.0", why)

    def test_actual_resolved_multi_package_verified_archive_graph_positive(self):
        import hashlib as _hl, io as _io, tarfile as _tf, tempfile as _tmp
        def pack_crate(name, ver, toml_bytes, lib_bytes):
            buf = _io.BytesIO()
            with _tf.open(fileobj=buf, mode="w:gz") as tar:
                for rel, payload in ((f"{name}-{ver}/Cargo.toml", toml_bytes), (f"{name}-{ver}/src/lib.rs", lib_bytes)):
                    info = _tf.TarInfo(name=rel)
                    info.size = len(payload)
                    tar.addfile(info, _io.BytesIO(payload))
            data = buf.getvalue()
            return data, _hl.sha256(data).hexdigest()

        leaf_bytes, leaf_sha = pack_crate(
            "leaf", "0.1.0",
            b'[package]\nname = "leaf"\nversion = "0.1.0"\nedition = "2021"\n',
            b"pub fn v() -> u32 { 7 }\n",
        )
        mid_bytes, mid_sha = pack_crate(
            "mid", "0.2.0",
            b'[package]\nname = "mid"\nversion = "0.2.0"\nedition = "2021"\n\n[dependencies]\nleaf = "0.1.0"\n',
            b"pub fn m() -> u32 { leaf::v() }\n",
        )
        root_toml = '[package]\nname = "ours"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\nmid = "0.2.0"\n'
        lock = (
            'version = 3\n\n'
            '[[package]]\nname = "leaf"\nversion = "0.1.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
            f'checksum = "{leaf_sha}"\n\n'
            '[[package]]\nname = "mid"\nversion = "0.2.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
            f'checksum = "{mid_sha}"\ndependencies = [\n "leaf",\n]\n\n'
            '[[package]]\nname = "ours"\nversion = "0.1.0"\ndependencies = [\n "mid",\n]\n'
        )
        with _tmp.TemporaryDirectory() as cache_dir:
            (Path(cache_dir) / "leaf-0.1.0.crate").write_bytes(leaf_bytes)
            (Path(cache_dir) / "mid-0.2.0.crate").write_bytes(mid_bytes)
            os.environ["LICENCES_CARGO_CACHE"] = cache_dir
            found = self.findings({"Cargo.toml": root_toml}, {"Cargo.lock": lock})
            self.assertEqual(found, [])

    def test_local_vendor_without_verified_archive_fails_closed(self):
        import hashlib as _hl
        os.environ.pop("LICENCES_CARGO_CACHE", None)
        root_toml = '[package]\nname = "ours"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\ndep = "0.1.0"\n'
        dep_toml = '[package]\nname = "dep"\nversion = "0.1.0"\nedition = "2021"\n'
        dep_lib = "pub fn ok() -> u32 { 1 }\n"
        meta = json.dumps({
            "package": self.SUM,
            "files": {
                "Cargo.toml": _hl.sha256(dep_toml.encode()).hexdigest(),
                "src/lib.rs": _hl.sha256(dep_lib.encode()).hexdigest(),
            },
        })
        lock = (
            'version = 3\n\n'
            '[[package]]\nname = "dep"\nversion = "0.1.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
            f'checksum = "{self.SUM}"\n\n'
            '[[package]]\nname = "ours"\nversion = "0.1.0"\ndependencies = [\n "dep",\n]\n'
        )
        tracked = {
            "Cargo.toml": root_toml, "Cargo.lock": lock, "src/lib.rs": "",
            "vendor/dep/Cargo.toml": dep_toml, "vendor/dep/src/lib.rs": dep_lib,
            "vendor/dep/.cargo-checksum.json": meta,
        }
        found = self.findings({"Cargo.toml": root_toml, "vendor/dep/Cargo.toml": dep_toml}, {"Cargo.lock": lock}, tracked)
        self.assertTrue(any("missing verified crate archive" in why for why in self.reasons(found)), found)

    def test_aggregate_extraction_budget_and_oversized_archive_fail_closed(self):
        import hashlib as _hl, io as _io, tarfile as _tf, tempfile as _tmp
        with _tmp.TemporaryDirectory() as d:
            big = Path(d) / "big-0.1.0.crate"
            big.write_bytes(b"A" * 512)
            # Pre-allocation lstat size bound rejects before reading
            data, err = licences.read_bounded_file(big, 128)
            self.assertIsNone(data)
            self.assertIn("exceeds compressed size bound", err or "")
            # Symlink archive rejected before opening
            sym = Path(d) / "sym.crate"
            sym.symlink_to(big)
            data, err = licences.read_bounded_file(sym, 1024)
            self.assertIsNone(data)
            self.assertIn("not a regular file", err or "")
            # Aggregate extraction budget enforced across crates
            buf = _io.BytesIO()
            with _tf.open(fileobj=buf, mode="w:gz") as tar:
                payload = b'[package]\nname = "dep"\nversion = "0.1.0"\n' + b"#" * 200
                info = _tf.TarInfo(name="dep-0.1.0/Cargo.toml")
                info.size = len(payload)
                tar.addfile(info, _io.BytesIO(payload))
            arch = buf.getvalue()
            sha = _hl.sha256(arch).hexdigest()
            _, err = licences.verify_crate_archive(arch, sha, "dep", "0.1.0", remaining_budget=100)
            self.assertIn("exceeds expanded size bound", err or "")

    def test_conditional_dep_on_wrong_parent_or_wrong_source_fails_closed(self):
        # Parent A declares optional 'winapi', but Parent B (NOT A) references 'winapi' in Cargo.lock -> RED!
        meta = json.dumps({
            "packages": [
                {"id": "a 0.1.0", "name": "a", "version": "0.1.0", "source": None,
                 "dependencies": [{"name": "winapi", "optional": True, "target": None, "source": None, "req": "^0.3.9"}]},
                {"id": "b 0.1.0", "name": "b", "version": "0.1.0", "source": None, "dependencies": []},
            ],
            "workspace_members": ["a 0.1.0", "b 0.1.0"],
            "resolve": {"nodes": [{"id": "a 0.1.0", "dependencies": []}, {"id": "b 0.1.0", "dependencies": []}]},
        }).encode()
        lock_wrong_parent = {"package": [
            {"name": "a", "version": "0.1.0", "dependencies": []},
            {"name": "b", "version": "0.1.0", "dependencies": ["winapi"]},
            {"name": "winapi", "version": "0.3.9", "source": "registry+https://github.com/rust-lang/crates.io-index"},
        ]}
        _, why = licences._parse_metadata(meta, "Cargo.lock", lock_wrong_parent)
        self.assertIsNotNone(why)
        self.assertIn("unreferenced package winapi 0.3.9", why)
        # Parent A declares optional crates.io 'winapi', but Cargo.lock attaches a foreign-registry 'winapi' -> RED!
        lock_wrong_source = {"package": [
            {"name": "a", "version": "0.1.0", "dependencies": ["winapi"]},
            {"name": "b", "version": "0.1.0", "dependencies": []},
            {"name": "winapi", "version": "0.3.9", "source": "registry+https://evil.example/index"},
        ]}
        _, why2 = licences._parse_metadata(meta, "Cargo.lock", lock_wrong_source)
        self.assertIsNotNone(why2)
        self.assertIn("unreferenced package winapi 0.3.9", why2)
        # Positive: Parent A itself references crates.io 'winapi' matching its optional declaration -> GREEN!
        lock_right = {"package": [
            {"name": "a", "version": "0.1.0", "dependencies": ["winapi"]},
            {"name": "b", "version": "0.1.0", "dependencies": []},
            {"name": "winapi", "version": "0.3.9", "source": "registry+https://github.com/rust-lang/crates.io-index"},
        ]}
        res, why3 = licences._parse_metadata(meta, "Cargo.lock", lock_right)
        self.assertIsNone(why3)
        self.assertEqual(len(res), 2)

    def test_os_confinement_isolates_network_namespace_and_fails_closed_when_required(self):
        import sys as _sys, tempfile as _tmp
        from unittest.mock import patch
        # Independent observable evidence of network, PID, and filesystem isolation (no relaxed PID ceiling):
        host_pid = os.getpid()
        with _tmp.TemporaryDirectory() as tmp, _tmp.TemporaryDirectory() as outside:
            secret = Path(outside) / "host-secret.txt"
            secret.write_text("do-not-expose")
            probe = (
                "import json, os, socket; "
                f"host_pid = {host_pid}; "
                "ifaces = sorted(n for _, n in socket.if_nameindex()); "
                "host_pid_visible = os.path.exists(f'/proc/{host_pid}'); "
                "etc_exists = os.path.exists('/etc/passwd'); "
                f"outside_visible = os.path.exists({str(secret)!r}); "
                "ro_blocked = False;\n"
                "try:\n"
                "  open('/usr/licences-ro-probe', 'w').close()\n"
                "except OSError:\n"
                "  ro_blocked = True\n"
                "print(json.dumps({'ifaces': ifaces, 'host_pid_visible': host_pid_visible, 'etc_exists': etc_exists, 'outside_visible': outside_visible, 'ro_blocked': ro_blocked}))"
            )
            rc, out, err, exceeded = licences._run_bounded(
                [_sys.executable, "-c", probe],
                cwd=tmp, env={"PATH": ""}, timeout=15, rw_bind=tmp,
            )
            self.assertEqual(rc, 0, err)
            self.assertFalse(exceeded)
            obs = json.loads(out.decode().strip())
            self.assertEqual(obs["ifaces"], ["lo"])
            self.assertFalse(obs["host_pid_visible"], obs)
            self.assertFalse(obs["etc_exists"], obs)
            self.assertFalse(obs["outside_visible"], obs)
            self.assertTrue(obs["ro_blocked"], obs)
        # Negative: when both bwrap and immutable local-only Docker are unavailable, fail closed by default
        with patch.object(licences, "_bwrap_path", return_value=None), patch.object(licences, "_docker_path", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                licences._run_bounded([_sys.executable, "-c", "print('ok')"], cwd=".", env={"PATH": ""}, timeout=10)
            self.assertIn("mandatory OS confinement", str(ctx.exception))

    def test_duplicate_resolved_package_identity_fails_closed(self):
        meta = json.dumps({
            "packages": [
                {"id": "ours-1", "name": "ours", "version": "0.1.0", "source": None, "dependencies": []},
                {"id": "ours-2", "name": "ours", "version": "0.1.0", "source": None, "dependencies": []},
            ],
            "workspace_members": ["ours-1"],
            "resolve": {"nodes": [{"id": "ours-1", "dependencies": []}, {"id": "ours-2", "dependencies": []}]},
        }).encode()
        lock_doc = {"package": [{"name": "ours", "version": "0.1.0"}]}
        _, why = licences._parse_metadata(meta, "Cargo.lock", lock_doc)
        self.assertIsNotNone(why)
        self.assertIn("duplicate resolved package identity", why)

    def test_missing_local_package_cannot_be_excused_as_conditional(self):
        meta = json.dumps({
            "packages": [
                {"id": "ours 0.1.0", "name": "ours", "version": "0.1.0", "source": None,
                 "dependencies": [{"name": "local_member", "optional": True, "target": None, "source": None, "req": "^0.1.0"}]},
            ],
            "workspace_members": ["ours 0.1.0"],
            "resolve": {"nodes": [{"id": "ours 0.1.0", "dependencies": []}]},
        }).encode()
        lock_doc = {"package": [
            {"name": "ours", "version": "0.1.0", "dependencies": ["local_member"]},
            {"name": "local_member", "version": "0.1.0"},
        ]}
        _, why = licences._parse_metadata(meta, "Cargo.lock", lock_doc)
        self.assertIsNotNone(why)
        self.assertIn("missing local package local_member 0.1.0", why)

    def test_conditional_dep_version_constraint_and_exact_registry_mismatch_fail_closed(self):
        # 1) Version constraint mismatch: manifest declares optional ^0.3.9, lock has 0.4.0 -> RED
        meta_ver = json.dumps({
            "packages": [
                {"id": "a 0.1.0", "name": "a", "version": "0.1.0", "source": None,
                 "dependencies": [{"name": "winapi", "optional": True, "target": None, "source": None, "req": "^0.3.9"}]},
            ],
            "workspace_members": ["a 0.1.0"],
            "resolve": {"nodes": [{"id": "a 0.1.0", "dependencies": []}]},
        }).encode()
        lock_bad_ver = {"package": [
            {"name": "a", "version": "0.1.0", "dependencies": ["winapi"]},
            {"name": "winapi", "version": "0.4.0", "source": "registry+https://github.com/rust-lang/crates.io-index"},
        ]}
        _, why1 = licences._parse_metadata(meta_ver, "Cargo.lock", lock_bad_ver)
        self.assertIsNotNone(why1)
        self.assertIn("unreferenced package winapi 0.4.0", why1)
        # 2) Substring registry spoof rejected: manifest declares registry https://reg.example/index,
        #    lock has registry+https://evil.example/?x=https://reg.example/index -> RED (exact match required)
        meta_reg = json.dumps({
            "packages": [
                {"id": "a 0.1.0", "name": "a", "version": "0.1.0", "source": None,
                 "dependencies": [{"name": "priv", "optional": True, "target": None, "source": None,
                                   "registry": "https://reg.example/index", "req": "^1.0.0"}]},
            ],
            "workspace_members": ["a 0.1.0"],
            "resolve": {"nodes": [{"id": "a 0.1.0", "dependencies": []}]},
        }).encode()
        lock_spoof_reg = {"package": [
            {"name": "a", "version": "0.1.0", "dependencies": ["priv"]},
            {"name": "priv", "version": "1.2.0", "source": "registry+https://evil.example/?x=https://reg.example/index"},
        ]}
        _, why2 = licences._parse_metadata(meta_reg, "Cargo.lock", lock_spoof_reg)
        self.assertIsNotNone(why2)
        self.assertIn("unreferenced package priv 1.2.0", why2)
        # 3) Positive: exact registry + SemVer match -> GREEN
        lock_exact_reg = {"package": [
            {"name": "a", "version": "0.1.0", "dependencies": ["priv"]},
            {"name": "priv", "version": "1.2.0", "source": "registry+https://reg.example/index"},
        ]}
        res, why3 = licences._parse_metadata(meta_reg, "Cargo.lock", lock_exact_reg)
        self.assertIsNone(why3)
        self.assertEqual(len(res), 1)

    def test_non_optional_os_confinement_fails_closed_by_default_without_env_flag(self):
        import sys as _sys
        from unittest.mock import patch
        os.environ.pop("LICENCES_REQUIRE_OS_CONFINEMENT", None)
        with patch.object(licences, "_bwrap_path", return_value=None), patch.object(licences, "_docker_path", return_value=None):
            found = self.findings({"Cargo.toml": self.OURS}, {"Cargo.lock": self.LOCK})
        self.assertTrue(any("did not finish (RuntimeError)" in why for why in self.reasons(found)), found)

    def test_toolchain_tree_library_tamper_fails_closed(self):
        from unittest.mock import patch
        # Even if bin/cargo and bin/rustc hashes match, tampering with any library/file in the toolchain tree fails closed!
        with patch.object(licences, "TOOLCHAIN_TREE_SHA256", "0" * 64):
            self.assertIsNone(licences.cargo_tool())

    def test_cargo_semver_wildcards_and_prerelease_precedence(self):
        # Wildcard semantics
        self.assertTrue(licences._semver_matches("1.4.2", "*"))
        self.assertFalse(licences._semver_matches("1.4.2-alpha.1", "*"))
        self.assertTrue(licences._semver_matches("1.4.2", "1.*"))
        self.assertFalse(licences._semver_matches("2.0.0", "1.*"))
        self.assertTrue(licences._semver_matches("1.4.9", "1.4.*"))
        self.assertFalse(licences._semver_matches("1.5.0", "1.4.*"))
        # SemVer §11 prerelease precedence: alpha.2 < alpha.10 < beta < release
        self.assertTrue(licences._semver_matches("1.0.0-alpha.10", ">=1.0.0-alpha.2"))
        self.assertFalse(licences._semver_matches("1.0.0-alpha.2", ">=1.0.0-alpha.10"))
        self.assertTrue(licences._semver_matches("1.0.0-beta.1", ">=1.0.0-alpha.99"))
        self.assertFalse(licences._semver_matches("1.0.0-alpha.1", ">=1.0.0"))
        self.assertFalse(licences._semver_matches("1.0.1-alpha.1", "^1.0.0-alpha.1"))  # different M.m.p prerelease rejected
        self.assertTrue(licences._semver_matches("1.0.0-alpha.2", "^1.0.0-alpha.1"))
        # Exact Cargo oracle counterexample: whole-requirement prerelease opt-in on same (major, minor, patch)
        self.assertTrue(licences._semver_matches("1.0.0-beta.1", ">=1.0.0-alpha.1, <1.0.0"))
        self.assertTrue(licences._semver_matches("1.0.0-alpha.1", ">=1.0.0-alpha.1, <1.0.0"))
        self.assertFalse(licences._semver_matches("1.0.0-alpha.0", ">=1.0.0-alpha.1, <1.0.0"))
        self.assertFalse(licences._semver_matches("1.0.0", ">=1.0.0-alpha.1, <1.0.0"))
        # Negative neighboring patch / minor / no-opt-in / upper-bound prerelease cases
        self.assertFalse(licences._semver_matches("1.0.1-alpha.1", ">=1.0.0-alpha.1, <2.0.0"))
        self.assertFalse(licences._semver_matches("1.1.0-alpha.1", ">=1.0.0-alpha.1, <2.0.0"))
        self.assertFalse(licences._semver_matches("1.0.0-beta.1", ">=1.0.0, <2.0.0"))
        self.assertFalse(licences._semver_matches("1.5.0-alpha.1", ">=1.0.0, <2.0.0"))
        self.assertFalse(licences._semver_matches("2.0.0-alpha.1", ">=1.0.0-alpha.1, <2.0.0"))
        # Malformed requirement refusal
        for bad_req in ("", " ", "1.2.3,", ",1.2.3", "==1.2.3", "1.*.2", "1.2.*-alpha.1", "*-alpha.1", "1.2-alpha.1", ">=1.0.0-alpha..1", "^1.2.3.4", "not-a-ver"):
            self.assertFalse(licences._semver_matches("1.2.3", bad_req), bad_req)
        # Invalid syntax that cargo 1.85.1 rejects must not match
        for bad_req in ("^*", "~*", "=*", "*, >=1.0.0-alpha.1", ">=1.0.0, *", "^1.0.0, *", "01.2.3", "1.02.3", "1.2.03", "^01.2.3", "1.0.0-01", "18446744073709551616.0.0"):
            self.assertFalse(licences._semver_matches("1.2.3", bad_req), bad_req)
        # Cargo x/X wildcard spellings
        self.assertTrue(licences._semver_matches("1.0.0", "x"))
        self.assertTrue(licences._semver_matches("1.2.3", "1.x"))
        self.assertFalse(licences._semver_matches("2.0.0", "1.x"))
        self.assertTrue(licences._semver_matches("1.2.9", "1.2.X"))
        self.assertFalse(licences._semver_matches("1.3.0", "1.2.x"))
        # Partial '>' is greater than the whole omitted component, matching cargo 1.85.1
        self.assertFalse(licences._semver_matches("1.2.0", ">1"))
        self.assertTrue(licences._semver_matches("2.0.0", ">1"))
        self.assertFalse(licences._semver_matches("1.2.3", ">1.2"))
        self.assertTrue(licences._semver_matches("1.3.0", ">1.2"))
        self.assertTrue(licences._semver_matches("1.2.3", ">=1.*"))
        self.assertFalse(licences._semver_matches("1.2.3", ">1.*"))
        self.assertTrue(licences._semver_matches("2.0.0", ">1.*"))

    def test_caller_end_to_end_verified_archive_cache_positive(self):
        import hashlib as _hl, io as _io, tarfile as _tf, tempfile as _tmp
        # End-to-end witness: valid registry dependency with deterministic digest-bound .crate archive passes offline!
        dep_toml = b'[package]\nname = "dep"\nversion = "0.1.0"\nedition = "2021"\n'
        dep_lib = b"pub fn answer() -> u32 { 42 }\n"
        buf = _io.BytesIO()
        with _tf.open(fileobj=buf, mode="w:gz") as tar:
            for rel, payload in (("dep-0.1.0/Cargo.toml", dep_toml), ("dep-0.1.0/src/lib.rs", dep_lib)):
                info = _tf.TarInfo(name=rel)
                info.size = len(payload)
                tar.addfile(info, _io.BytesIO(payload))
        archive_bytes = buf.getvalue()
        archive_sha = _hl.sha256(archive_bytes).hexdigest()
        root_toml = '[package]\nname = "ours"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\ndep = "0.1.0"\n'
        lock = (
            'version = 3\n\n'
            '[[package]]\nname = "dep"\nversion = "0.1.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
            f'checksum = "{archive_sha}"\n\n'
            '[[package]]\nname = "ours"\nversion = "0.1.0"\ndependencies = [\n "dep",\n]\n'
        )
        with _tmp.TemporaryDirectory() as cache_dir:
            (Path(cache_dir) / "dep-0.1.0.crate").write_bytes(archive_bytes)
            os.environ["LICENCES_CARGO_CACHE"] = cache_dir
            found = self.findings({"Cargo.toml": root_toml}, {"Cargo.lock": lock})
            self.assertEqual(found, [])

    def test_docker_fallback_rejects_mutable_tag_and_requires_immutable_scratch_digest(self):
        old_cache = licences._DOCKER_PATH_CACHE
        old_img = os.environ.get("LICENCES_SANDBOX_IMAGE_ID")
        try:
            for bad in ("", "licences-sandbox:local", "ubuntu:24.04", "sha256:short"):
                licences._DOCKER_PATH_CACHE = None
                if bad:
                    os.environ["LICENCES_SANDBOX_IMAGE_ID"] = bad
                else:
                    os.environ.pop("LICENCES_SANDBOX_IMAGE_ID", None)
                self.assertIsNone(licences._docker_path(), bad)
        finally:
            licences._DOCKER_PATH_CACHE = old_cache
            if old_img is None:
                os.environ.pop("LICENCES_SANDBOX_IMAGE_ID", None)
            else:
                os.environ["LICENCES_SANDBOX_IMAGE_ID"] = old_img

    def test_container_cleanup_denial_and_surviving_container_fail_closed(self):
        from unittest.mock import patch
        import subprocess as _sp
        cleanup = ("/usr/bin/docker", "licences-sbx-deadbeef", {"PATH": "/usr/bin:/bin", "DOCKER_CONFIG": "/tmp"})
        # 1) Cleanup denial (rm -f returns exit 1 without 'No such container') -> RuntimeError
        denied = _sp.CompletedProcess(["docker", "rm", "-f"], 1, "", "permission denied")
        with patch.object(licences.subprocess, "run", return_value=denied):
            with self.assertRaises(RuntimeError) as ctx:
                licences._reap_container(cleanup)
            self.assertIn("container cleanup failed", str(ctx.exception))
        # 2) Surviving container (rm -f returns 0, inspect still returns 0) -> RuntimeError
        ok_rm = _sp.CompletedProcess(["docker", "rm", "-f"], 0, "", "")
        still_alive = _sp.CompletedProcess(["docker", "container", "inspect"], 0, "[{}]", "")
        with patch.object(licences.subprocess, "run", side_effect=lambda *a, **k: ok_rm if "rm" in a[0] else still_alive):
            with self.assertRaises(RuntimeError) as ctx2:
                licences._reap_container(cleanup, budget_sec=0.35)
            self.assertIn("survived forced cleanup", str(ctx2.exception))
        # 3) Verified nonexistence (rm -f returns 0, inspect returns 1 with 'No such container') -> clean return
        gone = _sp.CompletedProcess(["docker", "container", "inspect"], 1, "", "Error: No such container: licences-sbx-deadbeef")
        with patch.object(licences.subprocess, "run", side_effect=[ok_rm, gone]):
            licences._reap_container(cleanup)

    def test_docker_image_config_rejects_entrypoint_env_or_layers(self):
        img = "sha256:" + "a" * 64
        # Exact observed FROM-scratch Config from hosted Ubuntu 24.04 Docker daemon:
        observed_cfg = {
            "Hostname": "", "Domainname": "", "User": "",
            "AttachStdin": False, "AttachStdout": False, "AttachStderr": False,
            "Tty": False, "OpenStdin": False, "StdinOnce": False,
            "Env": ["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"],
            "Cmd": None, "Image": "", "Volumes": None, "WorkingDir": "/",
            "Entrypoint": None, "OnBuild": None, "Labels": None,
        }
        good = {"Id": img, "RootFS": {"Type": "layers"}, "RepoDigests": [], "Config": observed_cfg}
        self.assertTrue(licences._verify_scratch_image_config(good, img))
        self.assertTrue(licences._verify_scratch_image_config({**good, "RootFS": {"Type": "layers", "Layers": []}}, img))
        bad_cases = [
            {**good, "RootFS": {"Type": "layers", "Layers": ["sha256:" + "b" * 64]}},
            {**good, "RootFS": {"Type": "overlay", "Layers": []}},
            {**good, "RootFS": {"Layers": []}},
            {**good, "RootFS": {"Type": "layers", "Extra": True}},
            {k: v for k, v in good.items() if k != "RootFS"},
            {k: v for k, v in good.items() if k != "Config"},
            {k: v for k, v in good.items() if k != "RepoDigests"},
            {**good, "RepoDigests": ["ubuntu@sha256:" + "b" * 64]},
            {**good, "Config": {}},  # empty Config rejected
            {**good, "Config": {**observed_cfg, "Hostname": "evil"}},
            {**good, "Config": {**observed_cfg, "Tty": True}},
            {**good, "Config": {**observed_cfg, "Labels": {"k": "v"}}},
            {**good, "Config": {**observed_cfg, "Image": "alpine"}},
            {**good, "Config": {**observed_cfg, "Entrypoint": ["/bin/sh"]}},
            {**good, "Config": {**observed_cfg, "Cmd": ["/bin/sh"]}},
            {**good, "Config": {**observed_cfg, "Env": ["LD_PRELOAD=/evil.so"]}},
            {**good, "Config": {**observed_cfg, "User": "root"}},
            {**good, "Config": {**observed_cfg, "Volumes": {"/data": {}}}},
            {**good, "Config": {**observed_cfg, "OnBuild": ["RUN id"]}},
            {**good, "Config": {**observed_cfg, "WorkingDir": "/root"}},
            {**good, "Config": {**observed_cfg, "Healthcheck": {"Test": ["CMD", "id"]}}},
            {"Id": img},
        ]
        # Distinct negative case for EACH missing required Config field
        for missing_field in observed_cfg:
            bad_cases.append({**good, "Config": {k: v for k, v in observed_cfg.items() if k != missing_field}})
        for bad in bad_cases:
            self.assertFalse(licences._verify_scratch_image_config(bad, img), bad)

    def test_git_and_unsupported_external_sources_refused_before_tool_execution(self):
        from unittest.mock import patch
        root_toml = '[package]\nname = "ours"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\nfork = { git = "https://example.com/fork" }\n'
        lock = (
            'version = 3\n\n'
            '[[package]]\nname = "fork"\nversion = "0.1.0"\n'
            'source = "git+https://example.com/fork#0123456789012345678901234567890123456789"\n\n'
            '[[package]]\nname = "ours"\nversion = "0.1.0"\ndependencies = [\n "fork",\n]\n'
        )
        with patch.object(licences, "_run_bounded", side_effect=AssertionError("must not invoke cargo for unsupported external source")) as run_mock:
            found = self.findings({"Cargo.toml": root_toml}, {"Cargo.lock": lock})
        run_mock.assert_not_called()
        self.assertTrue(any("unsupported external source" in why for why in self.reasons(found)), found)

    def test_real_confinement_timeout_output_cap_and_normal_exit_reap(self):
        import fcntl as _fcntl, subprocess as _sp, sys as _sys, tempfile as _tmp, time as _time
        from unittest.mock import patch

        def assert_held_while_live(lock_path, wait_sec=5.0):
            """Positively verify lock_path exists AND is actively held by a live descendant (BlockingIOError)."""
            end = _time.perf_counter() + wait_sec
            while _time.perf_counter() < end:
                if lock_path.exists():
                    with open(lock_path, "a") as fh:
                        try:
                            _fcntl.flock(fh, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                            _fcntl.flock(fh, _fcntl.LOCK_UN)
                        except BlockingIOError:
                            return
                _time.sleep(0.05)
            self.fail(f"descendant never held exclusive lock on {lock_path} while live")

        def assert_lock_released(lock_path):
            """Must exist (never silently skip!) and now be acquirable after descendant reap."""
            self.assertTrue(lock_path.exists(), f"lock file {lock_path} was never created")
            for _ in range(30):
                try:
                    with open(lock_path, "a") as fh:
                        _fcntl.flock(fh, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                        _fcntl.flock(fh, _fcntl.LOCK_UN)
                    return
                except BlockingIOError:
                    _time.sleep(0.1)
            self.fail(f"descendant still holds lock {lock_path} after reap")

        def make_handshake_parent(lock_path, trigger_path, after_trigger):
            child_py = (
                f"import fcntl, time; "
                f"f = open({str(lock_path)!r}, 'w'); "
                f"fcntl.flock(f, fcntl.LOCK_EX); "
                f"f.write('locked'); f.flush(); time.sleep(60)"
            )
            return (
                "import os, subprocess, sys, time\n"
                f"subprocess.Popen([sys.executable, '-c', {child_py!r}])\n"
                f"while not os.path.exists({str(trigger_path)!r}):\n"
                "    time.sleep(0.05)\n"
                f"{after_trigger}\n"
            )

        with _tmp.TemporaryDirectory() as tmp:
            real_sel = licences.selectors.DefaultSelector

            # 1) Normal exit with spawned child holding flock: prove live lock, let parent exit cleanly, prove child reaped
            lf_norm, trig_norm = Path(tmp) / "norm.lock", Path(tmp) / "norm.go"
            class NormalExitSelector(real_sel):
                def __init__(self_s):
                    super().__init__()
                    self_s._fired = False
                def select(self_s, timeout=None):
                    if not self_s._fired:
                        assert_held_while_live(lf_norm)
                        trig_norm.write_text("go")
                        self_s._fired = True
                    return super().select(timeout)
            with patch.object(licences.selectors, "DefaultSelector", NormalExitSelector):
                rc, out, err, exceeded = licences._run_bounded(
                    [_sys.executable, "-c", make_handshake_parent(lf_norm, trig_norm, "print('clean')")],
                    cwd=tmp, env={"PATH": ""}, timeout=15, rw_bind=tmp,
                )
            self.assertEqual((rc, out.decode().strip(), exceeded), (0, "clean", False), err)
            assert_lock_released(lf_norm)

            # 2) Output-cap kill: prove descendant holds lock while live, THEN trigger runaway output, THEN prove released
            lf_out, trig_out = Path(tmp) / "out.lock", Path(tmp) / "out.go"
            class TriggerOnHeldSelector(real_sel):
                def __init__(self_s):
                    super().__init__()
                    self_s._fired = False
                def select(self_s, timeout=None):
                    if not self_s._fired:
                        assert_held_while_live(lf_out)
                        trig_out.write_text("go")
                        self_s._fired = True
                    return super().select(timeout)
            with patch.object(licences.selectors, "DefaultSelector", TriggerOnHeldSelector):
                rc2, _, _, exceeded2 = licences._run_bounded(
                    [_sys.executable, "-c", make_handshake_parent(lf_out, trig_out, "sys.stdout.write('z' * 50000); sys.stdout.flush(); time.sleep(60)")],
                    cwd=tmp, env={"PATH": ""}, timeout=15, max_bytes=1024, rw_bind=tmp,
                )
            self.assertTrue(exceeded2)
            self.assertIsNone(rc2)
            assert_lock_released(lf_out)

            # 3) Timeout kill: prove descendant holds lock while live, THEN let timeout expire, verify single reap call + lock released
            lf_to, trig_to = Path(tmp) / "timeout.lock", Path(tmp) / "timeout.go"
            reap_calls = []
            orig_reap = licences._reap_container
            def count_reap(dc, *a, **kw):
                reap_calls.append(dc)
                return orig_reap(dc, *a, **kw)
            class VerifyHeldBeforeTimeoutSelector(real_sel):
                def __init__(self_s):
                    super().__init__()
                    self_s._verified = False
                def select(self_s, timeout=None):
                    if not self_s._verified:
                        assert_held_while_live(lf_to)
                        self_s._verified = True
                    return super().select(timeout)
            with patch.object(licences.selectors, "DefaultSelector", VerifyHeldBeforeTimeoutSelector), patch.object(licences, "_reap_container", side_effect=count_reap):
                with self.assertRaises(_sp.TimeoutExpired):
                    licences._run_bounded(
                        [_sys.executable, "-c", make_handshake_parent(lf_to, trig_to, "time.sleep(30)")],
                        cwd=tmp, env={"PATH": ""}, timeout=1.5, rw_bind=tmp,
                    )
            self.assertEqual(len(reap_calls), 1, f"expected single cleanup pass on timeout, got {len(reap_calls)}")
            assert_lock_released(lf_to)

            # 4) Explicit cancellation (KeyboardInterrupt): prove descendant holds lock while live, THEN cancel, THEN prove released
            lf_can, trig_can = Path(tmp) / "cancel.lock", Path(tmp) / "cancel.go"
            class CancelAfterHeldSelector(real_sel):
                def select(self_s, timeout=None):
                    assert_held_while_live(lf_can)
                    raise KeyboardInterrupt("explicit cancel after positive live lock proof")
            with patch.object(licences.selectors, "DefaultSelector", CancelAfterHeldSelector):
                with self.assertRaises(KeyboardInterrupt):
                    licences._run_bounded(
                        [_sys.executable, "-c", make_handshake_parent(lf_can, trig_can, "time.sleep(30)")],
                        cwd=tmp, env={"PATH": ""}, timeout=15, rw_bind=tmp,
                    )
            assert_lock_released(lf_can)

            # 5) Negative witness: post-spawn selector initialization failure STILL kills & reaps sandbox ONCE and preserves original error
            lf_init, trig_init = Path(tmp) / "initfail.lock", Path(tmp) / "initfail.go"
            init_reap_calls = []
            def count_init_reap(dc, *a, **kw):
                init_reap_calls.append(dc)
                return orig_reap(dc, *a, **kw)
            def failing_selector():
                assert_held_while_live(lf_init)
                raise RuntimeError("selector init boom")
            with patch.object(licences.selectors, "DefaultSelector", side_effect=failing_selector), patch.object(licences, "_reap_container", side_effect=count_init_reap):
                with self.assertRaises(RuntimeError) as ctx:
                    licences._run_bounded(
                        [_sys.executable, "-c", make_handshake_parent(lf_init, trig_init, "time.sleep(30)")],
                        cwd=tmp, env={"PATH": ""}, timeout=15, rw_bind=tmp,
                    )
            self.assertEqual(str(ctx.exception), "selector init boom")
            self.assertEqual(len(init_reap_calls), 1)
            assert_lock_released(lf_init)

            # 6) On real Docker daemon lane, independently verify zero surviving licences-sbx-* containers
            docker_info = licences._docker_path()
            if docker_info and not licences._bwrap_path():
                docker_bin, _ = docker_info
                with _tmp.TemporaryDirectory(prefix="dcfg-verify-") as dcfg:
                    ps = _sp.run(
                        [docker_bin, "ps", "-a", "--filter", "name=licences-sbx-", "--format", "{{.Names}}"],
                        env={"PATH": "/usr/bin:/bin", "DOCKER_CONFIG": dcfg},
                        capture_output=True, text=True, timeout=10, check=True,
                    )
                    self.assertEqual(ps.stdout.strip(), "", f"surviving containers: {ps.stdout}")

    def test_reap_container_strict_monotonic_deadline_boundaries(self):
        import subprocess as _sp
        from unittest.mock import patch
        cleanup = ("/usr/bin/docker", "licences-sbx-clocktest", {"PATH": "/usr/bin:/bin", "DOCKER_CONFIG": "/tmp"})
        ok_rm = _sp.CompletedProcess(["docker", "rm", "-f"], 0, "", "")
        gone = _sp.CompletedProcess(["docker", "container", "inspect"], 1, "", "Error: No such container: licences-sbx-clocktest")
        # Case 1: rem < 0.5 -> first timeout is exactly 0.2s, second timeout is exactly 0.08s (remaining monotonic budget!)
        seen_timeouts = []
        clock = iter([100.0, 100.0, 100.05, 100.12, 100.15])  # budget=0.2 -> deadline=100.2 -> rem1=0.20, rem2=0.08
        def spy_run(cmd, **kw):
            seen_timeouts.append(kw["timeout"])
            return ok_rm if "rm" in cmd else gone
        with patch.object(licences.time, "perf_counter", side_effect=clock), patch.object(licences.subprocess, "run", side_effect=spy_run):
            licences._reap_container(cleanup, budget_sec=0.2)
        self.assertEqual(len(seen_timeouts), 2)
        self.assertAlmostEqual(seen_timeouts[0], 0.2, places=6)
        self.assertAlmostEqual(seen_timeouts[1], 0.08, places=6)
        # Case 2: even when inspect returns 'No such container', exceeding the monotonic deadline fails closed!
        clock_late = iter([200.0, 200.0, 200.1, 200.15, 200.6])  # budget=0.5 -> deadline=200.5; post-inspect is 200.6 > 200.5
        with patch.object(licences.time, "perf_counter", side_effect=clock_late), patch.object(licences.subprocess, "run", side_effect=[ok_rm, gone]):
            with self.assertRaises(RuntimeError) as ctx:
                licences._reap_container(cleanup, budget_sec=0.5)
            self.assertIn("exceeded 0.5s deadline", str(ctx.exception))

    def test_cleanup_composition_runs_daemon_reap_on_host_reap_and_close_failure(self):
        import io as _io, tempfile as _tmp
        from unittest.mock import patch

        class FakeStream:
            def close(self):
                raise ValueError("stream close boom")

        class FakeProc:
            pid = 99999
            returncode = 0
            stdout = FakeStream()
            stderr = FakeStream()
            def wait(self, timeout=None):
                return 0

        class FakeSel:
            def register(self, *a, **kw):
                pass
            def get_map(self):
                return {}
            def close(self):
                raise ValueError("selector close boom")

        daemon_called = []
        fake_cleanup = ("/usr/bin/docker", "licences-sbx-comp", {"PATH": "/usr/bin:/bin"})
        def failing_reap(dc):
            daemon_called.append(dc)
            raise RuntimeError("daemon reap boom")

        with _tmp.TemporaryDirectory() as tmp:
            with patch.object(licences, "_os_confinement_cmd", return_value=(["/bin/true"], {}, fake_cleanup)), \
                 patch.object(licences.subprocess, "Popen", return_value=FakeProc()), \
                 patch.object(licences.selectors, "DefaultSelector", return_value=FakeSel()), \
                 patch.object(licences, "_kill_group", side_effect=RuntimeError("host group reap boom")), \
                 patch.object(licences, "_reap_container", side_effect=failing_reap):
                with self.assertRaises(RuntimeError) as ctx:
                    licences._run_bounded(["/bin/true"], cwd=tmp, env={}, timeout=5, rw_bind=tmp)
        self.assertEqual(daemon_called, [fake_cleanup])
        msg = str(ctx.exception)
        self.assertIn("selector close boom", msg)
        self.assertIn("stream close boom", msg)
        self.assertIn("host group reap boom", msg)
        self.assertIn("daemon reap boom", msg)
