"""Tests for rust.py: which code CodeQL leaves out, and what cargo starts while CodeQL looks."""
import hashlib
import shutil
import tempfile
from pathlib import Path

import rust
from played import HERE
from played import LIST
from played import Played
from played import days
from played import entry

PYTHON, RUST = (f"{language}: 1 files, 0 findings, 0 seconds" for language in ("python", "rust"))
NEW = ". The entry for it is new here. It counts as soon as the base has it"
PULL = "refs/pull/7/merge"
SEEN = """test debug_assertions unix true not(windows) not(miri) not(doc) not(doctest) not(rust_analyzer) not(false) all() feature="x"
target_os="linux" target_family="unix" target_env="gnu" target_arch="x86_64" target_endian="little" target_pointer_width="64"
panic="unwind" not(target_os="macos") not(panic="abort") any(web,test) any(windows,unix,) all(test,not(all(unix,windows)))""".split()
HIDDEN = """not(test) not(feature="x") windows target_os="macos" web not(web) any() not() any(web,windows) not(any(web,windows))
not(all(web,test)) all(unix,windows) all(unix,web) version("1.80") not(version("1.80")) target_os x="y" not(x="y") $a""".split()


def used(what):
    return f"{LIST}: the entry for {what} is used: It has to be."


class WhatIsLeftOut(Played):
    def test_every_condition(self):
        for condition in SEEN:
            self.assertEqual(rust.hidden(f"#[cfg({condition})]"), {}, condition)
        for condition in HIDDEN:
            self.assertEqual(rust.hidden(f"\n#[cfg({condition})]"), {f"cfg({condition})": 2}, condition)

    def test_where_a_condition_can_stand(self):
        for text in "#![cfg(web)]", "# [ cfg (\n    web\n) ]", "#[cfg_attr(test, cfg(web))]", "x(); #[cfg(web)] y();":
            self.assertEqual(rust.hidden(f"#[cfg(test)]\n{text}\n#[cfg(web)]"), {"cfg(web)": 2}, text)
        for name in "cfg_if", "cfg_match", "cfg_select":
            self.assertEqual(rust.hidden(f"{name}! {{ test => {{}} }} {name} !"), {name: 1})
        for text in "x.cfg(web); cfg!(web); use cfg_if::cfg_if;", '#[cfg_attr(web, path = "x.rs")]', '#[cfg_attr(web, doc(cfg(test)))]':
            self.assertEqual(rust.hidden(text), {}, text)

    def test_a_condition_that_is_too_long_or_that_ends_too_early(self):
        for number, is_hidden in (300, False), (400, True):
            self.assertEqual(bool(rust.hidden(f"#[cfg(all({'unix,' * number}))]")), is_hidden)
        for text in "cfg(", "cfg(test", "cfg(all(test)", "cfg(a=":
            self.assertEqual(rust.hidden(f"#[{text}"), {text: 1})

    def test_the_sentence_and_its_entry(self):
        code = b"fn a() {}\n#[cfg(not(test))]\nfn b() {}\n#[cfg(windows)]\nfn c() {}\n#[cfg( not( test ) )]\nfn d() {}\n// \xff"
        self.commit({"a.rs": code, "a.py": "# #[cfg(web)]"})
        red = [f"RED: a.rs:{line} CodeQL leaves out what stands behind cfg({what})" for line, what in ((2, "not(test)"), (4, "windows"))]
        self.assertEqual(self.start(), [*red, PYTHON, RUST])
        self.commit({LIST: entry("hidden", "a.rs", "cfg(not(test))")})
        self.assertEqual(self.start(), [red[1], used("a.rs cfg(not(test))"), PYTHON, RUST])
        self.assertEqual(self.start(ref=PULL), [red[0] + NEW, red[1], PYTHON, RUST])

    def test_a_file_that_was_not_read_or_only_by_half(self):
        self.commit({"a.rs": "one"})
        one, two = (hashlib.sha256(text).hexdigest() for text in (b"one", b"two"))
        half, red, end = "rust/diagnostics/extraction-warnings", "RED: CodeQL has not read a.rs", f". Its SHA-256 is {one}"
        plans = [({"unread": ["a.rs"]}, ""), ({"notes": [[half, "a.rs", "half"]]}, ": half"), ({"lonely": ["a.rs"]}, ": no crate has it")]
        self.assertEqual([self.start(plan) for plan, _ in plans], [[red + why + end, RUST] for _, why in plans])
        self.commit({LIST: entry("unread", "a.rs", one)})
        self.assertEqual([self.start(plan) for plan, _ in plans], [[used(f"a.rs {one}"), RUST]] * 3)
        self.assertEqual(self.start(plans[2][0], ref=PULL), [red + plans[2][1] + end + NEW, RUST])
        worse = {"notes": [[half, "a.rs"], ["rust/diagnostics/extraction-errors", "a.rs", "it ends too early"]]}
        waits = f"{LIST}: the entry for a.rs {one} waits until {days(10)}"
        self.assertEqual(self.start(worse), [f"{red}: it ends too early", waits, RUST])
        self.commit({"a.rs": "two"})
        self.assertEqual(self.start(plans[0][0], ref=PULL), [f"{red}. Its SHA-256 is {two}", waits, RUST])

    def test_nothing_is_left_beside_the_program(self):
        shutil.copytree(HERE, self.outside / "here", ignore=shutil.ignore_patterns("__pycache__"))
        self.commit({"a.py": ""})
        self.assertEqual(self.start(check=self.outside / "here" / "code_scan.py"), [PYTHON])
        self.assertFalse((self.outside / "here" / "__pycache__").exists())

    def test_the_words_for_codeql(self):
        self.commit({"a.rs": "", "b.py": ""})
        self.start()
        python, _, create, analyze = self.asked()
        self.assertEqual(analyze["words"][4], str(Path(create["words"][2]).with_name("rust-ours") / "question.ql"))
        self.assertEqual((len(python["words"]), len(create["words"]), len(analyze["words"])), (7, 7, 8))
        name = "CODEQL_EXTRACTOR_RUST_OPTION_CARGO_CFG_OVERRIDES"
        self.assertEqual({one["environment"][name] for one in self.asked()}, {"debug_assertions,-rust_analyzer"})


