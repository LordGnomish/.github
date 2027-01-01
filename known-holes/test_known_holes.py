"""Is the check red when it should be? Each look makes a real repository, and starts the script as the action does.

The advisories are invented, but for one. osv-scanner is real: the tests fetch it once, or OSV_SCANNER is its path. OSV is a server here.
"""

import contextlib
import datetime
import hashlib
import http.server
import io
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
from pathlib import Path, PurePosixPath
from unittest import mock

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
CADDY = ["CVE-2022-28923", "GHSA-qpm3-vr34-h8w8", "GO-2023-1567"]
ADVISORIES["Go"] += [advisory(CADDY[2], "github.com/caddyserver/caddy/v2", "Go", end=("fixed", "2.5.0-beta.1"), aliases=CADDY[:2])]
# Every program of the table, and how osv-scanner calls it. Here this version of each has an invented hole.
KNOWN = {
    "anchore/grype v0.99.0": ["Go github.com/anchore/grype"],
    "caddyserver/caddy v2.99.0": ["Go github.com/caddyserver/caddy/v2"],
    "github/gh-actions-lock v0.99.0": ["Go github.com/github/gh-actions-lock"],
    "gitleaks/gitleaks v8.99.0": ["Go github.com/zricethezav/gitleaks/v8"],
    "google/osv-scanner v2.99.0": ["Go github.com/google/osv-scanner/v2"],
    "mikefarah/yq v4.99.0": ["Go github.com/mikefarah/yq/v4"],
    "rhysd/actionlint v1.99.0": ["Go github.com/rhysd/actionlint"],
    "zizmorcore/zizmor v1.99.0": ["crates.io zizmor", "PyPI zizmor"],
}
for tool, calls in KNOWN.items():
    for kind, name in map(str.split, calls):
        ADVISORIES[kind].append(advisory(f"TEST-{20 + len(ADVISORIES[kind])}", name, kind, versions=[tool.split(" v")[1]]))
RUST, NOBODY = ADVISORIES["crates.io"], {"mark": "unmaintained", "summary": "Nobody is there"}
RUST += [advisory("TEST-7", "zizmor", end=("fixed", "1.0.0")), advisory("TEST-8", "zizmor", versions=["1.2.3"], **NOBODY)]
RUST += [advisory("TEST-0", withdrawn="2026-01-01T00:00:00Z"), advisory("TEST-5", versions=["1.2.0"]), advisory("TEST-6", end=("last_affected", "0.9.0"))]
RUST += [advisory("TEST-2", "tired", aliases=["COPY-2"], **NOBODY), advisory("COPY-2", "tired", summary="Nobody is there")]
RUST += [advisory("TEST-3", "tired-and-holey", aliases=["COPY-3"], **NOBODY), advisory("COPY-3", "tired-and-holey", summary="Anybody can come in")]
RUST += [advisory("TEST-4", "renamed", versions=["1.0.0"], aliases=["CVE-4", "CVE-1"]), advisory("COPY-4", "renamed", versions=["1.1.0"], aliases=["CVE-4"])]


# What our OSV has about the tags of repositories: the numbers of each hole. About everything else it says nothing.
ANSWERS = {
    ("caddyserver/caddy", "v2.4.6"): [CADDY],
    ("caddyserver/caddy", "v2.5.1"): [CADDY],  # the database for Go says that it is repaired there
    ("example/fork", "v2.4.6"): [CADDY],
    ("example/holey", "v1.0.0"): [["TEST-9", "CVE-9"], ["CVE-9", "TEST-9"], ["TEST-10"], ["TEST-0"]],
    ("Example/Big", "v1.0.0"): [["TEST-11"]],  # it has some names as they are at GitHub
    ("example/big", "v1.0.0"): [["TEST-12"]],
}
WITHDRAWN = {"TEST-0": {"withdrawn": "2026-01-01T00:00:00Z"}}
ASKED = []
# What a broken OSV says at /0, /1 and so on: the status, the content, how much more of it is promised, and why that is red.
BROKEN = [b"", b"<html>", b"[]", b"null", b'{"vulns": null}', b'{"vulns": ["CVE-9"]}', b'{"vulns": [{}]}', b'{"message": "invalid query"}']
BROKEN += [b'{"vulns": [{"id": "CVE-9"}], "next_page_token": "more"}', b'{"vulns": [{"id": 9}]}']
BROKEN += [b'{"vulns": [{"id": "CVE-9", "aliases": %s}]}' % aliases for aliases in (b'"TEST-9"', b"[9]")]
WRONG = [(200, content, 0, "about caddyserver/caddy v2.4.6 is cut off or broken") for content in BROKEN]
WRONG += [(500, b"{}", 0, "could not be fetched completely"), (200, b"{}", 1, "could not be fetched completely")]
WRONG += [(200, b"{}".ljust(5_000_000), 0, "does not know the holes"), (200, b"{}".ljust(5_000_001), 0, "is longer than 5000000 bytes")]


