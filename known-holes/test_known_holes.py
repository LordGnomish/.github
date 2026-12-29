"""Is the check red when it should be? Each look makes a real repository, and starts the script as the action does.

The advisories are invented, but osv-scanner is the real one. The tests fetch it once, or OSV_SCANNER is the path of a copy.
"""

import datetime
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

import known_holes

HERE = Path(__file__).resolve().parent
ACTION = dict(re.findall(r"(?m)^ +(run|path|working-directory|fetch-depth|persist-credentials): (.*?)(?: #.*)?$", (HERE / "action.yml").read_text()))
PLACE = Path(unittest.enterModuleContext(tempfile.TemporaryDirectory()))
TODAY = datetime.datetime.now(datetime.UTC).date()
# The only settings of git: none of this machine, like signing, and no tidying up that a new git does later on its own.
os.environ.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=f"{PLACE}/settings")
NAMES = {"crates.io": "holey", "npm": "holey", "Go": "example.com/holey", "SwiftURL": "example.com/Ours/holey", "PyPI": "holey"}


def advisory(number, name="holey", kind="crates.io", end=("fixed", "2.0.0"), versions=(), mark=None, **more):
    """An invented advisory for all versions up to an end, or for some versions. It has a field that osv-scanner does not know."""
    ranges = [] if versions else [{"type": "SEMVER", "events": [{"introduced": "0"}, dict([end])]}]
    place = {"package": {"ecosystem": kind, "name": name}, "versions": versions, "ranges": ranges, "database_specific": {"informational": mark}}
    return {"id": number, "aliases": [number.replace("TEST", "CVE")], "affected": [place], "from_the_future": 1, **more}


ADVISORIES = {kind: [advisory("TEST-1", name, kind)] for kind, name in NAMES.items()}
RUST, NOBODY = ADVISORIES["crates.io"], {"mark": "unmaintained", "summary": "Nobody is there"}
RUST += [advisory("TEST-0", withdrawn="2026-01-01T00:00:00Z"), advisory("TEST-5", versions=["1.2.0"]), advisory("TEST-6", end=("last_affected", "0.9.0"))]
RUST += [advisory("TEST-2", "tired", aliases=["COPY-2"], **NOBODY), advisory("COPY-2", "tired", summary="Nobody is there")]
RUST += [advisory("TEST-3", "tired-and-holey", aliases=["COPY-3"], **NOBODY), advisory("COPY-3", "tired-and-holey", summary="Anybody can come in")]
RUST += [advisory("TEST-4", "renamed", versions=["1.0.0"]), advisory("COPY-4", "renamed", versions=["1.1.0"], aliases=["CVE-4"])]
RUST += [advisory("TEST-7", "holey-too", aliases=["CVE-1"])]


def setUpModule():
    for kind, advisories in ADVISORIES.items():
        (PLACE / "database" / kind).mkdir(parents=True)
        with zipfile.ZipFile(PLACE / "database" / kind / "all.zip", "w", zipfile.ZIP_DEFLATED) as pack:
            for one in advisories:
                pack.writestr(f"{one['id']}.json", json.dumps(one))
    (PLACE / "settings").write_text("[user]\nname = Somebody\nemail = somebody@example.com\n[maintenance]\nauto = false\n")
    program = Path(copy).read_bytes() if (copy := os.environ.get("OSV_SCANNER")) else known_holes.fetch(known_holes.SCANNER)[0]
    (PLACE / "osv-scanner").write_bytes(program)
    (PLACE / "python3").symlink_to(sys.executable)  # so that the action takes the same Python as the tests


def crate(version, name="holey"):
    return f'[[package]]\nname = "{name}"\nversion = "{version}"\nsource = "registry+https://example.com"\n'


def pins(version="1.0.0", address="https://example.com/ours/Holey"):
    return json.dumps({"version": 3, "pins": [{"identity": "holey", "location": address, "state": {"branch": "main", "version": version}}]})


GREEN = []  # no reason to be red
HOLE, REPAIRED = {"Cargo.lock": crate("1.0.0")}, {"Cargo.lock": crate("2.0.0")}
GO = "module example.com/ours\ngo {}\nrequire example.com/{} v1.0.0\n"
NPM = json.dumps({"lockfileVersion": 3, "packages": {"node_modules/holey": {"version": "1.0.0"}}})
ALL = HOLE | {"package-lock.json": NPM, "go.mod": GO.format("1.22", "holey"), "Package.resolved": pins(), "requirements.txt": "holey==1.0.0"}
GOOD = {"number": "TEST-1", "kind": "crates.io", "name": "holey", "versions": ["1.0.0"], "needed_by": "our door"}
GOOD |= {"reason": "nobody comes this way", "last_day": TODAY + datetime.timedelta(days=60)}


