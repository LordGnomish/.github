"""Is the check red when it should be, and for exactly this reason? played.py says how the played osv-scanner is told what to do."""

import datetime
import json
import socket
import threading
from pathlib import Path

from played import LIST, SCANNER, TODAY, Played, cargo, day, entry, npm, sha256

GOOD = "Apache-2.0,MIT,MIT-0,BSD-2-Clause,BSD-3-Clause,ISC,Zlib,0BSD,CC0-1.0,Unlicense,Unicode-3.0,BSL-1.0,MPL-2.0"
WORDS = ["scan", "source", "--all-packages", "--allow-no-lockfiles", f"--licenses={GOOD}", "--format=json", "--verbosity=info"]
STRANGE = "Cargo.lock: strange 1.0.0 has the licence GPL-3.0-only, and that is not on the list"
GO = f"go.mod: nobody looks at the licences in such a file yet. Its SHA-256 is {sha256('module any')}"
LAST = f"osv-scanner 2.8.1, SHA-256 {sha256(SCANNER)}"
FINE = {"Cargo.lock": cargo("fine")}
ONE = "Cargo.lock: 1 libraries, MIT 1"


class TheLockFiles(Played):
    def test_each_kind_of_lock_file(self):
        web = {"": {"name": "ours", "version": "1"}, "node_modules/part": {"resolved": "own/part", "link": True}}
        web |= {"node_modules/a": npm("a"), "node_modules/b/node_modules/a": npm("a"), "node_modules/@b/a": npm("@b/a")}
        web |= {"node_modules/b": {"name": "real"} | npm("real"), "node_modules/b/node_modules/c": {"version": "1", "inBundle": True}}
        web["node_modules/b/node_modules/c/node_modules/@d/e"] = {"version": "1", "inBundle": True}
        text = "--index-url https://pypi.org/simple\n-i https://pypi.org/simple/  # why\n--require-hashes\n"
        text += "Big_and..Small == 1.0 \\\n    --hash=sha256:a \\\n    --hash=sha256:b  # via\nmore[a, b]==2.0+cpu ; python_version > '3'\n"
        copies = dict.fromkeys(("a/package-lock.json", "b/npm-shrinkwrap.json"), json.dumps({"packages": web}))
        copies |= {"c/Cargo.lock": cargo("fine") + cargo("good", source="sparse+https://index.crates.io/"), "constraints.txt": "fine==1"}
        copies |= {"dev-requirements.txt": "\n-c ./constraints.txt\n-e .\n-e own/part[more]\nfine==1\n", "requirements.txt": text}
        copies |= {"requirements/any.txt": "fine==1", "sub/requirements-all.txt": "\n--pre -r ../requirements.txt\n--editable ../own"}
        files = dict(copies)  # only a -r at the beginning of a line is not in a copy: osv-scanner would look there for the file behind it
        files["dev-requirements.txt"] = "-r requirements.txt" + files["dev-requirements.txt"]
        files["sub/requirements-all.txt"] = "  -r \\\n  ../requirements/any.txt" + files["sub/requirements-all.txt"]
        said = [f"{path}: {number} libraries, MIT {number}" for path, number in zip(files, (5, 5, 2, 1, 1, 2, 1), strict=False)]
        self.expect([], files, said=[*said, "sub/requirements-all.txt: 0 libraries", LAST])
        [[words, texts]] = self.calls
        folders = {Path(word.removeprefix("--lockfile=")).parent for word in words[7:]}
        self.assertEqual((words[:7], len(folders), texts), (WORDS, 8, [*copies.values()]))

    def test_a_library_from_somewhere_else(self):
        places = {"any": "https://example.com/any.tgz", "git": "git+ssh://git@example.com:X/Git.git#1", "file": "file:vendor/file.tgz"}
        places |= {"namesake": "https://registry.npmjs.org/other/-/other-1.tgz", "older": "https://registry.npmjs.org/older/-/older-0.tgz"}
        web = {f"node_modules/{name}": {"version": "1", "resolved": where} for name, where in places.items()}
        web |= {f"node_modules/{name}": {"version": "1", "inBundle": True} for name in ("top", "any/node_modules/inside")}
        web |= {"": {"name": "ours"}, "own/part": {"version": "1"}, "node_modules/twice": {"version": "1", "resolved": "x"}}
        web |= {f"node_modules/{key}": npm(key.split("/")[-1]) for key in ("a", "a/node_modules/twice", "a/node_modules/again")}
        web |= {"node_modules/again": {"version": "1", "resolved": "y"}, "node_modules/twice/node_modules/any": npm("any", version="2")}
        web["node_modules/a/node_modules/own"] = {"version": "1", "inBundle": True, "resolved": "z"}
        places |= {"inside": places["any"], "twice": "x", "again": "y", "own": "z"}
        places |= dict.fromkeys(("part", "top"), "the lock file has no address")
        fork = "git+https://example.com/fork#1"
        files = {"Cargo.lock": cargo("fine") + cargo("fork", source=fork), "package-lock.json": json.dumps({"packages": web})}
        names = {f"package-lock.json: {name} 1": where for name, where in places.items()} | {"Cargo.lock: fork 1.0.0": fork}
        reasons = [f"{name} comes from somewhere else ({where}), so nobody knows its licence" for name, where in names.items()]
        said = ["Cargo.lock: 2 libraries, MIT 1, UNKNOWN 1", "package-lock.json: 13 libraries, MIT 2, UNKNOWN 11", LAST]
        self.expect(reasons, files, said=said)
        text = entry(name="fork", licence=f"UNKNOWN, from {fork}")
        for name, where in places.items():
            text += entry(lock="package-lock.json", name=name, version="1", licence=f"UNKNOWN, from {where}")
        self.expect([], files | {LIST: text}, said=said)

    def test_an_entry_for_another_place(self):
        """The fork moves to another commit and keeps its version. Neither its old entry nor one without a place is for it."""
        old, new = "git+https://example.com/fork#1", "git+https://example.com/fork#2"
        reason = f"Cargo.lock: fork 1.0.0 comes from somewhere else ({new}), so nobody knows its licence"
        for licence in (f"UNKNOWN, from {old}", "UNKNOWN"):
            with self.subTest(licence=licence):
                waits = f"{LIST}: the entry for Cargo.lock fork 1.0.0 {licence} waits until {TODAY}"
                files = {"Cargo.lock": cargo("fork", source=new), LIST: entry(name="fork", licence=licence)}
                self.expect([reason], files, said=[waits, "Cargo.lock: 1 libraries, UNKNOWN 1", LAST])

    def test_one_library_and_none(self):
        files = FINE | {"a/Cargo.lock": cargo(), "b/Cargo.lock": "", "requirements.txt": "# nothing"}
        self.expect([], files, said=[ONE, *(f"{path}: 0 libraries" for path in list(files)[1:]), LAST])
        self.expect([], {"Cargo.lock": ""}, said=["Cargo.lock: 0 libraries", LAST])

    def test_no_lock_file(self):
        names = "README.md", "notes.txt", "requirements/more/any.txt", "requirements.in", "Cargo.lock.old", "old-go.mod"
        self.expect([], dict.fromkeys(names, "any"), said=["no lock file, so no library"], address="file:///nothing/there")

    def test_every_other_file(self):
        names = "Package.resolved go.mod uv.lock poetry.lock Pipfile.lock pdm.lock pnpm-lock.yaml yarn.lock bun.lock bun.lockb".split()
        names += "composer.lock Gemfile.lock gradle.lockfile packages.lock.json pubspec.lock mix.lock package.lock flake.lock".split()
        files = {f"any/{name}": f"{name} content" for name in [*names, "MODULE.bazel.lock"]}
        reasons = [GO.replace("go.mod", path).replace(sha256("module any"), sha256(text)) for path, text in files.items()]
        self.expect(reasons, files, said=[], address="file:///nothing/there")

    def test_a_lock_file_that_cannot_be_read(self):
        source = '[[package]]\nsource = "any"\n'
        crates = [b"\xff", "[[package", "package = 5", "[package]\nname = 'a'", f"{source}name = 'a'", f"{source}name = ''\nversion = '1'"]
        webs = ["{", "[]", '{"dependencies": {}}', '{"packages": []}', '{"packages": {"a": "1"}}', '{"packages": {"a": {}}}']
        webs += ['{"packages": {"a": {"version": "1", "name": 5}}}', "[" * 99999]
        files = {f"{number}/Cargo.lock": text for number, text in enumerate([*crates, "a = " + "[" * 5000])}
        files |= {f"{number}/package-lock.json": text for number, text in enumerate(webs)} | {"requirements.txt": b"\xff"}
        self.expect([f"{path} cannot be read: …" for path in files], files | FINE, said=[ONE, LAST])

    def test_requirements_that_leave_something_open(self):
        lines = ["six", "six>=1.0", "six==1.*", "six==v1.0", "six==1.0,<2", "six===1.0", "six==1.0 1", "six @ https://example.com", "./own"]
        reasons = [f"requirements.txt: the line {line!r} leaves the version open" for line in lines]
        others = ["-r a.txt", "-c a.txt", "--requirement=any.txt", "-r ../requirements.txt", "--constraint https://example.com/a.txt"]
        others += ["--pre -r a.txt", "--pre '-r' a.txt", "--requirem a.txt", "--cons=a.txt", "-r requirements.txt -r a.txt"]  # for pip, too
        others += ["-e git+https://example.com/six#egg=six", "-e ../own", "-e /own", "-e own -e ..", "--pre --edit=https://example.com"]
        others += ["-e ..[more]", "-r=requirements.txt", "-i https://example.com", "--index-url=http://pypi.org/simple", "-f ./wheels"]
        others += ["--extra-index-url https://pypi.org/simple/x", "--no-index --find-links own"]
        others += ["--ex https://example.com", "--py=https://example.com"]
        reasons += [f"requirements.txt: the line {line!r} brings something at which nobody looks" for line in others]
        files = FINE | {"requirements.txt": "\n".join([*lines, *others, "strange==1"]), "requirements/any.txt": ""}
        self.expect(reasons, files, said=[ONE, "requirements/any.txt: 0 libraries", LAST])