class OurOsv(http.server.BaseHTTPRequestHandler):
    """It answers like api.osv.dev, and it takes a question only in the right form."""

    def do_POST(self):
        question = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        name, tag = question["package"]["name"].removeprefix("https://github.com/"), question["version"]
        ASKED.append((name, tag))
        right = question == {"package": {"ecosystem": "GIT", "name": f"https://github.com/{name}"}, "version": tag}
        holes = [{"id": one} | ({"aliases": more} if more else {}) | WITHDRAWN.get(one, {}) for one, *more in ANSWERS.get((name, tag), [])]
        status, content, lost = 200 if right else 400, json.dumps({"vulns": holes} if holes else {}).encode(), 0
        if self.path != "/":
            status, content, lost, _ = WRONG[int(self.path[1:])]
        self.send_response(status)
        self.send_header("Content-Length", str(len(content) + lost))
        self.end_headers()
        self.wfile.write(content)

    log_message = mock.Mock()  # what the check says is enough


SERVER = unittest.enterModuleContext(http.server.ThreadingHTTPServer(("127.0.0.1", 0), OurOsv))
OSV = f"http://127.0.0.1:{SERVER.server_port}/"


def setUpModule():
    threading.Thread(target=SERVER.serve_forever, daemon=True).start()
    unittest.addModuleCleanup(SERVER.shutdown)
    for kind, advisories in ADVISORIES.items():
        (PLACE / "database" / kind).mkdir(parents=True)
        with zipfile.ZipFile(PLACE / "database" / kind / "all.zip", "w", zipfile.ZIP_DEFLATED) as pack:
            for one in advisories:
                pack.writestr(f"{one['id']}.json", json.dumps(one))
    (PLACE / "settings").write_text("[user]\nname = Somebody\nemail = somebody@example.com\n[maintenance]\nauto = false\n")
    (PLACE / "osv-scanner").write_bytes(Path(copy).read_bytes() if (copy := os.environ.get("OSV_SCANNER")) else known_holes.fetch(known_holes.SCANNER)[0])
    (PLACE / "python3").symlink_to(sys.executable)  # so that the action takes the same Python as the tests
    shutil.copy(HERE / "programs.py", PLACE / "programs.py")  # one test starts a copy of the script from there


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


def entries(*changes, kind="hole", good=GOOD):
    """The list of exceptions, with a good entry for the hole, or with one entry for each of these changes to it."""
    text = ""
    for change in changes or [{}]:
        fields = {name: value for name, value in (good | change).items() if value is not None}
        text += f"[[{kind}]]\n" + "".join(f"{key} = {json.dumps(value) if key != 'last_day' else value}\n" for key, value in fields.items())
    return {".github/known-holes.toml": text}