class WhatRuns(Played):
    def starts(self, files, expected):
        """Which of these files cargo starts, or can start."""
        with tempfile.TemporaryDirectory() as folder:
            for path, text in files.items():
                Path(folder, path).parent.mkdir(parents=True, exist_ok=True)
                Path(folder, path).write_bytes(text if isinstance(text, bytes) else text.encode())
            self.assertEqual(rust.started(list(files), Path(folder)), sorted(expected), files)

    def test_a_build_script(self):
        others = dict.fromkeys(("build.rs", "in/build.rs", "in/tools/make.rs", "in/src/build.rs"), "")
        cases = {"": ["in/build.rs"], "build = true": ["in/build.rs"], "build = false": [], 'build = "build.rs"': ["in/build.rs"]}
        cases |= {'build = "tools/make.rs"': ["in/tools/make.rs"], 'build = "../build.rs"': ["build.rs"]}
        cases |= {'build = "gone.rs"': ["in/Cargo.toml"], 'build = ["a.rs"]': ["in/Cargo.toml"]}
        for build, expected in cases.items():
            for package in "[package]", "[project]":
                self.starts(others | {"in/Cargo.toml": f"{package}\n{build}"}, expected)
        several = "Cargo.toml", "build.rs", "x/Cargo.toml", "x/my-build.rs", "x/build.rs/x.md", "y/Cargo.toml", "y/build.rs"
        self.starts(dict.fromkeys(several, ""), ["build.rs", "y/build.rs"])

    def test_a_macro(self):
        files = dict.fromkeys(("in/src/lib.rs", "in/src/deep/x.rs", "in/build.rs", "in/x.md", "into/lib.rs", "src/lib.rs"), "")
        for words in "proc-macro = true", "proc_macro = true", 'crate-type = ["proc-macro"]':
            its = ["in/Cargo.toml", "in/build.rs", "in/src/deep/x.rs", "in/src/lib.rs"]
            self.starts(files | {"in/Cargo.toml": f"[lib]\n{words}"}, its)
            self.starts({"Cargo.toml": f"[lib]\n{words}", "src/lib.rs": ""}, ["Cargo.toml", "src/lib.rs"])
        self.starts({"Cargo.toml": "[lib]\nproc-macro = false\n[features]\nproc-macro = []", "src/lib.rs": ""}, [])

    def test_what_nobody_can_read_and_settings_that_can_name_a_program(self):
        for text in "no toml", "lib = 1\npackage = 1", "[lib]\nx = 2027-01-20", b"\xff":
            self.starts({"Cargo.toml": text, "build.rs": ""}, ["Cargo.toml"])
        settings = ".cargo/config", "in/.cargo/config.toml", "rust-project.json"
        self.starts(dict.fromkeys([*settings, ".cargo/x.toml", "config.toml", "x.json"], ""), settings)

    def test_the_sentence_and_its_entry(self):
        one, two = (hashlib.sha256(text).hexdigest() for text in (b"one", b"two"))
        red = "RED: build.rs runs while CodeQL looks, so its answer proves nothing. Its SHA-256 is "
        self.commit({"Cargo.toml": "", "build.rs": "one", "a.py": ""})
        self.assertEqual((self.start(), {asked["language"] for asked in self.asked()}), ([red + one, PYTHON], {"python"}))
        self.commit({LIST: entry("runs", "build.rs", one)})
        self.assertEqual(self.start(ref=PULL), [red + one + NEW, PYTHON])
        self.assertEqual(self.start(), [used(f"build.rs {one}"), PYTHON, RUST])
        self.commit({"build.rs": "two"})
        self.assertEqual(self.start(ref=PULL), [red + two, PYTHON])

    def test_without_rust_nobody_starts_cargo(self):
        self.commit({"Cargo.toml": "no toml", ".cargo/config.toml": "", "a.py": "", LIST: entry("runs", "x", "y", wait=-1)})
        self.assertEqual(self.start(), [f"RED: {LIST}: the entry for x y is not needed. Delete it", PYTHON])

    def test_a_private_repository(self):
        old = "".join(entry(kind, "x", "y", wait=-1) for kind in ("runs", "hidden", "unread"))
        self.commit({"Cargo.toml": "", "build.rs": "#[cfg(web)]", LIST: old + entry("elsewhere", "rust")})
        why = "CodeQL did not look, because this repository is private, and it may only look at public code"
        self.assertEqual(self.start(event='{"repository": {"private": true}}'), [used("rust"), why])
