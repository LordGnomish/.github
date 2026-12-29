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
RUST += [advisory("TEST-4", "renamed", versions=["1.0.0"], aliases=["CVE-4", "CVE-1"]), advisory("COPY-4", "renamed", versions=["1.1.0"], aliases=["CVE-4"])]


def setUpModule():
    for kind, advisories in ADVISORIES.items():
        (PLACE / "database" / kind).mkdir(parents=True)
        with zipfile.ZipFile(PLACE / "database" / kind / "all.zip", "w", zipfile.ZIP_DEFLATED) as pack:
            for one in advisories:
                pack.writestr(f"{one['id']}.json", json.dumps(one))
    (PLACE / "settings").write_text("[user]\nname = Somebody\nemail = somebody@example.com\n[maintenance]\nauto = false\n")
    (PLACE / "osv-scanner").write_bytes(Path(copy).read_bytes() if (copy := os.environ.get("OSV_SCANNER")) else known_holes.fetch(known_holes.SCANNER)[0])
    (PLACE / "python3").symlink_to(sys.executable)  # so that the action takes the same Python as the tests


def crate(version, name="holey"):
    return f'[[package]]\nname = "{name}"\nversion = "{version}"\nsource = "registry+https://example.com"\n'


def pins(version="1.0.0", address="https://example.com/ours/Holey"):
    return json.dumps({"version": 3, "pins": [{"identity": "holey", "location": address, "state": {"branch": "main", "version": version}}]})