class Repository(unittest.TestCase):
    def expect(self, reasons, main, change=None, action=HERE, us="Ours", **addresses):
        """Main with these files, or a pull request that changes some or takes them away, is red for exactly these reasons, in this order."""
        addresses = {"scanner": f"file://{PLACE}/osv-scanner", "database": f"file://{PLACE}/database", "osv": OSV} | addresses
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
            settings = ["--config=color.ui=always", "--config=grep.lineNumber=true"]  # what a computer can have, and it changes nothing
            git("clone", *settings, f"--depth={ACTION['fetch-depth']}", f"file://{place}", ACTION["path"])
            Path(place, ACTION["path"], "any-folder").mkdir(exist_ok=True)
            ref = "refs/heads/main" if change is None else "refs/pull/1/merge"
            env = {"PATH": f"{PLACE}:{os.environ['PATH']}", "GITHUB_ACTION_PATH": str(action), "GITHUB_REF": ref}
            env["GITHUB_REPOSITORY_OWNER"] = us
            line = " ".join([ACTION["run"], *(f"--{name}={address}" for name, address in addresses.items())])
            cwd = f"{place}/{ACTION['working-directory']}/any-folder"
            done = subprocess.run(["bash", "-c", line], cwd=cwd, env=env, capture_output=True, text=True, check=False)
        found = [line for line in done.stdout.splitlines() if line.startswith("RED: ")]
        self.assertEqual((done.returncode, len(found), done.stderr), (bool(reasons), len(reasons), ""), done.stdout)
        for reason, line in zip(reasons, found, strict=True):
            self.assertIn(reason, line)
        return done.stdout


def fetches(name, tag, end="/tool.tar.gz"):
    """A line that downloads a program. The check looks at its own repository too, so no whole address stands in this file."""
    return f"curl --output tool https://github.com/{name}/releases/" + f"download/{tag}{end}\n"


FLOW = ".github/workflows/x.yml"
TOOL = {FLOW: fetches("example/tool", "v0.3.0")}
KEEPER = {"name": "example/tool", "tags": ["v0.3.0"], "looked_after_by": "Somebody", "reason": "no other one", "last_day": GOOD["last_day"]}


def keepers(*changes):
    """The same for programs, with a good entry for the tool."""
    return entries(*changes, kind="program", good=KEEPER)


def together(*lists):
    """One list with the entries of all these lists."""
    return {".github/known-holes.toml": "".join(text for one in lists for text in one.values())}


