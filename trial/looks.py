"""Facts for the third round: looks.py NAME. What a second look at Rust costs, and which files CodeQL has only parsed."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "code-scan"))
import code_scan  # noqa: E402

OVERRIDES = "CODEQL_EXTRACTOR_RUST_OPTION_CARGO_CFG_OVERRIDES"
QLPACK = 'name: ours/looks\nversion: 0.0.1\ndependencies:\n  codeql/rust-all: "*"\n'
RAW = """/**
 * @id ours/raw
 * @kind diagnostic
 */
class Parsed extends @file {
  Parsed() {
    exists(@location_default place |
      diagnostics(_, _, "semantics", _, _, place) and locations_default(place, this, _, _, _, _)
    )
  }

  string toString() { files(this, result) }

  predicate hasLocationInfo(string path, int line, int column, int last, int end) {
    files(this, path) and line = 0 and column = 0 and last = 0 and end = 0
  }
}

from Parsed file
select file, "no crate has it"
"""
SHORT = '/** @id ours/extraction-warnings\n * @kind diagnostic */\nimport codeql.files.FileSystem\nfrom ExtractedFile file where not file.hasSemantics() select file, "no crate has it"\n'
QUERIES = {
    "raw": RAW, "short": SHORT,
    "parsed": '/**\n * @id ours/parsed\n * @name Parsed\n * @kind diagnostic\n */\nimport codeql.files.FileSystem\nfrom ExtractedFile f\nwhere not f.hasSemantics()\nselect f, "only parsed"\n',
    "parsed_rust": '/**\n * @id ours/parsed-rust\n * @name Parsed\n * @kind diagnostic\n */\nimport rust\nfrom ExtractedFile f\nwhere not f.hasSemantics()\nselect f, "only parsed"\n',
    "skipped": '/**\n * @id ours/skipped\n * @name Skipped\n * @kind diagnostic\n */\nimport rust\nfrom ExtractedFile f\nwhere f.isSkippedByCompilation()\nselect f, "skipped"\n',
}
CARGO = '[package]\nname = "small"\nversion = "0.1.0"\nedition = "2021"\n'
HOLE = 'fn main() {\n    let password = std::env::var("PASSWORD").unwrap();\n    println!("the password is {}", password);\n}\n'
LEAK = 'fn NAME() { let password = std::env::var("PASSWORD").unwrap(); println!("NAME {}", password); }\n'
WORLD = """all() true false any() test debug_assertions rust_analyzer miri doc doctest proc_macro overflow_checks ub_checks unix windows tokio_unstable panic="unwind" panic="abort"
target_os="linux" target_os="macos" target_family="unix" target_family="windows" target_arch="x86_64" target_arch="aarch64" target_endian="little" target_endian="big" target_pointer_width="64" target_pointer_width="32"
target_env="gnu" target_env="musl" target_env="" target_vendor="unknown" target_vendor="apple" target_abi="" target_has_atomic="64" target_has_atomic="ptr" target_has_atomic="128" target_has_atomic target_thread_local
target_feature="sse2" target_feature="sse4.2" target_feature="avx2" target_feature="crt-static" relocation_model="pic" feature="extra" feature="default" feature="other" feature="undeclared" feature="serde" feature="once_cell"
""".split()
CASES = {
    "places": {"Cargo.toml": CARGO, "src/main.rs": "mod used;\nmod outer {\n    mod inner;\n}\ninclude!(\"included.rs\");\n#[path = \"odd.rs\"]\nmod another;\nfn main() { used::f(); }\n", "src/used.rs": "pub fn f() {}\n", "src/outer/inner.rs": "", "src/included.rs": "fn g() {}\n",
               "src/odd.rs": "", "src/unused.rs": HOLE, "src/unused_and_empty.rs": "", "tests/one.rs": HOLE, "tests/data/x.rs": HOLE, "tests/common/mod.rs": "", "examples/e.rs": HOLE, ".hidden/x.rs": HOLE, "vendor/x.rs": HOLE, "broken/x.rs": "fn (\n", "src/bin/tool.rs": HOLE,
               "benches/b.rs": HOLE, "empty.rs": "", "other/Cargo.toml": CARGO.replace("small", "other"), "other/src/lib.rs": "#[cfg(test)]\nmod tests;\n#[cfg(not(test))]\nmod real;\n#[cfg(not(feature = \"extra\"))]\nmod without;\n",
               "other/src/tests.rs": "#[test]\nfn t() {}\n", "other/src/real.rs": HOLE, "other/src/without.rs": HOLE},
    "branches": {"Cargo.toml": CARGO + '[features]\nextra = []\n[dependencies]\ncfg-if = "1"\n', "src/main.rs": "".join(LEAK.replace("NAME", name) for name in ("macro_then", "macro_else", "not_then", "not_else", "constant_then", "constant_else", "test_then", "test_else")) + '''
cfg_if::cfg_if! {
    if #[cfg(feature = "extra")] { fn if_then() { let password = std::env::var("PASSWORD").unwrap(); println!("if_then {}", password); } }
    else { fn if_else() { let password = std::env::var("PASSWORD").unwrap(); println!("if_else {}", password); } }
}
macro_rules! without_extra { ($($item:item)*) => { $( #[cfg(not(feature = "extra"))] $item )* } }
without_extra! { fn own_macro() { let password = std::env::var("PASSWORD").unwrap(); println!("own_macro {}", password); } }
fn statement() { let password = std::env::var("PASSWORD").unwrap(); #[cfg(not(feature = "extra"))] println!("statement {}", password); #[cfg(feature = "extra")] println!("statement_with {}", password); }
fn inside() { let password = std::env::var("PASSWORD").unwrap(); if cfg!(feature = "extra") { println!("inside_then {}", password); } else { println!("inside_else {}", password); } }
fn dead() { let password = std::env::var("PASSWORD").unwrap(); if false { println!("dead_then {}", password); } else { println!("dead_else {}", password); } }
fn returns() { let password = std::env::var("PASSWORD").unwrap(); if cfg!(feature = "extra") { return; } println!("after_return {}", password); }
fn main() {
    if cfg!(feature = "extra") { macro_then() } else { macro_else() }
    if cfg!(not(feature = "extra")) { not_then() } else { not_else() }
    if false { constant_then() } else { constant_else() }
    if cfg!(test) { test_then() } else { test_else() }
    statement(); inside(); dead(); returns();
}
'''},
    "warnings": {"Cargo.toml": CARGO + "[features]\nextra = []\n", "src/main.rs": "mod a; mod b; mod c; mod d; mod e; mod f; mod g; mod h; mod i;\nfn main() {}\n",
                 "src/a.rs": "macro_rules! without { ($($item:item)*) => { $( #[cfg(not(feature = \"extra\"))] $item )* } }\nwithout! { fn x() {} }\n", "src/b.rs": "pub fn f() { nobody_has_this!(1); }\n",
                 "src/c.rs": "pub fn f() { let x: i32 = \"a\"; }\n", "src/d.rs": "macro_rules! one { (1) => { 1 } }\npub fn f() -> i32 { one!(2) }\n", "src/e.rs": "pub fn f() { println!(\"{}\"); }\n",
                 "src/f.rs": "pub fn f() { #[cfg(not(feature = \"extra\"))] println!(\"x\"); #[cfg(feature = \"extra\")] println!(\"y\"); }\n", "src/g.rs": "compile_error!(\"no\");\n",
                 "src/h.rs": "#[cfg(not(test))]\ncompile_error!(\"no\");\npub fn f() {}\n", "src/i.rs": "macro_rules! nothing { ($($t:tt)*) => {} }\nnothing! { a b c }\npub fn f() {}\n"},
    "world": {"Cargo.toml": CARGO + '[features]\ndefault = []\nextra = []\nother = ["dep:serde"]\n[dependencies]\nserde = { version = "1", optional = true }\nonce_cell = { version = "1", optional = true }\n',
              "src/main.rs": "".join(f"#[cfg({one})]\n" + LEAK.replace("NAME", f"holds_{number}") for number, one in enumerate(WORLD)) + "fn main() {\n" + "".join(f"    #[cfg({one})]\n    holds_{number}();\n" for number, one in enumerate(WORLD)) + "}\n"},
}


def pack(place):
    folder = place / "ours"
    folder.mkdir()
    (folder / "qlpack.yml").write_text(QLPACK)
    for name, text in QUERIES.items():
        (folder / f"{name}.ql").write_text(text)
    return folder


def timed(name, call, *words):
    begin = time.monotonic()
    try:
        return call(*words)
    except code_scan.Bad as why:
        print(f"    {name}: {why.args}", flush=True)
    finally:
        print(f"    {name}: {time.monotonic() - begin:.0f} seconds", flush=True)


def look_once(program, place, source, name, overrides, queries):
    """The suite alone, and with each query in one call, each with a database that is new to it."""
    base, answer = place / f"{name}-base", place / f"{name}.sarif"
    os.environ[OVERRIDES] = overrides
    timed(f"{name}: create", code_scan.run_codeql, program, "rust", "create", base, "--language=rust", "--build-mode=none", f"--source-root={source}")
    suite = "codeql/rust-queries:codeql-suites/rust-security-extended.qls"
    for number, more in enumerate(([], [queries[0]], [queries[1]], [])):
        subprocess.run(["cp", "-r", base, f"{base}-{number}"], check=True)
        words = "the suite", *(one.stem for one in more)
        timed(f"{name}: analyze with {words}", code_scan.run_codeql, program, "rust", "analyze", f"{base}-{number}", suite, *more, "--format=sarif-latest", f"--output={place / f'{name}-{number}.sarif'}")


def look(program, place, source, name, overrides, queries=()):
    """One look at Rust with one setting."""
    base, answer = place / f"{name}-base", place / f"{name}.sarif"
    os.environ[OVERRIDES] = overrides
    timed(f"{name}: create", code_scan.run_codeql, program, "rust", "create", base, "--language=rust", "--build-mode=none", f"--source-root={source}")
    suite = "codeql/rust-queries:codeql-suites/rust-security-extended.qls"
    timed(f"{name}: analyze", code_scan.run_codeql, program, "rust", "analyze", base, suite, "--format=sarif-latest", f"--output={answer}")
    for query in queries:
        timed(f"{name}: analyze with {query.stem}", code_scan.run_codeql, program, "rust", "analyze", base, query, "--rerun", "--format=sarif-latest", f"--output={answer.with_suffix('.' + query.stem)}")
    return answer


def tell(answer, only=None):
    notes = json.loads(answer.read_bytes())["runs"][0]["invocations"][0]["toolExecutionNotifications"]
    names = {}
    for note in notes:
        where = (note.get("locations") or [{}])[0].get("physicalLocation", {}).get("artifactLocation", {}).get("uri", "(no place)")
        names.setdefault(note["descriptor"]["id"], set()).add(unquote(where))
        if note["descriptor"]["id"].endswith(("/extraction-warnings", "/extraction-errors")) and only is None:
            print(f"    {answer.name}: says of {unquote(where)}: {note['message'].get('text', '')[:300]!r}")
    for name, paths in sorted(names.items()):
        if only is None or name.startswith(only):
            print(f"    {answer.name}: {name}: {len(paths)}: {sorted(paths)[:60]}")
    read, broken, findings = code_scan.read_answer(answer)
    print(f"    {answer.name}: read {len(read)}, broken {sorted(broken)}, findings {len(findings)}")
    for key, line, message in findings:
        print(f"        {key[2]}:{line} {key[1]} {key[3]} {message[:110]}")


def make(folder, files):
    for path, text in files.items():
        Path(folder, path).parent.mkdir(parents=True, exist_ok=True)
        Path(folder, path).write_text(text)
    git = ["git", "-C", folder, "-c", "user.name=x", "-c", "user.email=x@example.com"]
    for words in ["init", "-q", "-b", "main"], ["add", "--all", "--force"], ["commit", "-q", "-m", "x"]:
        subprocess.run([*git, *words], check=True)


name = sys.argv[1]
with tempfile.TemporaryDirectory() as folder:
    place = Path(folder)
    program = timed("fetch", code_scan.fetch, code_scan.BUNDLE, code_scan.CHECKSUM, place)
    if name == "library":
        packs = place / "codeql" / "qlpacks" / "codeql"
        for pattern in "rust-all/*/codeql/files/FileSystem.qll", "rust-all/*/codeql/rust/Diagnostics.qll", "rust-queries/*/queries/diagnostics/Extract*.ql":
            for file in sorted(packs.glob(pattern)):
                print(f"=== {file.relative_to(packs)}\n{file.read_text()}")
        print((place / "codeql" / "rust" / "codeql-extractor.yml").read_text())
        for file in sorted(packs.glob("rust-all/*/codeql/rust/controlflow/internal/Completion.qll")):
            print(f"=== {file.relative_to(packs)}\n{file.read_text()}")
        sys.exit()
    if name in CASES:
        copy = place / "small"
        copy.mkdir()
        make(copy, CASES[name])
        if name == "world":
            print(dict(enumerate(WORLD)))
    else:
        copy = HERE.parent / "copy"
    os.chdir(copy)
    code_scan.copy_head(place / "source")
    ours = pack(place)
    queries = [ours / f"{one}.ql" for one in QUERIES]
    settings = {"one": "debug_assertions,-rust_analyzer"}
    if name == "looks-together":
        begin = time.monotonic()
        started = []
        for word, overrides in settings.items():
            started.append(threading.Thread(target=look, args=(program, place, place / "source", word, overrides)))
            started[-1].start()
            time.sleep(1)  # the variable stands in the environment of this process
        for one in started:
            one.join()
        print(f"both together: {time.monotonic() - begin:.0f} seconds")
    else:
        for word, overrides in settings.items():
            look_once(program, place, place / "source", word, overrides, queries)
    for file in sorted(place.glob("*.sarif")):
        tell(file)
    for file in sorted(place.glob("*.parsed*")) + sorted(place.glob("*.skipped")):
        tell(file, "ours/")
