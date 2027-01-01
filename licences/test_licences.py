"""Is the check red when it should be, and for exactly this reason? played.py says how the played osv-scanner is told what to do."""

import datetime
import json
import os
import shutil
import socket
import threading
from pathlib import Path

from played import DIGEST, HERE, LIST, SCANNER, Played, cargo, day, entry, npm, sha256

GOOD = "Apache-2.0,MIT,MIT-0,BSD-2-Clause,BSD-3-Clause,ISC,Zlib,0BSD,CC0-1.0,Unlicense,Unicode-3.0,BSL-1.0,MPL-2.0"
WORDS = ["scan", "source", "--all-packages", "--allow-no-lockfiles", f"--licenses={GOOD}", "--format=json", "--verbosity=info"]
GO = f"go.mod: nobody looks at the licences in such a file yet. Its SHA-256 is {sha256('module any')}"
LAST = f"osv-scanner 2.8.1, SHA-256 {sha256(SCANNER)}"
FINE = {"Cargo.lock": cargo("fine")}
ONE = "Cargo.lock: 1 libraries, MIT 1"
HASH = f"--hash=sha256:{DIGEST}"
PIP = f"fine==1 {HASH}"
COMMIT, OTHER = "0123456789" * 4, "9876543210" * 4
CRATES = "registry+https://github.com/rust-lang/crates.io-index", "sparse+https://index.crates.io/"
NOWHERE = "file:///nothing/there"
NAMING = {  # each kind of manifest, with texts that name a library
    "Cargo.toml": ["[dependencies]\nany = '1'", "[target.any.dev-dependencies]\nany.version = '1'", "[a.dependencies.any]\ngit = 'any'"],
    "package.json": [f'{{"{kind}ependencies": {{"any": "1"}}}}' for kind in ("d", "devD", "peerD", "optionalD")],
    "pyproject.toml": ["project.dependencies = ['any']", "build-system.requires = ['any']", "dependency-groups.all = ['any']"],
    "setup.py": ["any"],
    "setup.cfg": ["[options]\ninstall_requires =\n any", " setup-requires: any", "tests_require=any", "[options.extras_require]\na = any"],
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


PROGRAM = "nobody can read which libraries it names (ValueError: it is a program)"
NO_ADDRESS, NOT_HERE = "the lock file has no address", "a folder that is not in the commit"


def unlisted(name, licence="GPL-3.0-only"):
    """The reason for a library of the Cargo.lock with a licence that is not good."""
    return f"Cargo.lock: {name} 1.0.0 has the licence {licence}, and that is not on the list"


def foreign(name, place):
    """The reason for a library that is not from crates.io, npm or PyPI."""
    return f"{name} comes from somewhere else ({place}), so nobody knows its licence"


def because(path, why, text):
    """The reason for a file that needs an entry."""
    return f"{path}: {why}. Its SHA-256 is {sha256(text)}"


def unknown(path, text, names, *locks):
    """The reason for a manifest that names these libraries, when these lock files do not have them for it."""
    return because(path, f"it names {names}, and that does not stand for it in {' or '.join(locks)}", text)


def unlocked(path, text):
    """The reason for a manifest that names a library, when no lock file is enough for it."""
    kind = next(name for name in LOCKS if f"/{path}".endswith(f"/{name}"))
    above, beside = LOCKS[kind]
    needed = "requirements*.txt" if above.startswith("requirements") else (above or beside).split()[0].split("/")[-1]
    needed += f" with libraries beside it{' or above it' if above else ''}"
    return because(path, f"it names a library, but there is no {needed}", text)


class TheLockFiles(Played):
    def test_each_kind_of_lock_file(self):
        web = {"": {"name": "ours", "version": "1"}, "node_modules/part": {"resolved": "own/part", "link": True}}
        web |= {"node_modules/a": npm("a"), "node_modules/b/node_modules/a": npm("a"), "node_modules/@b/a": npm("@b/a")}
        web |= {"node_modules/b": {"name": "real"} | npm("real"), "node_modules/b/node_modules/c": {"version": "1", "inBundle": True}}
        web["node_modules/b/node_modules/c/node_modules/@d/e"] = {"version": "1", "inBundle": True}
        text = "# coding: UTF8\n--index-url https://pypi.org/simple\n-i https://pypi.org/simple/  # why\n--require-hashes\n"
        text += f"Big_and..Small == 1.0 \\\n    {HASH} \\\n    --hash=sha384:{DIGEST[:32] * 3}  # via\n"
        text += f"more[a, b]==2.0+cpu ; python_version > '3' --hash=sha512:{DIGEST * 2}\n"
        copies = dict.fromkeys(("a/package-lock.json", "b/npm-shrinkwrap.json"), json.dumps({"packages": web}))
        copies |= {"c/Cargo.lock": cargo("fine") + cargo("good", source=CRATES[1]), "constraints.txt": PIP}
        copies |= {"dev-requirements.txt": f"\n-c ./constraints.txt\n-e .\n-e own/part[more]\n{PIP}\n{PIP}", "requirements.txt": text}
        copies |= {"requirements/any.txt": PIP, "sub/requirements-all.txt": "\n--pre -r ../requirements.txt\n--editable ../own"}
        files = dict(copies)  # only a -r at the beginning of a line is not in a copy: osv-scanner would look there for the file behind it
        files["dev-requirements.txt"] = "-r requirements.txt" + files["dev-requirements.txt"]
        files["sub/requirements-all.txt"] = "  -r \\\n  ../requirements/any.txt" + files["sub/requirements-all.txt"]
        said = [f"{path}: {number} libraries, MIT {number}" for path, number in zip(files, (5, 5, 2, 1, 1, 2, 1), strict=False)]
        self.expect([], files, said=[*said, "sub/requirements-all.txt: 0 libraries", LAST])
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
        places |= {"inside": places["any"], "own": "z"} | dict.fromkeys(("part", "top"), NO_ADDRESS)
        fork = f"git+https://example.com/fork?branch={OTHER}#{COMMIT}"
        files = {"Cargo.lock": cargo("fine") + cargo("fork", source=fork), "package-lock.json": json.dumps({"packages": web})}
        names = {f"package-lock.json: {name} 1": where for name, where in places.items()} | {"Cargo.lock: fork 1.0.0": fork}
        reasons = [foreign(name, where) for name, where in names.items()]
        said = ["Cargo.lock: 2 libraries, MIT 1, UNKNOWN 1", "package-lock.json: 13 libraries, MIT 2, UNKNOWN 11", LAST]
        self.expect(reasons, files, said=said)
        text = entry(name="fork", licence=f"UNKNOWN, from {fork}")
        for name, where in places.items():
            text += entry(lock="package-lock.json", name=name, version="1", licence=f"UNKNOWN, from {where}")
        self.expect([], files | {LIST: text}, said=said)

    def test_an_entry_for_another_place(self):
        """One name and one version from four places are four libraries. An entry is for one of them, and one without a place for none."""
        places = "registry+https://example.com/index", *(f"git+https://example.com/fork#{commit}" for commit in (COMMIT, OTHER))
        files = {"Cargo.lock": cargo("strange") + "".join(cargo("strange", source=place) for place in places)}
        reasons = [*(foreign("Cargo.lock: strange 1.0.0", place) for place in places), unlisted("strange")]
        for number, licence in enumerate([*(f"UNKNOWN, from {place}" for place in places), "GPL-3.0-only", "UNKNOWN"]):
            with self.subTest(licence=licence):
                waits = [f"{LIST}: the entry for Cargo.lock strange 1.0.0 UNKNOWN waits until {day(0)}"] * (number == 4)
                left = [reason for place, reason in enumerate(reasons) if place != number]
                said = [*waits, "Cargo.lock: 4 libraries, GPL-3.0-only 1, UNKNOWN 3", LAST]
                self.expect(left, files | {LIST: entry(licence=licence)}, said=said)

    def test_a_package_whose_folder_is_not_in_the_commit(self):
        """In a Cargo.lock it has no source, like a package of our own, and osv-scanner says nothing about it."""
        files = {"Cargo.lock": cargo("fine") + cargo(ours="here") + cargo(ours="away"), "any/where/Cargo.toml": "package.name = 'here'"}
        files |= {"alone/Cargo.lock": cargo(ours="alone"), "Cargo.toml": "[workspace]", "away/pyproject.toml": "package.name = 'away'"}
        reasons = [foreign("Cargo.lock: away 0.1.0", NOT_HERE), foreign("alone/Cargo.lock: alone 0.1.0", NOT_HERE)]
        said = ["Cargo.lock: 2 libraries, MIT 1, UNKNOWN 1", "alone/Cargo.lock: 1 libraries, UNKNOWN 1", LAST]
        self.expect(reasons, files, said=said)
        self.expect([*reasons, "away/Cargo.toml: nobody can read …"], files | {"away/Cargo.toml": "[["}, said=said)
        text = entry(name="away", version="0.1.0", licence=f"UNKNOWN, from {NOT_HERE}")
        text += entry(lock="alone/Cargo.lock", name="alone", version="0.1.0", licence=f"UNKNOWN, from {NOT_HERE}")
        self.expect([], files | {LIST: text}, said=said)

    def test_a_checksum_that_is_not_whole(self):
        """The checksum of a package is one for everything that is bundled in it. Without it nobody knows what comes."""
        lock = cargo("good")
        for number, wrong in enumerate(["", DIGEST[1:], f"{DIGEST}0", DIGEST.upper(), f"sha256:{DIGEST}"]):
            lock += cargo(f"wrong-{number}", checksum=wrong)
        lock += "".join(f'[[package]]\nname = "none-{number}"\nversion = "1.0.0"\nsource = "{one}"\n' for number, one in enumerate(CRATES))
        sha512 = npm("any")["integrity"]
        kinds = [f"sha1-{'a' * 27}=", sha512.replace("512", "256"), sha512[:-1], sha512.replace("A", "", 1), f"x{sha512}", f"{sha512}x", 5]
        web = {f"node_modules/wrong-{number}": npm(f"wrong-{number}") | {"integrity": one} for number, one in enumerate(kinds)}
        web |= {"node_modules/none": {**npm("none")}, "node_modules/good": npm("good") | {"integrity": f"sha1-{'a' * 27}= {sha512}"}}
        del web["node_modules/none"]["integrity"]
        web |= {f"node_modules/{name}/node_modules/in-{name}": {"version": "1", "inBundle": True} for name in ("none", "good")}
        names = [f"Cargo.lock: {name} 1.0.0" for name in (*(f"wrong-{number}" for number in range(5)), "none-0", "none-1")]
        names += [f"package-lock.json: {name} 1" for name in (*(f"wrong-{number}" for number in range(7)), "none", "in-none")]
        said = ["Cargo.lock: 8 libraries, MIT 1, UNKNOWN 7", "package-lock.json: 11 libraries, MIT 2, UNKNOWN 9", LAST]
        reasons = [foreign(name, "the lock file has no whole checksum") for name in names]
        self.expect(reasons, {"Cargo.lock": lock, "package-lock.json": json.dumps({"packages": web})}, said=said)

    def test_one_library_and_none(self):
        files = FINE | {"a/Cargo.lock": cargo(), "b/Cargo.lock": "", "requirements.txt": "# nothing"}
        self.expect([], files, said=[ONE, *(f"{path}: 0 libraries" for path in list(files)[1:]), LAST])
        self.expect([], {"Cargo.lock": ""}, said=["Cargo.lock: 0 libraries", LAST])

    def test_every_other_file(self):
        names = "Package.resolved go.mod uv.lock poetry.lock Pipfile.lock pdm.lock pnpm-lock.yaml yarn.lock bun.lock bun.lockb".split()
        names += "composer.lock Gemfile.lock gradle.lockfile packages.lock.json pubspec.lock mix.lock package.lock flake.lock".split()
        files = {f"any/{name}": f"{name} content" for name in [*names, "MODULE.bazel.lock"]}
        reasons = [GO.replace("go.mod", path).replace(sha256("module any"), sha256(text)) for path, text in files.items()]
        files["any/MODULE.bazel"] = "module(name = 'any')"  # it names no library, so nobody has to compare it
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
        self.expect([f"{path} cannot be read: …" for path in files], files | FINE, said=[ONE, LAST])

    def test_requirements_that_leave_something_open(self):
        lines = ["six", "six>=1.0", "six==1.*", "six==v1.0", "six==1.0,<2", "six===1.0", "six==1.0 1", "six @ https://example.com", "./own"]
        lines = [f"{line} {HASH}" for line in lines]
        lines += ["six==1.0", "six==1.0 ; any", f"six==1.0{HASH}", f"six==1.0 {HASH.replace('=', ' ')}", f"six==1.0 {HASH.upper()}"]
        wrong = ["sha256:a", f"sha256:{DIGEST}0", f"sha256:{DIGEST[1:]}", f"sha256:{DIGEST.upper()}", f"sha256:{'g' * 64}"]
        wrong += [f"sha512:{DIGEST}", f"sha384:{DIGEST}", f"sha1:{DIGEST[:40]}", f"md5:{DIGEST[:32]}", f"SHA256:{DIGEST}", DIGEST]
        lines += [f"six==1.0 --hash={one}" for one in wrong] + [f"six==1.0 {HASH} --hash=sha256:a", f"six==1.0 --hash=sha256:a {HASH}"]
        needed = "is not one version with its whole checksum (NAME==VERSION --hash=sha256:...)"
        reasons = [f"requirements.txt: the line {line!r} {needed}" for line in lines]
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
        self.expect([], files, said=["no lock file, and no manifest that names a library"], address=NOWHERE)

    def test_a_manifest_that_names_a_library(self):
        files = {f"{number}/{name}": text for name, texts in NAMING.items() for number, text in enumerate(texts)}
        self.expect([unlocked(path, text) for path, text in files.items()], files, said=[], address=NOWHERE)

    def test_which_lock_file_is_enough(self):
        """One beside the manifest, and for some kinds one above it. Never one below it, or in a folder with nearly the same name.

        When nobody reads such a lock file yet, the manifest needs an entry too.
        """
        some = {"version": "1", "dependencies": {"any": "1"}}
        web = json.dumps({"packages": {"": some, "deep/er": some, "node_modules/any": npm("any")}})
        read = {"Cargo.lock": cargo("any"), "package-lock.json": web, "npm-shrinkwrap.json": web}
        files, reasons, entries = {}, [], []
        for number, (name, (above, beside)) in enumerate(LOCKS.items()):
            for lock in f"{above} {beside}".split():
                place = f"{number}/{lock.replace('/', '-')}"
                text = NAMING[name][0].replace("[dependencies]", "package.name = 'ours'\n[dependencies]")
                paths = f"{place}/{name}", f"{place}/deep/er/{name}", f"{place}-b/{name}"
                locks = f"{place}/{lock}", f"{place}-b/deep/{lock}"
                files |= dict.fromkeys(paths, text) | dict.fromkeys(locks, read.get(lock, f"any==1 {HASH}" if ".txt" in lock else "any"))
                number_of = 2 if lock in above.split() else 1  # the paths for which it is enough
                reasons += [unlocked(path, text) for path in paths[number_of:]]
                if files[locks[0]] == "any" or name == "setup.py":
                    why = f"it names a library, and nobody can compare it with {locks[0]} yet" if files[locks[0]] == "any" else PROGRAM
                    reasons += [because(path, why, text) for path in paths[:number_of]]
                entries += [entry("file", path=path, sha256=sha256("any")) for path in locks if files[path] == "any"]
                folder = {"name": "er", "version": "1", "licence": f"UNKNOWN, from {NO_ADDRESS}"}  # one of our own has none for npm
                entries += [entry(lock=path, **folder) for path in locks if files[path] == web]
        self.expect(reasons, files | {LIST: "".join(entries)})

    def test_a_lock_file_that_is_not_enough(self):
        """One without a library, one that is only for constraints, and one for other requirements.

        A broken one is red by itself, and the manifest is compared with the others.
        """
        files = {"Cargo.lock": cargo(), "Cargo.toml": NAMING["Cargo.toml"][0], "a/requirements.txt": PIP, "a/a-requirements.in": "any"}
        files |= {"constraints.txt": PIP, "pyproject.toml": NAMING["pyproject.toml"][0]}
        reasons = [unlocked(path, files[path]) for path in ("Cargo.toml", "a/a-requirements.in", "pyproject.toml")]
        files |= {"bad/Cargo.lock": "[[", "bad/Cargo.toml": files["Cargo.toml"], "bad/deep/Cargo.toml": files["Cargo.toml"]}
        files["bad/deep/Cargo.lock"] = cargo("fine")
        reasons += ["bad/Cargo.lock cannot be read: …", unknown("bad/deep/Cargo.toml", files["Cargo.toml"], "any", "bad/deep/Cargo.lock")]
        good = "a/requirements.txt", "bad/deep/Cargo.lock", "constraints.txt"
        self.expect(reasons, files, said=["Cargo.lock: 0 libraries", *(f"{path}: 1 libraries, MIT 1" for path in good), LAST])

    def test_a_manifest_that_nobody_can_read(self):
        """With a lock file and without one."""
        texts = {"Cargo.toml": ["[[", "a = " + "[" * 5000], "package.json": ["{", "[]", "[" * 99999], "Gemfile": [b"\xff"]}
        files = {f"{number}/{name}": text for name, some in texts.items() for number, text in enumerate(some)}
        self.expect([f"{path}: nobody can read which libraries it names (…" for path in files], files, said=[], address=NOWHERE)
        texts = {"a.txt": "x", "setup.cfg": "a", "setup.py": "any", "requirements.in": "-r a.txt", "a/requirements.in": "./own"}
        files = {"a/Cargo.toml": "[[", "a/Cargo.lock": cargo("fine"), "a/requirements.txt": PIP, "requirements.txt": PIP} | texts
        files |= {"b/Cargo.toml": "dependencies.any.workspace = true", "b/Cargo.lock": cargo("fine")}
        files["pyproject.toml"] = "project.dependencies = [5]"
        red = [path for path in files if path.endswith(("toml", "in", "cfg", "py"))]
        said = [f"{path}: 1 libraries, MIT 1" for path in ("a/Cargo.lock", "a/requirements.txt", "b/Cargo.lock", "requirements.txt")]
        self.expect([f"{path}: nobody can read which libraries it names (…" for path in red], files, said=[*said, LAST])

    def test_a_cargo_toml_and_its_lock_file(self):
        """The lock file says what our package needs. A library has its real name there, and a folder of our own is no library."""
        shared = "[workspace.dependencies]\nshared = '1'\nother = {package = 'real-shared', version = '1'}\nown.path = 'a'\nunused = '1'\n"
        needs = "[dependencies]\nnormal = '1'\nmore = {version = '1', optional = true}\nnew = {package = 'real', version = '1'}\n"
        needs += "shared.workspace = true\nother = {workspace = true}\nown.workspace = true\npart = {path = '../part', version = '1'}\n"
        needs += "[dev-dependencies]\ndev = '1'\n[build-dependencies]\nbuild = '1'\n[dev_dependencies]\nold-dev = '1'\n"
        needs += "[target.any.dependencies]\ntarget = '1'\n[target.'cfg(any())'.dev-dependencies]\ntarget-dev = '1'\n"
        names = "build", "dev", "more", "normal", "old-dev", "real", "real-shared", "shared", "target", "target-dev"
        lock = cargo(*names, ours="fits").replace('"dev",', '"dev 1.0.0",').replace('"real",', f'"real 1.0.0 ({CRATES[0]})",')
        lock += cargo(ours="fits-not") + cargo("library").replace("checksum", f"dependencies = {json.dumps(names)}\nchecksum")
        # one of the lock files is enough
        files = {"Cargo.lock": lock, "Cargo.toml": shared, "below/Cargo.lock": cargo(*names, ours="below")}
        files |= {f"{name}/Cargo.toml": f"package.name = '{name}'\n{needs}" for name in ("fits", "below", "fits-not", "library", "new")}
        reasons = [unknown(path, files[path], ", ".join(names), "Cargo.lock") for path in list(files)[5:]]
        self.expect(reasons, files, said=["Cargo.lock: 11 libraries, MIT 11", "below/Cargo.lock: 10 libraries, MIT 10", LAST])

    def test_a_package_json_and_its_lock_file(self):
        """npm repeats the package.json of each folder in its lock file, with the ranges. What is optional too, is only optional there."""
        some = {"dependencies": {"a": "^1", "b": "npm:@x/a@1", "own": "file:own"}, "devDependencies": {"a": "1", "c": " 2 "}}
        some |= {"optionalDependencies": {"d": "3"}, "peerDependencies": {"e": "*"}}
        twice, part = some | {"dependencies": some["dependencies"] | {"d": "3"}}, {"dependencies": {"g": "1"}}
        web = {"": some, "part": part | {"version": "1"}, "node_modules/part": {"resolved": "part", "link": True}}
        web["node_modules/a"] = npm("a")
        files = {"package.json": json.dumps(twice), "part/package.json": json.dumps(part)}
        files |= {"package-lock.json": json.dumps({"packages": web}), "yarn.lock": "any"}  # nobody reads the second one
        files[LIST] = entry(lock="package-lock.json", name="part", version="1", licence=f"UNKNOWN, from {NO_ADDRESS}")
        files[LIST] += entry("file", path="yarn.lock", sha256=sha256("any"))
        said = ["package-lock.json: 2 libraries, MIT 1, UNKNOWN 1", LAST]
        self.expect([], files, said=said)
        other = {"dependencies": {"a": "^2"}, "peerDependencies": {"c": " 2 "}, "optionalDependencies": {"f": "1"}}
        other = json.dumps(other | {"devDependencies": {"b": "1"}})
        lost = "a ^2 (dependencies), b 1 (devDependencies), c  2  (peerDependencies), f 1 (optionalDependencies)"
        paths = "package.json", "part/package.json", "new/package.json"
        self.expect([unknown(path, other, lost, "package-lock.json") for path in paths], files | dict.fromkeys(paths, other), said=said)

    def test_python_manifests_and_their_requirements(self):
        """The names count, as PyPI spells them. All requirements count together, but for a requirements.in only the ones made of it."""
        project = "[build-system]\nrequires = ['A>=1']\n[project]\ndependencies = ['b.b[x] ; any']\noptional-dependencies.x = ['c-c']\n"
        project += "[dependency-groups]\ny = [{include-group = 'z'}, 'd']\nz = ['e<2']\n[tool.uv]\ndev-dependencies = ['f']\n"
        project += "[tool.poetry.dependencies]\npython = '^3'\ng = '^1'\nh.version = '1'\nown.path = 'a'\n"
        project += "i = [{version = '1'}, {version = '2'}]\n"
        config = "[options]\nsetup_requires = a; b.b\ninstall_requires =\n  C_c ; any\n  # why\n  d\ntests-require = e\n"
        config += "python_requires = >=3\n[options.extras_require]\nall =\n  f\n  g>=1\nmore = h\n[metadata]\nname = 100%\n"
        lines = "# why\n-c more-requirements.txt\n-r base-requirements.in\n-e own\nA[x]>=1 ; any\nB_b @ https://example.com\nc.C~=1 #\n"
        texts = {"pyproject.toml": project, "setup.cfg": config, "requirements.in": lines, "base-requirements.in": "d"}
        files = {f"{place}/{name}": text for place in ("bad", "good") for name, text in texts.items()}
        locks = {"bad/more-requirements": "", "bad/base-requirements": "d", "bad/requirements": "z"}
        locks |= {"good/more-requirements": "fghi", "good/base-requirements": "de", "good/requirements": ("A", "b_B", "C.c")}
        files |= {f"{path}.txt": "".join(f"{name}==1 {HASH}\n" for name in names) for path, names in locks.items()}
        lost = {"pyproject.toml": "a, b-b, c-c, e, f, g, h, i", "setup.cfg": "a, b-b, c-c, e, f, g, h"}
        reasons = [unknown(f"bad/{name}", texts[name], lost[name], "bad/base-requirements.txt", "bad/requirements.txt") for name in lost]
        reasons += [unknown("bad/requirements.in", lines, "a, b-b, c-c", "bad/requirements.txt")]
        said = [f"{path}.txt: {len(locks[path])} libraries" + f", MIT {len(locks[path])}" * bool(locks[path]) for path in sorted(locks)]
        self.expect(reasons, files, said=[*said, LAST])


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
        others = excused[LIST].replace("Looked at.", "Looked at it."), excused[LIST].replace(str(day(0)), str(day(1))), excused[LIST] + "[["
        for before in {}, *({LIST: text} for text in others):  # the same for a library that is there already
            self.expect(new_here, strange | before, excused)
        self.expect(reasons, strange | excused, {LIST: ""})

    def test_an_entry_is_for_one_thing(self):
        text = entry(lock="a/Cargo.lock") + entry(name="fine") + entry(version="1.0.1") + entry(licence="MIT")
        text += entry("file") + entry("file", path="a/go.mod", sha256=sha256("module any\n"))
        files = {"Cargo.lock": cargo("strange", "fine"), "a/Cargo.lock": cargo("fine"), "go.mod": "module any\n", LIST: text}
        waiting = ["a/Cargo.lock strange 1.0.0 GPL-3.0-only", "Cargo.lock fine 1.0.0 GPL-3.0-only", "Cargo.lock strange 1.0.1 GPL-3.0-only"]
        waiting += ["Cargo.lock strange 1.0.0 MIT", f"go.mod {sha256('module any')}", f"a/go.mod {sha256('module any\n')}"]
        said = [f"{LIST}: the entry for {what} waits until {day(0)}" for what in waiting]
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
        for zone in "AAA-14", "AAA+12":  # one of these machines always has another day than UTC
            self.expect(reasons, files, said=[*said, "Cargo.lock: 2 libraries, GPL-3.0-only 2, MIT 1", LAST], TZ=zone)

    def test_a_list_that_is_not_right(self):
        changes = {"more": "x"}, {"reason": None}, {"reason": " "}, {"version": 1}, {"licence": ""}
        changes += {"waits_until": str(day(0))}, {"waits_until": datetime.datetime(2027, 1, 20)}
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
        files = {"Cargo.lock": cargo("itoa", "wasmtime", "webpki-roots") + cargo("itoa", source=places[0])}
        files |= {"package-lock.json": json.dumps({"packages": web}), "requirements.txt": f"Six==1.16.0 {HASH}"}
        reasons = [unlisted("wasmtime", "Apache-2.0 WITH LLVM-exception"), unlisted("webpki-roots", "CDLA-Permissive-2.0")]
        reasons += [foreign("Cargo.lock: itoa 1.0.0", places[0]), foreign("package-lock.json: ms 2.1.3", places[1])]
        said = ["Cargo.lock: 4 libraries, Apache-2.0 OR MIT 1, Apache-2.0 WITH LLVM-exception 1, CDLA-Permissive-2.0 1, UNKNOWN 1"]
        said += ["package-lock.json: 2 libraries, MIT 1, UNKNOWN 1", "requirements.txt: 1 libraries, MIT 1"]
        said += ["osv-scanner 2.8.1, SHA-256 57f5f728d1d2e5fe74c38e9e900d3ce707316b206360cfc3a798eb997d183b1f"]
        options = f"--scanner={Path(copy).resolve().as_uri()}" if copy else ""
        self.expect(reasons, files, said=said, options=options, **(os.environ | self.env))