class Programs(Repository):
    def test_every_file(self):
        names = [FLOW, "Dockerfile", "a b/action.yml", "a:b/get.sh", "get.sh", "src/get.py", "ü.txt", "ü.bin"]
        names += ["docs.md/get.sh", "MODULE.bazel", "OUR-MODULE.bazel.lock"]  # these are only like the ones that nobody looks at
        files = {name: fetches("caddyserver/caddy", "v2.4.6") for name in names}
        files[".gitattributes"] = "*.bin binary\n*.sh -diff\n"
        hole = "RED: Go github.com/caddyserver/caddy/v2 2.4.6 in {} has a known hole: CVE-2022-28923, GHSA-qpm3-vr34-h8w8, GO-2023-1567"
        self.expect([hole.format(name) for name in sorted(names)], files)

    def test_not_looked_at(self):
        text = fetches("caddyserver/caddy", "v2.4.6") + TOOL[FLOW]
        self.expect(GREEN, dict.fromkeys(["README.md", "docs/a.MD", "b.rst", "c.adoc", "x/MODULE.bazel.lock"], text))

    def test_two_kinds_in_one_file(self):
        text = (fetches("CaddyServer/Caddy", "v2.4.6") + fetches("caddyserver/Caddy", "v2.4.6")).replace("github.com", "GitHub.com")
        text += "# https://github.com/example/other has nothing to do with it: " + fetches("caddyserver/caddy", "v2.5.0-alpha.1")
        text += fetches("caddyserver/caddy", "v2.5.0") + fetches("zizmorcore/zizmor", "v0.9.0") + fetches("zizmorcore/zizmor", "v1.33.1")
        holes = [f"Go github.com/caddyserver/caddy/v2 {version} in {FLOW} has a known hole" for version in ("2.4.6", "2.5.0-alpha.1")]
        self.expect([*holes, f"crates.io zizmor 0.9.0 in {FLOW} has a known hole: CVE-7, TEST-7"], {FLOW: text})

    def test_every_program_of_the_table(self):
        tools = [(*tool.split(" v"), call) for tool, calls in KNOWN.items() for call in calls]
        self.assertEqual({name for name, _, _ in tools}, set(known_holes.programs.TABLE))
        files = {"a.sh": "".join(fetches(name, f"v{version}") for name, version, _ in tools)}
        self.expect([f"RED: {call} {version} in a.sh has a known hole: " for _, version, call in tools], files)

    def test_where_a_tag_ends(self):
        ends = ["/", "", " x", "\t", "\r", '"', "'", "`"]
        files = {f"{number}.sh": fetches("caddyserver/caddy", "v2.4.6", end) for number, end in enumerate(ends)}
        self.expect([f"caddy/v2 2.4.6 in {file} has a known hole" for file in files], files)

    def test_the_order(self):
        files = {"b/Cargo.toml": '[dependencies]\nfine = "1"', "z/Cargo.lock": crate("1.0.0")}
        files["a.sh"] = fetches("mikefarah/yq", "stable") + fetches("caddyserver/caddy", "v2.4.6") + TOOL[FLOW]
        files |= together(keepers({"name": "example/old", "last_day": TODAY - datetime.timedelta(days=1)}), entries())
        reasons = ["b/Cargo.toml names a library", "The entry for the program example/old is over"]
        reasons += ["a.sh downloads example/tool", "a.sh leaves open which version of mikefarah/yq"]
        reasons += ["The entry TEST-1 for crates.io holey in Cargo.lock is for a hole that is not there"]
        self.expect([*reasons, "in z/Cargo.lock has a known hole", "in a.sh has a known hole"], files)

    def test_a_made_lock_file_is_not_one(self):
        files = {"get.sh": fetches("zizmorcore/zizmor", "v1.33.1"), "Cargo.toml": '[dependencies]\nfine = "1"\n'}
        self.expect(["Cargo.toml names a library, but there is no Cargo.lock"], files)

    def test_a_hole_entry_for_a_download(self):
        hole = {"number": "CVE-2022-28923", "kind": "Go", "name": "github.com/caddyserver/caddy/v2", "lock": FLOW, "versions": ["2.4.6"]}
        both = {FLOW: fetches("caddyserver/caddy", "v2.4.6")} | entries(hole)
        self.expect(GREEN, both)
        self.expect(GREEN, {FLOW: both[FLOW]}, both)
        self.expect(["is for a hole that the base does not have there", f"2.4.6 in {FLOW} has a known hole"], {}, both)

    def test_a_program_not_in_the_table(self):
        files = {"a.sh": TOOL[FLOW], "b.sh": TOOL[FLOW]}
        why = " downloads example/tool v0.3.0, and nobody looks after it: programs.py does not know it, and no entry has this tag"
        two = [name + why for name in files]
        self.expect(two, files)
        self.expect(GREEN, files | keepers({"name": "Example/Tool"}))
        self.expect(two, files | keepers({"name": "example/other"}))
        self.expect(two, files | keepers({"tags": ["v0.3.1", "0.3.0", ["v0.3.0"]]}))

    def test_an_entry_and_its_base(self):
        new = FLOW + " downloads example/tool {}. The entry for it is new here. It counts as soon as the base has it"
        update, both = {FLOW: fetches("example/tool", "v0.4.0")}, {"tags": ["v0.3.0", "v0.4.0"]}
        self.expect(GREEN, keepers())  # it may come before its program
        self.expect(GREEN, TOOL, keepers())
        self.expect(GREEN, {"a.sh": TOOL[FLOW]}, {"a.sh": None} | TOOL | keepers())  # the base has it in another file
        self.expect([new.format("v0.3.0")], {}, TOOL | keepers())
        self.expect([new.format("v0.4.0")], TOOL | keepers(), update | keepers({"tags": ["v0.4.0"]}))
        self.expect(GREEN, TOOL | keepers(both), update)
        over = both | {"last_day": TODAY - datetime.timedelta(days=1)}
        self.expect([new.format("v0.4.0")], TOOL | keepers(over), update | keepers(both))

    def test_an_entry_that_is_not_right(self):
        name, days = "The entry for the program example/tool", [TODAY - datetime.timedelta(days=1), TODAY + datetime.timedelta(days=61)]
        bad = [*({field: None} for field in KEEPER), {"reason": " ", "name": "Example/Tool"}, {"tags": "v0.3.0"}]
        bad += [{"last_day": day} for day in (f"{TODAY}T00:00:00", *days)]
        reasons = [f"{name} has nothing usable as {field}" for field in (*KEEPER, "reason", "tags", "last_day")]
        reasons[0] = "The entry for the program without a name has nothing usable as name"
        reasons += [f"{name} is over", f"{name} has a last day that is more than 60 days away", "and nobody looks after it"]
        self.expect(reasons, TOOL | keepers(*bad))

    def test_a_version_left_open(self):
        tags = ["$TAG", "v{VERSION}", "v1.$MINOR", "%s", "", "latest", "v1", "stable-2", "2.x-1", "2026123", "12345678"]
        ends = ["latest/download/tool.tar.gz", "download", "download$FILE"]
        texts = [*(fetches("example/tool", tag) for tag in tags), *(f"https://github.com/example/tool/releases/{end}" for end in ends)]
        files = {f"{number:02}.sh": text for number, text in enumerate(texts)}
        reasons = [f"{file} leaves open which version of example/tool it downloads. Write the whole tag into the address" for file in files]
        files["x.sh"] = "".join(fetches("mikefarah/yq", tag) for tag in ("v{VERSION}", "v4.55.1-$BUILD", "stable", "v4"))
        self.expect([*reasons, *["x.sh leaves open which version of mikefarah/yq it downloads"] * 4], files | keepers({"tags": tags}))
        fixed = ["v0.11", "codeql-bundle-v2.27.7", "nightly-2026-12-31", "20261231", "tool-1_2", "v1-2"]
        self.expect(GREEN, {"a.sh": "".join(fetches("example/tool", tag) for tag in fixed)} | keepers({"tags": fixed}))

    def test_a_version_osv_scanner_does_not_take(self):
        said = self.expect(["osv-scanner could not look at everything"], REPAIRED | {FLOW: fetches("caddyserver/caddy", "v3.0.0")})
        self.assertRegex(said, r" \(0000-\w+ is Cargo\.lock, 0001-\w+ is \.github/workflows/x\.yml\): ")
        self.expect(["about Go github.com/caddyserver/caddy/v2 2.5.0+x for x in HEAD"], {"x": fetches("caddyserver/caddy", "v2.5.0+x")})
        # It takes 1.2 for 1.2.0, and in a Cargo.lock it takes everything. So it is not even asked about these.
        odd = {"mikefarah/yq": ["release-1.2"], "zizmorcore/zizmor": ["2026-12-31", "v1.2.3.4", "v2026.01"]}
        why = "and osv-scanner can only be asked about a version like 1.2.3"
        reasons = [f"{FLOW} downloads {name} {tag}, {why}" for name, tags in odd.items() for tag in tags]
        self.expect(reasons, {FLOW: "".join(fetches(name, tag) for name, tags in odd.items() for tag in tags)})

    def test_a_base_that_nobody_can_look_at(self):
        self.expect(GREEN, TOOL | keepers() | {"Cargo.lock": "[[package"}, REPAIRED)

    def test_a_file_that_git_cannot_read(self):
        with tempfile.TemporaryDirectory(dir=PLACE) as place, contextlib.chdir(place):
            Path("a.sh").write_text(TOOL[FLOW])
            Path("b.sh").write_text("Something else")
            for words in ["init", "--quiet", "--initial-branch=main"], ["add", "--all"], ["commit", "--quiet", "--message=Something"]:
                known_holes.git(*words)
            content, said = known_holes.git("rev-parse", "HEAD:a.sh").strip(), []
            known_holes.git("replace", "HEAD:a.sh", "HEAD:b.sh")  # and still it finds what the commit has
            self.assertEqual([one.file for one in known_holes.programs.find("HEAD", said.append)], ["a.sh"])
            Path(".git/objects", content[:2], content[2:]).unlink()
            self.assertEqual(known_holes.programs.find("HEAD", said.append), [])
            Path("git").write_text("#!/bin/sh\nexit 2\n")  # one that ends without a word
            Path("git").chmod(0o700)
            with mock.patch.dict(os.environ, PATH=place):
                self.assertEqual(known_holes.programs.find("HEAD", said.append), [])
        why = "git could not look for downloads in every file of HEAD: "
        self.assertRegex(said[0], f"^{why}error: .*HEAD:a\\.sh")
        self.assertEqual(said[1:], [f"{why}2"])

    def test_what_it_says(self):
        both = {"tags": ["v0.3.0", "v0.10.0"]}  # as texts they have the other order
        files = {"a": TOOL[FLOW] + fetches("example/tool", "v0.10.0") + fetches("caddyserver/caddy", "v2.5.0")}
        said = self.expect(GREEN, files | {"b": fetches("zizmorcore/zizmor", "v1.2.3")} | keepers(both))
        downloads = "caddyserver/caddy v2.5.0 (a), example/tool v0.10.0 (a), example/tool v0.3.0 (a), zizmorcore/zizmor v1.2.3 (b)"
        commit = re.search(r"(?m)^HEAD \(\w{40}\)", said)[0]
        self.assertIn(f"\n{commit}: 0 libraries in 0 lock files: \n{commit} downloads {downloads}\n", said)
        self.assertIn("\ncrates.io zizmor 1.2.3 in b has nobody any more who looks after it: CVE-8, TEST-8\n", said)
        tool = "OSV has 0 advisories about example/tool v0.10.0, and perhaps it does not know this program. Somebody looks after it"
        self.assertIn(f"\nOSV has 0 advisories about caddyserver/caddy v2.5.0\n{tool}\n", said)
        self.assertIn(f"\nThe entry for the program example/tool is used until {KEEPER['last_day']}. Somebody looks after it\n", said)


