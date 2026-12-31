"""The program as it is, with the real CodeQL: last.py NAME. Each step is one more commit of a small repository, or of a copy."""
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECK = HERE.parent / "code-scan" / "code_scan.py"
MARKS = Path("/tmp/marks")
LIST = ".github/code-scan.toml"
PULL = "refs/pull/1/merge"
CARGO = '[package]\nname = "small"\nversion = "0.1.0"\nedition = "2021"\n'
HOLE = 'fn main() {\n    let password = std::env::var("PASSWORD").unwrap();\n    println!("the password is {}", password);\n}\n'
LEAK = 'fn NAME() { let password = std::env::var("PASSWORD").unwrap(); println!("NAME {}", password); }\n'
MARK = 'std::fs::create_dir_all("/tmp/marks").unwrap(); std::fs::write("/tmp/marks/NAME", "x").unwrap();'
BUILD = "fn main() {\n    " + MARK.replace("NAME", "build.rs") + "\n}\n"
MACRO = "extern crate proc_macro;\n#[proc_macro]\npub fn number(_: proc_macro::TokenStream) -> proc_macro::TokenStream {\n    " + MARK.replace("NAME", "macro") + '\n    "42".parse().unwrap()\n}\n'
MACROS = CARGO.replace("small", "ours") + "[lib]\nproc-macro = true\n"
SCRIPT = "#!/bin/sh\nmkdir -p /tmp/marks\necho x >> /tmp/marks/NAME\n"
WRAPPER = '[build]\nrustc-wrapper = "./wrapper.sh"\n'
PROJECT = json.dumps({"sysroot": "tools", "sysroot_src": "tools/lib", "crates": [{"root_module": "src/main.rs", "edition": "2021", "deps": []}]})


def entry(kind, *words):
    names = {"finding": ("rule", "path", "place"), "elsewhere": ("language",), "unread": ("path",), "hidden": ("path", "behind"), "runs": ("path", "sha256")}[kind]
    day = datetime.date.today() + datetime.timedelta(days=10)
    return f"[[{kind}]]\n" + "".join(f"{name} = {json.dumps(word)}\n" for name, word in zip(names, words)) + f'reason = "Only a trial."\nwaits_until = {day}\n'


def runs(path, text):
    return entry("runs", path, hashlib.sha256(text.encode()).hexdigest())