class TheAnswer(Played):
    def test_what_does_not_fit(self):
        wrong = {"never-seen": ["osv-scanner has to look at it once, and it says so 0 times"]}
        wrong["seen-twice"] = ["osv-scanner has to look at it once, and it says so 2 times"]
        wrong["one-less"] = ["2 libraries stand in it, and osv-scanner has found 1"]
        wrong["one-more"] = ["2 libraries stand in it, and osv-scanner has found 3"]
        wrong["left-out"] = ["left-out 1.0.0 stands in it, and osv-scanner says nothing about it"]
        wrong["with-a-ghost"] = [r"osv-scanner names gh\nRED: o\x1b[31mst 1, and it does not stand in it"]
        wrong["named-twice"] = ["osv-scanner names named-twice 1.0.0 2 times"]
        wrong["newer"] = ["newer 1.0.0 stands in it, and osv-scanner says nothing about it"]
        wrong["newer"] += ["osv-scanner names newer 9.9.9, and it does not stand in it"]
        reasons = [f"{name}/Cargo.lock: {why}" for name, whys in wrong.items() for why in whys]
        self.expect(reasons, FINE | {f"{name}/Cargo.lock": cargo(name, "strange") for name in wrong}, said=[ONE, LAST])

    def test_an_end_that_is_not_right(self):
        for code in 2, 127:
            reason = f"osv-scanner ended with {code}, and only 0 or 1 is right"
            self.expect([reason], {"Cargo.lock": cargo("left-out", "strange", f"ends-with-{code}")}, said=[])
        self.expect(["osv-scanner has not ended after 300 seconds"], {"Cargo.lock": cargo("slow")}, said=[], fast=True)

    def test_an_answer_that_is_not_right(self):
        package = '{"package": {"name": "fine", "version": "1.0.0"}, "licenses": ["MIT"]}'
        good = f'{{"results": [{{"source": {{"path": "COPY"}}, "packages": [{package}]}}]}}'
        self.expect([], FINE, said=[ONE, LAST], ANSWER=good)
        changes = [('"results": [', '"results": {}, "x": ['), ('"results"', '"x"'), ('"packages": [', '"packages": {}, "x": [')]
        changes += [('{"path": "COPY"}', '"COPY"'), ('"fine"', "5"), ('"1.0.0"', "null"), ('["MIT"]', '"MIT"'), ('["MIT"]', "[5]")]
        changes += [('["MIT"]', "null"), ('"licenses"', '"license_violations": "", "licenses"')]
        for answer in [*(good.replace(*change) for change in changes), "", good[:-1], good + good, "[]", "null", "[" * 99999, b"\xff"]:
            with self.subTest(answer=answer[:130]):
                self.expect(["osv-scanner did not answer in its form: …"], FINE, said=[], ANSWER=answer)

    def test_something_that_nobody_knows(self):
        reasons = ["osv-scanner says: extraction failed on ## [group]something"]
        reasons += ["osv-scanner names a file that nobody has asked about: /somewhere/else"]
        self.expect(reasons, {"Cargo.lock": cargo("talking", "with-a-file")}, said=["Cargo.lock: 2 libraries, MIT 2", LAST])

    def test_a_licence_that_is_not_good(self):
        reasons = [f"Cargo.lock: nobody knows the licence of {name} 1.0.0" for name in ("unknown", "empty", "without")]
        reasons += [STRANGE, STRANGE.replace("strange", "half-good"), "a/Cargo.lock: nobody knows the licence of unknown 1.0.0"]
        reasons += [STRANGE.replace("strange", "mixed").replace("GPL", "MIT AND GPL")]
        files = {"Cargo.lock": cargo("unknown", "empty", "without", "fine", "mixed", "half-good", "strange")}
        said = ["Cargo.lock: 7 libraries, GPL-3.0-only 2, MIT 2, MIT AND GPL-3.0-only 1, UNKNOWN 3", "a/Cargo.lock: 1 libraries, UNKNOWN 1"]
        self.expect(reasons, files | {"a/Cargo.lock": cargo("unknown")}, said=[*said, LAST])

    def test_a_licence_about_which_osv_scanner_is_quiet(self):
        reasons = [STRANGE.replace("strange", "quiet"), STRANGE.replace("strange", "nearly").replace("GPL-3.0-only", "MIT-Modern-Variant")]
        said = ["Cargo.lock: 3 libraries, (GPL-3.0-only OR MIT) 1, GPL-3.0-only 1, MIT-Modern-Variant 1", LAST]
        self.expect(reasons, {"Cargo.lock": cargo("quiet", "nearly", "either")}, said=said)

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
            for address in "file:///nothing/there", f"http://127.0.0.1:{server.getsockname()[1]}":  # the second one is cut off
                self.expect([f"{address} could not be fetched: …"], FINE, said=[], address=address)