class AskedOsv(Repository):
    def test_a_hole_that_no_database_has(self):
        files, keeper = {FLOW: fetches("example/holey", "v1.0.0")}, keepers({"name": "example/holey", "tags": ["v1.0.0"]})
        red = [f"RED: GIT github.com/example/holey v1.0.0 in {FLOW} has a known hole: {one}" for one in ("CVE-9, TEST-9", "TEST-10")]
        self.expect(red, files | keeper)
        hole = {"kind": "GIT", "name": "github.com/example/holey", "lock": FLOW, "versions": ["v1.0.0"]}
        both = together(keeper, entries(hole | {"number": "TEST-9"}, hole | {"number": "TEST-10"}))
        self.expect(GREEN, files | both)
        self.expect(["is new here", *["is for a hole that the base does not have there"] * 2, *red], {}, files | both)
        ASKED.clear()
        said = self.expect(GREEN, files | keeper, both)
        self.assertEqual(ASKED, [("caddyserver/caddy", "v2.4.6"), ("example/holey", "v1.0.0")])  # once for both commits
        self.assertIn("\nOSV has 1 advisories about caddyserver/caddy v2.4.6\nOSV has 3 advisories about example/holey v1.0.0\n", said)

    def test_a_hole_has_one_sentence(self):
        tools = ("caddyserver/caddy", "v2.4.6"), ("caddyserver/caddy", "v2.5.1"), ("example/fork", "v2.4.6")
        files = dict.fromkeys("ab", "".join(fetches(*one) for one in tools))
        files["go.mod"] = "module ours\nrequire github.com/caddyserver/caddy/v2 v2.4.6\n"  # an ordinary lock file with the same library
        holes = [f"Go github.com/caddyserver/caddy/v2 2.4.6 in {file}" for file in ("go.mod", "a", "b")]
        holes += [f"GIT github.com/{name} in {file}" for file in "ab" for name in ("caddyserver/caddy v2.5.1", "example/fork v2.4.6")]
        reasons = [f"RED: {hole} has a known hole: {', '.join(CADDY)}" for hole in holes]
        self.expect(reasons, files | keepers({"name": "example/fork", "tags": ["v2.4.6"]}))

    def test_what_osv_scanner_has_named_already(self):
        hole = known_holes.Hole("Go github.com/caddyserver/caddy/v2", "2.4.6", PurePosixPath("a"), CADDY)
        others = [hole._replace(**other) for other in ({"lock": PurePosixPath("b")}, {"version": "4.6"}, {"library": "Go caddy"})]
        download = known_holes.programs.Download("a", "caddyserver/caddy", "v2.4.6", "caddyserver/caddy")
        with contextlib.redirect_stdout(io.StringIO()):
            found = [len([*known_holes.osv_holes(download, OSV, holes, None)]) for holes in ([hole], others)]
        self.assertEqual(found, [0, 1])  # only the same version in the same file counts

    def test_a_name_with_capital_letters(self):
        reasons = [f"GIT github.com/example/big v1.0.0 in a.sh has a known hole: {number}" for number in ("TEST-11", "TEST-12")]
        self.expect(reasons, {"a.sh": fetches("Example/Big", "v1.0.0")} | keepers({"name": "example/big", "tags": ["v1.0.0"]}))

    def test_when_nothing_is_asked(self):
        ASKED.clear()
        self.expect(["has a known hole"], HOLE, osv="http://127.0.0.1:1/")
        self.expect(["leaves open"] * 2, {"a.sh": fetches("example/tool", "$TAG") + fetches("example/tool", "")} | keepers())
        # A name goes to OSV only when somebody has looked at it: with an entry that is right, and that the pull request still has.
        self.expect(["example/tool is over", "nobody looks after it"], TOOL | keepers({"last_day": TODAY - datetime.timedelta(days=1)}))
        self.expect(["nobody looks after it"], TOOL | keepers({"name": "example/other"}))
        self.expect(GREEN, HOLE | TOOL | together(keepers(), entries()), {FLOW: None} | entries())
        self.assertEqual(ASKED, [])

    def test_a_name_of_our_own_or_left_open(self):
        ASKED.clear()
        names = ["ours/tool", "OURS/other", "/ours/tool", "ours/tool/", "$OWNER/tool", "$REPO", "${{ matrix.tool }}", '" + tool + "']
        files = {f"{number}.sh": fetches(name, "v0.3.0") for number, name in enumerate(names)}
        reasons = [f"{file} downloads {name.lower()} v0.3.0, and nobody looks after it" for file, name in zip(files, names, strict=True)]
        self.expect(reasons, files)
        self.expect(GREEN, files | keepers(*({"name": name} for name in names)))
        self.expect(["GITHUB_REPOSITORY_OWNER does not say which repositories are our own"], TOOL | keepers(), us="")
        self.assertEqual(ASKED, [])

    def test_an_osv_that_does_not_answer(self):
        files = {"a.sh": fetches("caddyserver/caddy", "v2.5.0")}
        self.expect(["could not be fetched completely"], files, osv="http://127.0.0.1:1/")  # nobody is there
        for number, (status, content, _, reason) in enumerate(WRONG):
            with self.subTest(status=status, content=content[:90]):
                self.expect([reason], files, osv=f"{OSV}{number}")