GREEN = []  # no reason to be red
HOLE, REPAIRED = {"Cargo.lock": crate("1.0.0")}, {"Cargo.lock": crate("2.0.0")}
SECOND, ELSEWHERE = {"other/Cargo.lock": crate("1.0.0")}, {"lock": "other/Cargo.lock"}  # a second program with the hole, and what its entry has
GO = "module example.com/ours\ngo {}\nrequire example.com/{} v1.0.0\n"
NPM = json.dumps({"lockfileVersion": 3, "packages": {"node_modules/holey": {"version": "1.0.0"}}})
ALL = HOLE | {"package-lock.json": NPM, "go.mod": GO.format("1.22", "holey"), "Package.resolved": pins(), "requirements.txt": "holey==1.0.0"}
GOOD = {"number": "TEST-1", "kind": "crates.io", "name": "holey", "lock": "Cargo.lock", "versions": ["1.0.0"], "needed_by": "our door"}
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
        too = {"Cargo.lock": crate("1.0.0") + crate("1.0.0", "renamed")} | entries({"number": "CVE-1"}, {"number": "CVE-1", "name": "renamed"})
        self.expect(["CVE-1 for crates.io renamed in Cargo.lock is for a hole that the base", "renamed 1.0.0 in Cargo.lock has a known hole"], HOLE, too)

    def test_an_entry_without_a_hole_in_the_base(self):
        self.expect(["is not there"], REPAIRED, entries())
        named, other = {"versions": ["1.0.0", "1.2.0"]}, {"number": "TEST-5", "versions": ["1.2.0"]}  # this version may come, but not with one more hole
        self.expect(["is for a hole that the base", ": CVE-5, TEST-5"], HOLE | entries(named), {"Cargo.lock": crate("1.2.0")} | entries(named, other))

    def test_an_entry_for_another_version_or_library(self):
        others = {"versions": ["1.0.1"]}, {"versions": []}, {"kind": "npm"}, {"name": "tired"}, {"number": "TEST-2"}
        self.expect(["now: 1.0.0"] * 2 + ["is not there"] * 3 + ["has a known hole"], HOLE | entries(*others))

    def test_an_entry_for_another_lock_file(self):
        self.expect(["crates.io holey 1.0.0 in other/Cargo.lock has a known hole"], HOLE | SECOND | entries())
        self.expect(GREEN, HOLE | SECOND | entries({}, ELSEWHERE))

    def test_an_entry_that_lacks_something_or_is_over(self):
        reasons = [f"nothing usable as {field}" for field in (*GOOD, "reason", "last_day")] + ["is over", "more than 60 days", "has a known hole"]
        days = [{"last_day": day} for day in (f"{TODAY}T00:00:00", TODAY - datetime.timedelta(days=1), TODAY + datetime.timedelta(days=61))]
        self.expect(reasons, HOLE | entries(*({field: None} for field in GOOD), {"reason": " "}, *days))
        self.expect(GREEN, HOLE | entries({"last_day": TODAY}))

    def test_an_entry_for_a_hole_that_is_gone(self):
        self.expect(["Delete it"], HOLE | entries(), REPAIRED)
        self.expect(["Delete it"], REPAIRED | entries())

    def test_a_new_advisory(self):
        self.expect(["has a known hole"], HOLE, {"README.md": "Something else"})
        self.expect(GREEN, ALL, entries(*({"kind": kind.removesuffix("URL"), "name": NAMES[kind], "lock": lock} for kind, lock in zip(NAMES, ALL, strict=True))))

    def test_a_library_in_another_version(self):
        update, named, new = {"Cargo.lock": crate("1.1.0")}, {"versions": ["1.0.0", "1.1.0"]}, {"versions": ["1.1.0"]}
        red = ["does not count for 1.1.0, which the base does not have there. Repair the hole, or first bring ", "has a known hole"]
        for change in update, update | entries(named), update | entries(new):
            self.expect(red, HOLE | entries(), change)
        self.expect([*red, "has a known hole"], HOLE | entries(), {"Cargo.lock": crate("1.0.0") + crate("1.1.0")} | entries(named))
        self.expect(red, HOLE | entries(named | {"last_day": TODAY - datetime.timedelta(days=1)}), update | entries(named))
        second = {"other/Cargo.lock": crate("1.1.0")} | entries(named, named | ELSEWHERE)  # the base names the version only for the first program
        self.expect([f"in other/Cargo.lock {red[0]}", " in other/Cargo.lock has a known hole"], HOLE | SECOND | entries(named, ELSEWHERE), second)
        # The honest way: a pull request with only the entry, then main, then the pull request with the version.
        for main, change in (entries(), entries(named)), (entries(named), None), (entries(named), update), (entries(named), update | entries(new)):
            self.expect(GREEN, HOLE | main, change)
        self.expect(["now: 1.0.0, 1.1.0", " 1.0.0 in", " 1.1.0 in"], HOLE | entries(named), {"Cargo.lock": crate("1.0.0") + crate("1.1.0")} | entries())

    def test_a_hole_in_another_place(self):
        there = "in other/Cargo.lock is for a hole that the base does not have there. No entry excuses it. For a move: repair the hole first, then move the file"
        for change in entries({}, ELSEWHERE), {"Cargo.lock": None} | entries(ELSEWHERE), REPAIRED | entries(ELSEWHERE):  # one more, a move, an exchange
            self.expect([there, " in other/Cargo.lock has a known hole"], HOLE | entries(), SECOND | change)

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
        web, words = "https://example.com", ("-r ", "-c ", "--requirement=", "--constraint ")
        lines = ["fine", "fine>=1", "fine==1.*", "fine==1,<2", f"-e git+{web}", f"--editable=git+{web}", f"fine @ {web}", *(f"{word}any.txt" for word in words)]
        self.expect([f"requirements.txt leaves open what comes with this line: {line}" for line in lines], {"requirements.txt": "# why\r" + "\n".join(lines)})
        fixed = [f"--index-url {web}", f"-i {web}", "-e .", "--editable=./own", ".[more]", "fine==1  # not 2", *(f"{word}requirements/a.txt" for word in words)]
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

    def test_a_log_that_is_not_as_it_should_be(self):
        # osv-scanner itself always writes the same lines. So here a copy of the script reads its log with a small change.
        script, every = (HERE / "known_holes.py").read_text(), ALL | {"old/Package.resolved": pins(None)}  # with these files every line comes but one
        more = " + ''.join(done.stderr[:at.start()] + '#' + done.stderr[at.end():] for at in re.finditer(f'(?<= )[0-9]|{scanner.parent}|$', done.stderr, re.M))"
        for files, change, reason, times in (
            (REPAIRED | {"b/go.mod": "module b"}, ".partition('Scanned')[0]", "did not look exactly once at Cargo.lock, b/go.mod in HEAD (", 1),
            (REPAIRED, " * 2", "did not look exactly once at Cargo.lock in HEAD (", 1),
            (REPAIRED, ".replace('Cargo.lock file', 'other.lock file')", "/other.lock file and found 1 package", 1),
            (every, more, "#", 40),  # each line comes again with a # for one number, for our folder or at its end, and the last # is alone
            ({}, more, "No package sources found#", 1),
        ):
            (PLACE / "known_holes.py").write_text(script.replace("    # For a hole", f"    done.stderr = done.stderr{change}\n    # For a hole"))
            self.assertEqual(self.expect([reason], files, action=PLACE).count(reason), times)

    def test_a_database_that_is_not_whole(self):
        def answer(server, content, length):
            with server.accept()[0] as line:
                line.recv(9999)
                line.sendall(f"HTTP/1.1 200 OK\r\nContent-Length: {length}\r\n\r\n".encode() + content)

        whole = (PLACE / "database/crates.io/all.zip").read_bytes()
        damaged, empty = whole[:41] + b"\xff" + whole[42:], b"PK\5\6" + bytes(18)  # at 41 its first file begins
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
                os.utime(PLACE / "old" / kind / "all.zip", (0, datetime.datetime.now(datetime.UTC).timestamp() - (days if kind == old else 6.99) * 24 * 60 * 60))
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
        lines = [f"osv-scanner 2.8.1, SHA-256 {known_holes.CHECKSUM}"]
        lines += [rf"Database for crates.io: fetched {TODAY} \d\d:\d\d:\d\d UTC, last changed .* GMT, SHA-256 {checksum}"]
        lines += [rf"{name} \(\w{{12}}\): 1 libraries in 2 lock files: Cargo.lock, a/Cargo.lock" for name in ("HEAD", r"HEAD\^1")]
        lines += [f"The entry TEST-1 for crates.io holey in Cargo.lock is used until {TODAY + datetime.timedelta(days=60)}", "$"]
        self.assertRegex(self.expect(GREEN, HOLE | {"a/Cargo.lock": ""}, entries()), "^" + "\n".join(lines))
        self.assertEqual(ACTION["persist-credentials"], "false")  # no token stays behind
