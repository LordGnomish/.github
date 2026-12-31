"""The program as it is, with the real CodeQL: last.py NAME. Each step is one more commit of a small repository."""
import datetime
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
MARK = 'std::fs::create_dir_all("/tmp/marks").unwrap(); std::fs::write("/tmp/marks/NAME", "x").unwrap();'
BUILD = "fn main() {\n    " + MARK.replace("NAME", "build.rs") + "\n}\n"
MACRO = "extern crate proc_macro;\n#[proc_macro]\npub fn number(_: proc_macro::TokenStream) -> proc_macro::TokenStream {\n    " + MARK.replace("NAME", "macro") + '\n    "42".parse().unwrap()\n}\n'
SCRIPT = "#!/bin/sh\nmkdir -p /tmp/marks\necho x >> /tmp/marks/NAME\n"


def entry(kind, *words):
    names = {"finding": ("rule", "path", "place"), "elsewhere": ("language",)}.get(kind, ("path",))
    day = datetime.date.today() + datetime.timedelta(days=10)
    return f"[[{kind}]]\n" + "".join(f'{name} = "{word}"\n' for name, word in zip(names, words)) + f'reason = "Only a trial."\nwaits_until = {day}\n'


CASES = {
    "hides": [({"Cargo.toml": CARGO, "src/main.rs": "#[cfg(not(rust_analyzer))]\n" + HOLE.replace("main", "hidden") + "fn main() {\n    #[cfg(not(rust_analyzer))]\n    hidden();\n}\n"}, None)],
    "build-rs": [({"Cargo.toml": CARGO, "build.rs": BUILD, "src/main.rs": HOLE, "src/build.rs": "pub fn f() {}\n"}, None), ({LIST: entry("runs", "build.rs")}, PULL), ({"README.md": "more"}, PULL)],
    "macro": [({"Cargo.toml": CARGO + '[dependencies]\nours = { path = "macros" }\n', "src/main.rs": HOLE.replace("fn main() {", "fn main() {\n    let _number: i32 = ours::number!();"),
                "macros/Cargo.toml": CARGO.replace("small", "ours") + "[lib]\nproc-macro = true\n", "macros/src/lib.rs": MACRO}, None), ({LIST: entry("runs", "macros/Cargo.toml")}, None)],
    "wrapper": [({"Cargo.toml": CARGO, "src/main.rs": HOLE, ".cargo/config.toml": '[build]\nrustc-wrapper = "./wrapper.sh"\n', "wrapper.sh": SCRIPT.replace("NAME", "wrapper") + 'exec "$@"\n'}, None)],
    "links": [({"Cargo.toml": CARGO, "src/main.rs": HOLE, "notes.txt": BUILD, "build.rs": "-> notes.txt", "settings/config.toml": '[build]\nrustc-wrapper = "./wrapper.sh"\n', ".cargo": "-> settings",
                "wrapper.sh": SCRIPT.replace("NAME", "wrapper") + 'exec "$@"\n'}, None)],
    "half": [({"loose/main.rs": HOLE}, None), ({LIST: entry("unread", "loose/main.rs")}, None)],
    "gzip": [({"gzip.py": 'open("/tmp/ran-gzip", "w")\n', "struct.py": 'open("/tmp/ran-struct", "w")\n', "a.py": "print(1)\n"}, None)],
    "project": [({"src/main.rs": HOLE, "rust-project.json": json.dumps({"sysroot": "tools", "sysroot_src": "tools/lib", "crates": [{"root_module": "src/main.rs", "edition": "2021", "deps": []}]}),
                  "tools/libexec/rust-analyzer-proc-macro-srv": SCRIPT.replace("NAME", "server"), "tools/bin/rustc": SCRIPT.replace("NAME", "rustc") + 'exec rustc "$@"\n', "tools/bin/cargo": SCRIPT.replace("NAME", "cargo") + 'exec cargo "$@"\n',
                  "tools/lib/x": ""}, None), ({LIST: entry("runs", "rust-project.json")}, None)],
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
    for words in ["add", "--all", "--force"], ["commit", "-q", "-m", "x"]:
        subprocess.run([*git, *words], check=True)


name = sys.argv[1]
if name.startswith("copy-"):
    folder = HERE.parent / "copy"
    print("=== as it is", flush=True)
    check(folder, None)
    if name == "copy-rust":
        paths = "answer/src/tests.rs", "examples/hue-answers/tests.rs", "hue/src/tests.rs", "json/lines.rs", "json/src/tests.rs"
        commit(folder, {LIST: "".join(entry("unread", path) for path in paths)})
        print("=== with an entry for each file that was read only by half", flush=True)
        check(folder, None)
    else:
        commit(folder, {LIST: entry("elsewhere", "c-cpp")})
        print("=== a pull request that brings the entry for C", flush=True)
        check(folder, PULL)
    print("=== the same as a private repository", flush=True)
    check(folder, None, private=True)
else:
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(["git", "init", "-q", "-b", "main", folder], check=True)
        for number, (files, ref) in enumerate(CASES[name], 1):
            commit(folder, files)
            print(f"=== {name}, step {number}: {sorted(files)}", flush=True)
            check(folder, ref)