class TheExceptions(Played):
    def test_first_the_entry_and_then_the_library(self):
        strange = {"Cargo.lock": cargo("strange", "without"), "go.mod": "module any"}
        excused = {LIST: entry() + entry(name="without", licence="UNKNOWN") + entry("file")}
        for main, change in (excused, strange), (strange | excused, {}), (strange | excused, None):
            self.expect([], main, change, said=["Cargo.lock: 2 libraries, GPL-3.0-only 1, UNKNOWN 1", LAST])
        reasons = [STRANGE, "Cargo.lock: nobody knows the licence of without 1.0.0", GO]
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
        self.expect([STRANGE, GO.replace(sha256("module any"), sha256("module any\n"))], files, said=said)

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
        self.expect(reasons, files, said=[*said, "Cargo.lock: 2 libraries, GPL-3.0-only 2, MIT 1", LAST])

    def test_a_list_that_is_not_right(self):
        changes = {"more": "x"}, {"reason": None}, {"reason": " "}, {"version": 1}, {"licence": ""}
        changes += {"waits_until": str(TODAY)}, {"waits_until": datetime.datetime(2027, 1, 20)}
        texts = ["[[other]]", *(entry(name="other", **change) for change in changes), entry("file", sha256=None), entry("file", path=" ")]
        texts += [entry("file") * 2, entry(reason="Another one."), entry(waits_until=day(1))]
        texts = [entry() + text for text in texts]  # the first one is right, and it does not count either
        for text in [*texts, "[[library", "library = 5", "[library]", "library = [5]", "a = " + "[" * 5000, b"\xff"]:
            with self.subTest(text=text[-130:]):
                self.expect([f"{LIST} is not right: …", STRANGE], {"Cargo.lock": cargo("strange"), LIST: text})