def entries(*changes):
    """The list of exceptions, with a good entry for the hole, or with one entry for each of these changes to it."""
    text = ""
    for change in changes or [{}]:
        fields = {name: value for name, value in (GOOD | change).items() if value is not None}
        text += "[[hole]]\n" + "".join(f"{name} = {json.dumps(value) if name != 'last_day' else value}\n" for name, value in fields.items())
    return {".github/known-holes.toml": text}


class Holes(unittest.TestCase):
    def expect(self, reasons, main, change=None, scanner=f"file://{PLACE}/osv-scanner", database=f"file://{PLACE}/database", action=HERE):
        """Main with these files, or a pull request that changes some or takes them away, is red for exactly these reasons, in this order."""
        with tempfile.TemporaryDirectory(dir=PLACE) as place:

            def git(*words):
                subprocess.run(["git", *words], cwd=place, check=True, capture_output=True)

            def commit(files):
                for path, text in files.items():
                    Path(place, path).parent.mkdir(parents=True, exist_ok=True)
                    Path(place, path).unlink() if text is None else Path(place, path).write_text(text)
                git("add", "--all")
                git("commit", "--allow-empty", "--message=Something")

            git("init", "--initial-branch=main")
            commit(main)
            if change is not None:  # main goes back, and the change is merged into it, as GitHub does it for a look
                commit(change)
                git("reset", "--hard", "HEAD^")
                git("merge", "--no-ff", "--no-edit", "ORIG_HEAD")
            git("clone", f"--depth={ACTION['fetch-depth']}", f"file://{place}", ACTION["path"])
            Path(place, ACTION["path"], "any-folder").mkdir()
            ref = "refs/heads/main" if change is None else "refs/pull/1/merge"
            env = {"PATH": f"{PLACE}:{os.environ['PATH']}", "GITHUB_ACTION_PATH": str(action), "GITHUB_REF": ref}
            line, cwd = f"{ACTION['run']} --scanner={scanner} --database={database}", f"{place}/{ACTION['working-directory']}/any-folder"
            done = subprocess.run(["bash", "-c", line], cwd=cwd, env=env, capture_output=True, text=True, check=False)
        found = [line for line in done.stdout.splitlines() if line.startswith("RED: ")]
        self.assertEqual((done.returncode, len(found), done.stderr), (bool(reasons), len(reasons), ""), done.stdout)
        for reason, line in zip(reasons, found, strict=True):
            self.assertIn(reason, line)
        return done.stdout

    def test_a_known_hole(self):
        locks = HOLE | {"web/package-lock.json": NPM, "npm-shrinkwrap.json": NPM, "go.mod": GO.format("1.22", "holey"), "old/go.mod": GO.format("1.16", "fine")}
        locks |= {"Package.resolved": pins(), "ssh/Package.resolved": pins(address="git@example.com:ours/holey.git")}
        locks["ssh/too/Package.resolved"] = pins(address="ssh://git@www.example.com/ours/holey/")
        locks["old/Package.resolved"] = json.dumps({"object": {"pins": [{"repositoryURL": "http://example.com/ours/holey", "state": {"version": "1.0.0"}}]}})
        locks["requirements-all.txt"] = "Holey[more] == 1.0.0 ; python_version > '3'  # because"
        locks["requirements/test.txt"] = "# why \\\r\nholey==1.0.0 \\\r\n  --hash=sha256:0"
        reasons = [f"holey 1.0.0 in {path} has a known hole: CVE-1, TEST-1" for path in sorted(locks)]
        self.expect(reasons, locks | {"old/go.sum": "example.com/holey v1.0.0 h1:0\n"})

    def test_a_hole_that_comes_with_its_entry(self):
        self.expect(["the base does not have", "has a known hole"], REPAIRED, HOLE | entries())
        too = {"Cargo.lock": crate("1.0.0") + crate("1.0.0", "holey-too")} | entries({"number": "CVE-1"}, {"number": "CVE-1", "name": "holey-too"})
        self.expect(["CVE-1 for crates.io holey-too is for a hole that the base", "holey-too 1.0.0 in Cargo.lock has a known hole"], HOLE, too)

    def test_an_entry_without_a_hole_in_the_base(self):
        self.expect(["is not there"], REPAIRED, entries())
        named, other = {"versions": ["1.0.0", "1.2.0"]}, {"number": "TEST-5", "versions": ["1.2.0"]}  # this version may come, but not with one more hole
        self.expect(["is for a hole that the base", ": CVE-5, TEST-5"], HOLE | entries(named), {"Cargo.lock": crate("1.2.0")} | entries(named, other))

    def test_an_entry_for_another_version_or_library(self):
        others = {"versions": ["1.0.1"]}, {"versions": []}, {"kind": "npm"}, {"name": "tired"}, {"number": "TEST-2"}
        self.expect(["now: 1.0.0"] * 2 + ["is not there"] * 3 + ["has a known hole"], HOLE | entries(*others))
        self.expect(["npm holey 1.0.0 in web/package-lock.json has a known hole"], HOLE | entries() | {"web/package-lock.json": NPM})

    def test_an_entry_that_lacks_something_or_is_over(self):
        reasons = [f"nothing usable as {field}" for field in (*GOOD, "reason", "last_day")] + ["is over", "more than 60 days", "has a known hole"]
        days = [{"last_day": day} for day in (f"{TODAY}T00:00:00", TODAY - datetime.timedelta(days=1), TODAY + datetime.timedelta(days=61))]
        self.expect(reasons, HOLE | entries(*({field: None} for field in GOOD), {"reason": " "}, *days))
        self.expect(GREEN, HOLE | entries({"last_day": TODAY}))

    def test_an_entry_for_a_hole_that_is_gone(self):
        self.expect(["Delete it"], HOLE | entries(), REPAIRED)
        self.expect(["Delete it"], REPAIRED | entries())
        self.expect(GREEN, HOLE | {"other/Cargo.lock": crate("1.0.0")} | entries(), REPAIRED)  # it is still in the other place

    def test_a_new_advisory(self):
        self.expect(["has a known hole"], HOLE, {"README.md": "Something else"})
        self.expect(GREEN, HOLE, REPAIRED)
        self.expect(GREEN, ALL, entries(*({"kind": kind.removesuffix("URL"), "name": name} for kind, name in NAMES.items())))

    def test_a_library_in_another_version(self):
        update, named, new = {"Cargo.lock": crate("1.1.0")}, {"versions": ["1.0.0", "1.1.0"]}, {"versions": ["1.1.0"]}
        red = ["does not count for 1.1.0, which the base does not have in Cargo.lock. Repair the hole, or first bring ", "has a known hole"]
        for change in update, update | entries(named), update | entries(new):
            self.expect(red, HOLE | entries(), change)
        two = {"Cargo.lock": crate("1.0.0") + crate("1.1.0")}
        self.expect([*red, "has a known hole"], HOLE | entries(), two | entries(named))
        self.expect(red, HOLE | entries(named | {"last_day": TODAY - datetime.timedelta(days=1)}), update | entries(named))
        old, both = ({"Cargo.lock": crate(version) + crate(version, "holey-too")} for version in ("1.0.0", "1.1.0"))
        too = {"number": "CVE-1", "name": "holey-too"}  # the base names the version only for the other library
        self.expect([f"holey-too {red[0]}", "holey-too 1.1.0 in Cargo.lock has a known hole"], old | entries(named, too), both | entries(named, named | too))
        # The honest way: a pull request with only the entry, then main, then the pull request with the version.
        for main, change in (entries(), entries(named)), (entries(named), None), (entries(named), update), (entries(named), update | entries(new)):
            self.expect(GREEN, HOLE | main, change)
        self.expect(["now: 1.0.0, 1.1.0", "has a known hole", "has a known hole"], HOLE | entries(named), two | entries())

    def test_a_hole_in_another_place(self):
        place = "that the base does not have in other/Cargo.lock. No entry excuses it there. For a move: repair the hole first, then move the file"
        other, both = {"other/Cargo.lock": crate("1.0.0")}, entries({"versions": ["1.1.0", "1.0.0"]})
        for main, change in (entries(), other), (both, {"other/Cargo.lock": crate("1.1.0")}):  # a second program, and one with a version that may come
            self.expect([place, " in Cargo.lock has a known hole", " in other/Cargo.lock has a known hole"], HOLE | main, change)
        for first in None, crate("2.0.0"):  # the file was only moved, or the first program is repaired
            self.expect([place, " in other/Cargo.lock has a known hole"], HOLE | entries(), other | {"Cargo.lock": first})

    def test_another_number_for_the_same_hole(self):
        self.expect(GREEN, HOLE, entries({"number": "CVE-1", "name": "Holey"}))
        old, new = ({"number": number, "name": "renamed", "versions": ["1.0.0", "1.1.0"]} for number in ("TEST-4", "COPY-4"))
        self.expect(GREEN, {"Cargo.lock": crate("1.0.0", "renamed")} | entries(old), {"Cargo.lock": crate("1.1.0", "renamed")} | entries(new))

    def test_a_library_that_nobody_looks_after(self):
        said = self.expect(GREEN, {"Cargo.lock": crate("1.0.0", "tired")})
        self.assertIn("crates.io tired 1.0.0 in Cargo.lock has nobody any more who looks after it: ", said)
        self.expect(["crates.io tired-and-holey 1.0.0 in Cargo.lock has a known hole"], {"Cargo.lock": crate("1.0.0", "tired-and-holey")})

    def test_a_manifest_and_its_lock_file(self):
        swift, xcode = '.package(url: "https://example.com/fine", from: "1.0.0")', "isa = XCRemoteSwiftPackageReference;"
        manifests = {"Package.swift": swift.replace("(", "(\n  "), "own/Package.swift": '.package(id: "example.fine", from: "1.0.0")'}
        manifests |= {"Ours.xcodeproj/project.pbxproj": xcode, "Cargo.toml": '[target."cfg(unix)".dependencies.fine]\ngit = "https://example.com/fine"'}
        manifests |= {f"{kind}dependencies/Cargo.toml": f'[{kind}dependencies]\nfine = "1"' for kind in ("", "dev-", "build-", "workspace.")}
        for table in "dependencies", "devDependencies", "optionalDependencies", "peerDependencies":
            manifests[f"{table}/package.json"] = json.dumps({table: {"fine": ""}})
        for table in "project.dependencies", "project.optional-dependencies.all", "dependency-groups.all", "build-system.requires":
            manifests[f"{table}/pyproject.toml"] = f'{table} = ["path"]'
        others = {"Cargo.lock": "", "a/Cargo.lock": crate("2.0.0"), "go.mod": GO.format("1.22", "fine")}  # empty, elsewhere, of another kind
        self.expect([f"RED: {path} names a library" for path in sorted(manifests)], manifests | others)
        files = {"a strange name \udcff": "", "pyproject.toml": "[tool.any]", "package.json": '{"scripts": {"dependencies": "ls"}, "dependencies": {}}'}
        files["Cargo.toml"] = '[package]\nname = "ours"\n[dependencies]\nown = { path = "own" }\n[features]\nfine = []'
        files |= {"rust/Cargo.lock": crate("2.0.0"), "rust/a/b/Cargo.toml": "[dependencies]\nfine.workspace = true"}
        files |= {"python/requirements/all.txt": "fine==1", "python/pyproject.toml": 'build-system.requires = ["fine"]'}
        deep = "xcworkspace/xcshareddata/swiftpm/Package.resolved"
        files |= {f"ios/Ours.xcodeproj/project.{deep}": pins("2.0.0"), "ios/Ours.xcodeproj/project.pbxproj": xcode, "ios/Own/Package.swift": swift}
        files |= {f"mac/Ours.{deep}": pins("2.0.0"), "mac/Own/Package.swift": swift, "Package.swift": f'// {swift}\n.package(name: "own", path: "../own")'}
        self.expect(GREEN, files)

    def test_open_requirements(self):
        web = "https://example.com"
        lines = ["fine", "fine>=1", "fine==1.*", "fine==1,<2", f"-e git+{web}", f"--editable=git+{web}", f"fine @ {web}"]
        lines += ["-r any.txt", "-c any.txt", "--requirement=any.txt", "--constraint any.txt"]
        self.expect([f"requirements.txt leaves open what comes with this line: {line}" for line in lines], {"requirements.txt": "# why\r" + "\n".join(lines)})
        fixed = [f"--index-url {web}", f"-i {web}", "-e .", "--editable=./own", ".[more]", "fine==1  # not fine>=1"]
        fixed += ["-r requirements/a.txt", "--requirement=requirements/a.txt", "--constraint requirements/a.txt"]
        self.expect(GREEN, {"requirements.txt": "\n".join(fixed), "requirements/a.txt": "-c ../requirements.txt"})

    def test_what_nobody_can_look_at(self):
        own = json.dumps({"packages": {"own": {"name": "own"}, "node_modules/own": {"resolved": "own", "link": True}}})
        old = json.dumps({"dependencies": {"fine": {"version": "https://example.com/fine-1.0.0.tgz"}}})
        locks = {"Package.resolved": pins(None), "old/package-lock.json": old, "own/package-lock.json": own}
        self.expect(["Package.resolved has example.com/ours/holey without a version", "old/package-lock.json has fine without a version"], locks)
        git = {"node_modules/fine": {"version": "1.0.0", "resolved": "git+ssh://git@github.com/example/fine.git#" + "0123456789" * 4}}
        self.expect(["is a/package-lock.json)"], HOLE | {"a/package-lock.json": json.dumps({"packages": git})})
        self.expect(["is a/Cargo.lock)"], HOLE | {"a/Cargo.lock": "[[package"})
        self.expect(GREEN, {"Cargo.lock": "[[package"}, REPAIRED)
        for path, text in ("package.json", "{"), (".github/known-holes.toml", "[hole]\nnumber = 'TEST-1'"), ("Package.resolved", '{"version": 4}'):
            self.expect([f"{path} in HEAD"], {path: text})

    def test_a_lock_file_that_is_passed_over(self):
        # Nobody knows one that osv-scanner passes over. So here the script itself forgets to hand over all but the first one.
        script = (HERE / "known_holes.py").read_text().replace("for folder in folders for file in", "for folder in [*folders][:1] for file in")
        (PLACE / "known_holes.py").write_text(script)
        self.expect(["osv-scanner did not look at a/Cargo.lock, b/go.mod in HEAD ("], REPAIRED | {"a/Cargo.lock": "", "b/go.mod": "module b"}, action=PLACE)

    def test_a_database_that_is_not_whole(self):
        def answer(server, content, length):
            with server.accept()[0] as line:
                line.recv(9999)
                line.sendall(f"HTTP/1.1 200 OK\r\nContent-Length: {length}\r\n\r\n".encode() + content)

        whole = (PLACE / "database/crates.io/all.zip").read_bytes()
        first = 30 + len("TEST-1.json")  # there its first file begins
        damaged, empty = whole[:first] + b"\xff" + whole[first + 1 :], b"PK\5\6" + bytes(18)
        missing, broken = "could not be fetched completely", [(text, 0, "database for crates.io is ") for text in (whole[:900], damaged, b"<html>", empty)]
        for content, lost, reason in *broken, (whole, 1, missing), (whole, 0, "does not say that it was changed in the last 7 days"):
            with self.subTest(content=content[:50]), socket.create_server(("127.0.0.1", 0)) as server:
                threading.Thread(target=answer, args=[server, content, len(content) + lost], daemon=True).start()
                self.expect([reason], REPAIRED, database=f"http://127.0.0.1:{server.getsockname()[1]}")
        self.expect([missing], REPAIRED, database=f"file://{PLACE}/nothing-there")

    def test_an_old_database(self):
        shutil.copytree(PLACE / "database", PLACE / "old")
        for old, days in (None, 6.99), ("npm", -0.01), *((kind, 7.01) for kind in NAMES):
            for kind in NAMES:
                changed = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days if kind == old else 6.99)
                os.utime(PLACE / "old" / kind / "all.zip", (0, changed.timestamp()))
            with self.subTest(old=old, days=days):
                red = [f"for {old} does not say that it was changed in the last 7 days"] if old not in (None, "SwiftURL") else ["has a known hole"] * 5
                self.expect(red, ALL, database=f"file://{PLACE}/old")

    def test_another_checksum(self):
        (PLACE / "other").write_text(f"#!/bin/sh\ntouch {PLACE}/started\n")
        self.expect(["osv-scanner does not start"], REPAIRED, scanner=f"file://{PLACE}/other")
        self.assertFalse((PLACE / "started").exists())

    def test_an_osv_scanner_toml(self):
        self.expect(["has a known hole"], HOLE | {"osv-scanner.toml": '[[IgnoredVulns]]\nid = "TEST-1"\n[[PackageOverrides]]\nignore = true\n'})

    def test_what_it_says(self):
        checksum = hashlib.sha256((PLACE / "database/crates.io/all.zip").read_bytes()).hexdigest()
        lines = [
            f"osv-scanner 2.8.1, SHA-256 {known_holes.CHECKSUM}",
            rf"Database for crates.io: fetched {TODAY} \d\d:\d\d:\d\d UTC, last changed .* GMT, SHA-256 {checksum}",
            r"HEAD \(\w{12}\): 1 libraries in 2 lock files: Cargo.lock, a/Cargo.lock",
            r"HEAD\^1 \(\w{12}\): 1 libraries in 2 lock files: Cargo.lock, a/Cargo.lock",
            f"The entry TEST-1 for crates.io holey is used until {TODAY + datetime.timedelta(days=60)}",
        ]
        self.assertRegex(self.expect(GREEN, HOLE | {"a/Cargo.lock": ""}, entries()), "^" + "\n".join(lines) + "\n$")
        self.assertEqual(ACTION["persist-credentials"], "false")  # no token stays behind