CONDITIONS = "not(test)", 'not(feature = "extra")', "windows", "rust_analyzer", "not(debug_assertions)", "web"
SEEN = "test", 'feature = "extra"', "not(windows)", "not(rust_analyzer)", "debug_assertions", 'not(panic = "abort")', 'target_env = "gnu"'
HIDES = "".join(f"#[cfg({one})]\n" + LEAK.replace("NAME", f"left_out_{number}") for number, one in enumerate(CONDITIONS))
HIDES += "".join(f"#[cfg({one})]\n" + LEAK.replace("NAME", f"seen_{number}") for number, one in enumerate(SEEN)) + "fn main() {}\n"
CASES = {
    "hides": [({"Cargo.toml": CARGO + "[features]\nextra = []\n", "src/main.rs": HIDES}, None),
              ({LIST: "".join(entry("hidden", "src/main.rs", f"cfg({one.replace(' ', '')})") for one in CONDITIONS)}, None)],
    "lonely": [({"Cargo.toml": CARGO, "src/main.rs": "mod used;\ninclude!(\"included.rs\");\nfn main() { used::f(); }\n", "src/used.rs": "pub fn f() {}\n", "src/included.rs": LEAK, "src/unused.rs": HOLE, "empty.rs": "",
                 "tests/data/x.rs": HOLE, "tests/one.rs": "#[test]\nfn t() {}\n", "loose/main.rs": HOLE}, None),
               ({LIST: "".join(entry("unread", path) for path in ("src/included.rs", "src/unused.rs", "empty.rs", "tests/data/x.rs", "loose/main.rs"))}, None)],
    "build-rs": [({"Cargo.toml": CARGO, "build.rs": BUILD, "src/main.rs": HOLE, "src/build.rs": "pub fn f() {}\n"}, None), ({LIST: runs("build.rs", BUILD)}, PULL), ({"README.md": "more"}, PULL), ({"build.rs": BUILD + "// more\n"}, PULL)],
    "macro": [({"Cargo.toml": CARGO + '[dependencies]\nours = { path = "macros" }\n', "src/main.rs": HOLE.replace("fn main() {", "fn main() {\n    let _number: i32 = ours::number!();"), "macros/Cargo.toml": MACROS, "macros/src/lib.rs": MACRO}, None),
              ({LIST: runs("macros/Cargo.toml", MACROS)}, None), ({LIST: runs("macros/Cargo.toml", MACROS) + runs("macros/src/lib.rs", MACRO)}, None)],
    "other-script": [({"Cargo.toml": CARGO.replace("[package]", '[package]\nbuild = "tools/make.rs"'), "src/main.rs": HOLE, "tools/make.rs": BUILD, "build.rs": "fn main() {}\n"}, None), ({LIST: runs("tools/make.rs", BUILD)}, None)],
    "wrapper": [({"Cargo.toml": CARGO, "src/main.rs": HOLE, ".cargo/config.toml": WRAPPER, "wrapper.sh": SCRIPT.replace("NAME", "wrapper") + 'exec "$@"\n'}, None), ({LIST: runs(".cargo/config.toml", WRAPPER)}, None)],
    "links": [({"Cargo.toml": CARGO, "src/main.rs": HOLE, "notes.txt": BUILD, "build.rs": "-> notes.txt", "settings/config.toml": WRAPPER, ".cargo": "-> settings", "wrapper.sh": SCRIPT.replace("NAME", "wrapper") + 'exec "$@"\n'}, None)],
    "gzip": [({"gzip.py": 'open("/tmp/ran-gzip", "w")\n', "struct.py": 'open("/tmp/ran-struct", "w")\n', "a.py": "print(1)\n", "b.py": "print(\n"}, None)],
    "project": [({"src/main.rs": HOLE, "rust-project.json": PROJECT, "tools/libexec/rust-analyzer-proc-macro-srv": SCRIPT.replace("NAME", "server"), "tools/bin/rustc": SCRIPT.replace("NAME", "rustc") + 'exec rustc "$@"\n',
                  "tools/bin/cargo": SCRIPT.replace("NAME", "cargo") + 'exec cargo "$@"\n', "tools/lib/x": ""}, None), ({LIST: runs("rust-project.json", PROJECT)}, None)],
}


def check(folder, ref, private=False):
    shutil.rmtree(MARKS, ignore_errors=True)
    event = Path(tempfile.mkdtemp(), "event.json")
    event.write_text(json.dumps({"repository": {"private": private}}))
    done = subprocess.run([sys.executable, "-I", CHECK], cwd=folder, env=os.environ | {"GITHUB_EVENT_PATH": str(event), "GITHUB_REF": ref or "refs/heads/main"}, check=False)
    ran = [one.name for one in MARKS.glob("*")] + [one.name for one in Path("/tmp").glob("ran-*")]
    print(f"ended with {done.returncode}; what has run of the repository: {sorted(ran) or 'nothing'}", flush=True)


def commit(folder, files):
    for path, text in files.items():
        place = Path(folder, path)
        place.parent.mkdir(parents=True, exist_ok=True)
        if text.startswith("-> "):
            place.symlink_to(text[3:])
            continue
        place.write_text(text)
        place.chmod(0o755 if text.startswith("#!") else 0o644)
    git = ["git", "-C", folder, "-c", "user.name=x", "-c", "user.email=x@example.com"]
    for words in ["add", "--all", "--force"], ["commit", "-q", "--allow-empty", "-m", "x"]:
        subprocess.run([*git, *words], check=True)


name = sys.argv[1]
if name.startswith("copy-of-"):
    folder, repository = HERE.parent / "copy", name.removeprefix("copy-of-")
    subprocess.run(["git", "-C", folder, "log", "-1", "--format=%H %cI"], check=True)
    print("=== as it is", flush=True)
    check(folder, None)
    entries = HERE / "entries" / f"{repository}.toml"
    if entries.exists():
        commit(folder, {LIST: entries.read_text()})
        print("=== a pull request that brings the entries", flush=True)
        check(folder, PULL)
        commit(folder, {})
        print("=== and the next one", flush=True)
        check(folder, PULL)
else:
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(["git", "init", "-q", "-b", "main", folder], check=True)
        for number, (files, ref) in enumerate(CASES[name], 1):
            commit(folder, files)
            print(f"=== {name}, step {number}: {sorted(files)}", flush=True)
            check(folder, ref)
