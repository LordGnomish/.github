"""What the real CodeQL does with Rust: facts.py NAME. Each case is a small repository, and code_scan.py looks at it."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "code-scan"))
import code_scan  # noqa: E402

MARKS = Path("/tmp/marks")
CARGO = '[package]\nname = "small"\nversion = "0.1.0"\nedition = "2021"\n'
HOLE = 'fn main() {\n    let password = std::env::var("PASSWORD").unwrap();\n    println!("the password is {}", password);\n}\n'
KINDS = {"always": "all()", "release": "not(debug_assertions)", "without_feature": 'not(feature = "extra")', "with_feature": 'feature = "extra"', "not_miri": "not(miri)",
         "not_test": "not(test)", "not_linux": 'not(target_os = "linux")', "on_linux": 'target_os = "linux"', "rust_analyzer": "not(rust_analyzer)"}
HIDE = "".join(f'#[cfg({kind})]\nfn {name}() {{ let password = std::env::var("PASSWORD").unwrap(); println!("{name} {{}}", password); }}\n' for name, kind in KINDS.items())
HIDE += "mod release_file;\nfn main() {\n" + "".join(f"    #[cfg({kind})]\n    {name}();\n" for name, kind in KINDS.items()) + "    #[cfg(not(debug_assertions))]\n    release_file::main();\n}\n"
MACRO = 'extern crate proc_macro;\n#[proc_macro]\npub fn number(_: proc_macro::TokenStream) -> proc_macro::TokenStream {\n    let _ = std::fs::write("/tmp/marks/MARK", "x");\n    "42".parse().unwrap()\n}\n'
USES = 'fn main() {\n    let number: i32 = ours::number!();\n    let password = std::env::var("PASSWORD").unwrap();\n    println!("the password is {} {}", password, number);\n}\n'
BUILD = 'fn main() {\n    std::fs::write("/tmp/marks/MARK", "x").unwrap();\n}\n'
NORMAL = '''use anyhow::Context;
use clap::Parser;
use serde::{Deserialize, Serialize};

#[derive(Debug, Parser)]
struct Words {
    #[arg(long, default_value = "x")]
    name: String,
}

#[derive(Debug, Serialize, Deserialize, Clone)]
struct Door {
    name: String,
    open: Option<bool>,
}

#[derive(Debug, thiserror::Error)]
enum Wrong {
    #[error("no door {0}")]
    NoDoor(String),
}

fn find(name: &str) -> Result<Door, Wrong> {
    if name.is_empty() {
        return Err(Wrong::NoDoor(name.to_string()));
    }
    Ok(serde_json::from_value(serde_json::json!({"name": name, "open": true})).unwrap())
}

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    let words = Words::parse();
    let door = find(&words.name).context("no door")?;
    tokio::select! {
        _ = tokio::time::sleep(std::time::Duration::from_millis(1)) => {}
    }
    println!("{} {}", serde_json::to_string(&door)?, include_str!("../Cargo.toml").len());
    Ok(())
}

#[cfg(test)]
mod tests {
    #[test]
    fn one() {
        assert_eq!(super::find("x").unwrap().name, "x");
    }
}
'''
LIBRARIES = '[dependencies]\nanyhow = "1"\nclap = { version = "4", features = ["derive"] }\nserde = { version = "1", features = ["derive"] }\nserde_json = "1"\nthiserror = "2"\ntokio = { version = "1", features = ["full"] }\n'
SCRIPT = '#!/bin/sh\necho x >> /tmp/marks/MARK\nexec '
CASES = {
    "hide": {"Cargo.toml": CARGO + "[features]\nextra = []\n", "src/main.rs": HIDE, "src/release_file.rs": "#![cfg(not(debug_assertions))]\n" + HOLE.replace("fn main", "pub fn main")},
    "runs": {"Cargo.toml": CARGO + '[dependencies]\nours = { path = "macros" }\n', "src/main.rs": USES, "build.rs": BUILD.replace("MARK", "build-rs"),
             "macros/Cargo.toml": CARGO.replace("small", "ours") + "[lib]\nproc-macro = true\n", "macros/src/lib.rs": MACRO.replace("MARK", "proc-macro")},
    "runs-other-words": {"Cargo.toml": CARGO + 'build = "tools/make.rs"\n[dependencies]\nours = { path = "macros" }\n', "src/main.rs": USES, "tools/make.rs": BUILD.replace("MARK", "build-is-make-rs"),
                         "macros/Cargo.toml": CARGO.replace("small", "ours") + '[lib]\ncrate-type = ["proc-macro"]\n', "macros/src/lib.rs": MACRO.replace("MARK", "crate-type-proc-macro")},
    "wrapper": {"Cargo.toml": CARGO, "src/main.rs": HOLE, ".cargo/config.toml": '[build]\nrustc-wrapper = "./wrapper.sh"\n', "wrapper.sh": SCRIPT.replace("MARK", "rustc-wrapper") + '"$@"\n'},
    "linker": {"Cargo.toml": CARGO + '[dependencies]\nlibc = "0.2"\n', "src/main.rs": HOLE, ".cargo/config.toml": '[target.x86_64-unknown-linux-gnu]\nlinker = "./linker.sh"\n', "linker.sh": SCRIPT.replace("MARK", "linker") + 'cc "$@"\n'},
    "toolchain": {"Cargo.toml": CARGO, "src/main.rs": HOLE, "rust-toolchain.toml": '[toolchain]\npath = "./tools"\n',
                  "tools/bin/cargo": SCRIPT.replace("MARK", "toolchain-cargo") + '"$HOME/.cargo/bin/rustup" run stable cargo "$@"\n', "tools/bin/rustc": SCRIPT.replace("MARK", "toolchain-rustc") + '"$HOME/.cargo/bin/rustup" run stable rustc "$@"\n'},
    "normal": {"Cargo.toml": CARGO + LIBRARIES, "src/main.rs": NORMAL},
    "places": {"Cargo.toml": CARGO, "src/main.rs": "mod used;\nfn main() { used::f(); }\n", "src/used.rs": "pub fn f() {}\n", "src/unused.rs": HOLE, "tests/one.rs": HOLE, "tests/data/x.rs": HOLE, "examples/e.rs": HOLE,
               ".hidden/x.rs": HOLE, "target/x.rs": HOLE, "vendor/x.rs": HOLE, "broken/x.rs": "fn (\n", "src/bin/tool.rs": HOLE, "benches/b.rs": HOLE, "empty.rs": ""},
}


def shown(file):
    names = defaultdict(set)
    for note in json.loads(file.read_bytes())["runs"][0]["invocations"][0]["toolExecutionNotifications"]:
        places = note.get("locations") or [{}]
        path = places[0].get("physicalLocation", {}).get("artifactLocation", {}).get("uri", "(no place)")
        name, text = note["descriptor"]["id"], note["message"].get("text", "").replace("\n", " ")
        names[unquote(path)].add(name + (f" [{text[:230]}]" if name.endswith(("-warnings", "-errors")) else ""))
    for path, kinds in sorted(names.items()):
        print(f"    answer: {path[:80]!r}: {sorted(kinds)}")
    return read_answer(file)


def look(name, files):
    print(f"\n=== {name}", flush=True)
    MARKS.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        for path, text in files.items():
            Path(folder, path).parent.mkdir(parents=True, exist_ok=True)
            Path(folder, path).write_text(text)
            Path(folder, path).chmod(0o755 if text.startswith("#!") else 0o644)
        git = ["git", "-C", folder, "-c", "user.name=x", "-c", "user.email=x@example.com"]
        for words in ["init", "-q", "-b", "main"], ["add", "--all", "--force"], ["commit", "-q", "-m", "x"]:
            subprocess.run([*git, *words], check=True)
        os.chdir(folder)
        begin = time.monotonic()
        code = code_scan.main()
        print(f"ended with {int(code)} after {time.monotonic() - begin:.0f} seconds", flush=True)
        os.chdir(HERE)
    print("what has run:", sorted(one.name for one in MARKS.iterdir()) or "nothing")
    shutil.rmtree(MARKS)


read_answer, code_scan.read_answer = code_scan.read_answer, shown
name, sys.argv = sys.argv[1], ["code_scan.py"]
if name == "secrets":
    folder = HERE.parent / "secrets"
    look("the tests of secrets/ as they are", {"test_check.py": (folder / "test_check.py").read_text(), "check.py": (folder / "check.py").read_text()})
    other = (folder / "test_check.py").read_text().replace("def secret(", "def invented(").replace("secret('", "invented('").replace('secret("', 'invented("').replace("secret(f", "invented(f")
    print("still there:", other.count("secret("))
    look("the same, and the function secret() has the name invented()", {"test_check.py": other, "check.py": (folder / "check.py").read_text()})
elif name == "copy":
    os.chdir(HERE.parent / "copy")
    print("ended with", int(code_scan.main()))
else:
    look(name, CASES[name])