class Holes(Repository):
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
        self.expect(GREEN, HOLE | entries({"versions": ["1.0.0", "1.1.0"]}, {"number": "CVE-1"}))  # what one names, the other need not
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
        lines += ["--no-require-hashes", "--no-r", "--requirem any.txt", "--pre -rany.txt", '--pre "-rany.txt"', "--pre \\-rany.txt"]
        lines += [f"--edit git+{web}", f"-i {web} -r any.txt", "-e ../other", "-e .\\./other", '-e ."."/other']
        lines += ["--pre ${MORE}", "fine==1 ; ${MORE}", "-e ./${MORE}", ".[${MORE}]", "--pre --hash=${MORE}", "fine==1 ; 1 -i x"]
        lines += [f"{word}{web}" for word in ("-i ", "-f", "--index-url ", "--extra-index-url=", "--find-links ", "--trusted-host ")]
        self.expect([f"requirements.txt leaves open what comes with this line: {line}" for line in lines], {"requirements.txt": "# why\r" + "\n".join(lines)})
        fixed = ["-e .", "--editable=./own", ".[more]", "fine==1  # not 2", *(f"{word}requirements/a.txt" for word in words)]
        fixed += ["--pre", "--require-hashes", "--no-binary :all:", "--no-index", "fine==1 --hash=sha256:0"]
        self.expect(GREEN, {"requirements.txt": "\n".join(fixed), "requirements/a.txt": "-c ../requirements.txt"})

    def test_the_encoding_of_requirements(self):
        hidden = "fine==1 # +AAo-holey==1.0.0"  # for pip a line ends in this comment, if it reads the file as UTF-7
        for text, name in ("# coding: utf-7\n", "utf-7"), ("# why\n#coding=UTF-7 coding: utf-8\n", "UTF-7"):
            self.expect([f"cannot be read: ValueError('pip reads it as {name}')"], {"requirements.txt": text + hidden})
        self.expect(GREEN, {"requirements.txt": "# -*- coding: UTF-8 -*-\n# coding: utf8\n# coding: utf-7\n" + hidden})

    def test_a_file_with_the_name_of_a_command(self):
        self.expect(GREEN, REPAIRED | {"any-folder/scan": "", "any-folder/source": ""})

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
        program, asked = {"get.sh": fetches("caddyserver/caddy", "v2.5.0")}, "about Go github.com/caddyserver/caddy/v2 2.5.0 for get.sh in"
        answers = ('"Go"', '"npm"'), ("caddy/v2", "caddy/v3"), ('"packages": [', '"packages": [{"package": {}},')
        more = " + ''.join(done.stderr[:at.start()] + '#' + done.stderr[at.end():] for at in re.finditer(f'(?<= )[0-9]|{scanner.parent}|$', done.stderr, re.M))"
        for files, change, reason, times in (
            (REPAIRED | {"b/go.mod": "module b"}, ".partition('Scanned')[0]", "did not look exactly once at Cargo.lock, b/go.mod in HEAD (", 1),
            (REPAIRED, " * 2", "did not look exactly once at Cargo.lock in HEAD (", 1),
            (program, ".partition('Scanned')[0]", "did not look exactly once at get.sh in HEAD (", 1),
            (program, "; done.stdout = '{\"results\": []}'", asked, 1),
            *((program, f"; done.stdout = done.stdout.replace({old!r}, {new!r})", asked, 1) for old, new in answers),
            (REPAIRED, ".replace('Cargo.lock file', 'other.lock file')", "/other.lock file and found 1 package", 1),
            (every, more, "#", 40),  # each line comes again with a # for one number, for our folder or at its end, and the last # is alone
            ({}, more, "No package sources found#", 1),
        ):
            (PLACE / "known_holes.py").write_text(script.replace("    # For a hole", f"    done.stderr = done.stderr{change}\n    # For a hole"))
            self.assertEqual(self.expect([reason], files, action=PLACE).count(reason), times)
        self.assertFalse((PLACE / "__pycache__").exists())  # nothing stays behind in the folder of the action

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
        lines += [rf"{name} \(\w{{40}}\): 1 libraries in 2 lock files: Cargo.lock, a/Cargo.lock" for name in ("HEAD", r"HEAD\^1")]
        lines += [f"The entry TEST-1 for crates.io holey in Cargo.lock is used until {TODAY + datetime.timedelta(days=60)}", "$"]
        self.assertRegex(self.expect(GREEN, HOLE | {"a/Cargo.lock": ""}, entries()), "^" + "\n".join(lines))
        self.assertEqual(ACTION["persist-credentials"], "false")  # no token stays behind
