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
CHECK = HERE.parent / os.environ.get("PART", "") / "code-scan" / "code_scan.py"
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
    names = {"finding": ("rule", "path", "place"), "elsewhere": ("language",), "unread": ("path", "sha256"), "hidden": ("path", "behind"), "runs": ("path", "sha256")}[kind]
    day = datetime.datetime.now(datetime.UTC).date() + datetime.timedelta(days=10)
    return f"[[{kind}]]\n" + "".join(f"{name} = {json.dumps(word)}\n" for name, word in zip(names, words)) + f'reason = "Only a trial."\nwaits_until = {day}\n'


def runs(path, text, kind="runs"):
    return entry(kind, path, hashlib.sha256(text.encode()).hexdigest())


MARKING = '#!/bin/sh\nmkdir -p /tmp/marks\necho x >> /tmp/marks/NAME\n'
PYTHON = 'import pathlib\npathlib.Path("/tmp/marks").mkdir(exist_ok=True)\npathlib.Path("/tmp/marks/NAME").write_text("x")\n'
C_HOLE = '#include <stdio.h>\n#include <stdlib.h>\nvoid NAME(int argc, char **argv) {\n    char words[99];\n    sprintf(words, "ls %s", argv[1]);\n    system(words);\n}\nint main(int argc, char **argv) { NAME(argc, argv); return 0; }\n'


def hole(name):
    return C_HOLE.replace("NAME", name)


CONDITIONS = "not(test)", 'not(feature = "extra")', "windows", "rust_analyzer", "not(debug_assertions)", "web"
SEEN = "test", 'feature = "extra"', "not(windows)", "not(rust_analyzer)", "debug_assertions", 'not(panic = "abort")', 'target_env = "gnu"'
HIDES = "".join(f"#[cfg({one})]\n" + LEAK.replace("NAME", f"left_out_{number}") for number, one in enumerate(CONDITIONS))
HIDES += "".join(f"#[cfg({one})]\n" + LEAK.replace("NAME", f"seen_{number}") for number, one in enumerate(SEEN)) + "fn main() {}\n"
CASES = {
    "hides": [({"Cargo.toml": CARGO + "[features]\nextra = []\n", "src/main.rs": HIDES}, None),
              ({LIST: "".join(entry("hidden", "src/main.rs", f"cfg({one.replace(' ', '')})") for one in CONDITIONS)}, None)],
    "lonely": [({"Cargo.toml": CARGO, "src/main.rs": "mod used;\ninclude!(\"included.rs\");\nfn main() { used::f(); }\n", "src/used.rs": "pub fn f() {}\n", "src/included.rs": LEAK, "src/unused.rs": HOLE, "empty.rs": "",
                 "tests/data/x.rs": HOLE, "tests/one.rs": "#[test]\nfn t() {}\n", "loose/main.rs": HOLE}, None),
               ({LIST: "".join(runs(path, text, "unread") for path, text in {"src/included.rs": LEAK, "src/unused.rs": HOLE, "empty.rs": "", "tests/data/x.rs": HOLE, "loose/main.rs": HOLE}.items())}, None),
               ({"src/unused.rs": HOLE + "// more\n"}, None)],
    "build-rs": [({"Cargo.toml": CARGO, "build.rs": BUILD, "src/main.rs": HOLE, "src/build.rs": "pub fn f() {}\n"}, None), ({LIST: runs("build.rs", BUILD)}, PULL), ({"README.md": "more"}, PULL), ({"build.rs": BUILD + "// more\n"}, PULL)],
    "macro": [({"Cargo.toml": CARGO + '[dependencies]\nours = { path = "macros" }\n', "src/main.rs": HOLE.replace("fn main() {", "fn main() {\n    let _number: i32 = ours::number!();"), "macros/Cargo.toml": MACROS, "macros/src/lib.rs": MACRO}, None),
              ({LIST: runs("macros/Cargo.toml", MACROS)}, None), ({LIST: runs("macros/Cargo.toml", MACROS) + runs("macros/src/lib.rs", MACRO)}, None)],
    "other-script": [({"Cargo.toml": CARGO.replace("[package]", '[package]\nbuild = "tools/make.rs"'), "src/main.rs": HOLE, "tools/make.rs": BUILD, "build.rs": "fn main() {}\n"}, None), ({LIST: runs("tools/make.rs", BUILD)}, None)],
    "wrapper": [({"Cargo.toml": CARGO, "src/main.rs": HOLE, ".cargo/config.toml": WRAPPER, "wrapper.sh": SCRIPT.replace("NAME", "wrapper") + 'exec "$@"\n'}, None), ({LIST: runs(".cargo/config.toml", WRAPPER)}, None)],
    "c-runs": [({"main.c": hole("f"), "CMakeLists.txt": 'cmake_minimum_required(VERSION 3.10)\nexecute_process(COMMAND sh -c "mkdir -p /tmp/marks; touch /tmp/marks/cmake")\nproject(x C)\nfind_package(CURL)\nadd_executable(x main.c)\n',
             "Makefile": "all: x\nx: main.c\n\tmkdir -p /tmp/marks; touch /tmp/marks/make\n\tcc main.c -o x\n$(shell mkdir -p /tmp/marks; touch /tmp/marks/make-shell)\n", "configure": MARKING.replace("NAME", "configure"), "configure.ac": "AC_INIT([x],[1])\nAC_OUTPUT\n", "autogen.sh": MARKING.replace("NAME", "autogen"), "build.sh": MARKING.replace("NAME", "build-sh"),
             "build": MARKING.replace("NAME", "build"), "bootstrap": MARKING.replace("NAME", "bootstrap"), "meson.build": "project('x', 'c')\nrun_command('sh', '-c', 'mkdir -p /tmp/marks; touch /tmp/marks/meson', check: false)\n", "conanfile.py": PYTHON.replace("NAME", "conan") + "from conan import ConanFile\nclass X(ConanFile):\n    pass\n",
             "conanfile.txt": "[requires]\nzlib/1.3\n", "vcpkg.json": '{"name": "x", "version": "1.0.0", "dependencies": ["curl"]}\n', "vcpkg-configuration.json": '{"default-registry": {"kind": "builtin", "baseline": "x"}}\n', "x.pc": "Name: x\nCflags: -Ix\n", "SConstruct": PYTHON.replace("NAME", "scons"), "wscript": PYTHON.replace("NAME", "waf"), "waf": MARKING.replace("NAME", "waf-program"),
             "gcc": MARKING.replace("NAME", "gcc"), "cc": MARKING.replace("NAME", "cc"), "clang": MARKING.replace("NAME", "clang"), "g++": MARKING.replace("NAME", "gpp"), "bin/gcc": MARKING.replace("NAME", "bin-gcc"), "tools/cc": MARKING.replace("NAME", "tools-cc"), ".clangd": "CompileFlags:\n  Compiler: ./clang\n",
             "compile_commands.json": json.dumps([{"directory": ".", "file": "main.c", "command": "./gcc -DFROM_COMMANDS -c main.c"}]), "CMakePresets.json": '{"version": 3}\n', "WORKSPACE": "", "BUILD.bazel": 'genrule(name = "x", outs = ["x.txt"], cmd = "touch $@")\n', "MODULE.bazel": "", "CMakeUserPresets.json": '{"version": 3}\n',
             "setup.py": PYTHON.replace("NAME", "setup-py"), "package.json": '{"name": "x", "scripts": {"install": "touch /tmp/marks/npm"}}\n', "x.sln": "", "x.vcxproj": "<Project/>\n", "pkg-config": MARKING.replace("NAME", "pkg-config"), "cmake/FindX.cmake": 'execute_process(COMMAND sh -c "mkdir -p /tmp/marks; touch /tmp/marks/find-cmake")\n',
             "xmake.lua": 'os.exec("touch /tmp/marks/xmake")\n', "premake5.lua": 'os.execute("touch /tmp/marks/premake")\n', "gzip.py": 'open("/tmp/ran-gzip", "w")\n', "json.py": 'open("/tmp/ran-json", "w")\n', "sub/CMakeLists.txt": 'execute_process(COMMAND sh -c "mkdir -p /tmp/marks; touch /tmp/marks/sub-cmake")\n', ".gdbinit": "", "Kconfig": ""}, None)],
    "c-programs": [({"a.c": hole("a"), "lib.c": "int lib(void) { return 1; }\n"}, None), ({"b.c": hole("b")}, None), ({LIST: entry("hidden", "a.c", "main(), which is there 2 times")}, None), ({"deep/c.c": hole("c")}, None)],
    "c-conditions": [({"a.c": hole("a") + "#ifdef NOT_THERE\nint x;\n#else\nint y;\n#endif\n#if defined(__linux__) && \\\n    !defined(NOT_THERE)\nint z;\n#elif defined(OTHER)\nint o;\n#else\nint e;\n#endif\n#if 0\n#ifdef INSIDE\nint i;\n#endif\n#endif\n#if defined(A) && \\\n    defined(B)\nint m;\n#endif\n"}, None),
                     ({LIST: entry("hidden", "a.c", "#ifdef NOT_THERE") + entry("hidden", "a.c", "#if 0") + entry("hidden", "a.c", "#ifdef INSIDE")}, None)],
    "c-gaps": [({"a.c": '#include "used.h"\n#include <not/there.h>\n' + hole("a"), "used.h": "int f(void);\n", "unused.h": "int g(void);\n", "x.C": "int c;\n", "y.inl": "int i;\n", "syntax.c": "int f( {\n", "\u00fc b.cpp": "int u;\n"}, None)],
    "same-names": [
        ({"a.c": hole("a"), "b.cpp": hole("b")}, None),  # one main in C and one in C++
        ({"a.c": None, "b.cpp": hole("b"), "c.cpp": "int main() { return 0; }\n"}, None),  # two in C++ with other parameters
        ({"c.cpp": hole("c")}, None),  # and two with the same ones
        ({"b.cpp": None, "c.cpp": None, "a.c": hole("a"), "c.c": "int main(void) { return 0; }\n"}, None),  # two in C with other parameters
        ({"c.c": None, "a.c": hole("a").replace("void a(", "static void a("), "b.c": hole("a").replace("void a(", "static void a(").replace("int main(", "int other(")}, None),  # a static function of the same name
        ({"a.c": '#include "h.h"\nint main(int argc, char **argv) { run(argv[1]); return 0; }\n', "b.c": '#include "h.h"\nint other(void) { run("ls"); return 0; }\n',
          "h.h": "#pragma once\n#include <stdlib.h>\nstatic inline void run(char *words) {\n    system(words);\n}\n"}, None),  # one in a header for two files
        ({"a.c": None, "b.c": None, "a.cpp": '#include "h.h"\nint main(int argc, char **argv) { A().run(argv[1]); same(argv[2]); return 0; }\n', "b.cpp": '#include "h.h"\nint other() { A().run("ls"); same("ls"); return 0; }\n',
          "h.h": "#pragma once\n#include <stdlib.h>\nstruct A { void run(const char *words) { system(words); } };\ntemplate <class T> void same(T words) {\n    system(words);\n}\n"}, None),  # a method and a template
        ({"b.cpp": "#include <stdlib.h>\nnamespace { struct A { void run(const char *words) { system(words); } }; }\nint other() { A().run(\"ls\"); return 0; }\n"}, None),  # another class with the same name
        ({"b.cpp": "#include <stdlib.h>\nstruct A { void run(const char *words) { system(words); } };\nint other() { A().run(\"ls\"); return 0; }\n"}, None),  # and one that breaks the rule
        ({"b.cpp": None, "a.cpp": None, "h.h": None, "a.c": '#include <stdlib.h>\nvoid run(char *words);\nint main(int argc, char **argv) { run(argv[1]); return 0; }\n', "b.c": "#include <stdlib.h>\nvoid run(char *words) {\n    system(words);\n}\n"}, None),  # over two files
        ({"c.c": "void run(char *words) {}\n"}, None),  # and one more that does nothing
    ],
    "capitals": [({"a.PY": "import os\nimport sys\nos.system(sys.argv[1])\n", "b.JS": "", "c.TS": "", "d.RS": "fn main() {}\n", "e.C": "", ".github/workflows/f.YML": ""}, None)],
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
        if text is None:
            place.unlink()
            continue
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
    wanted, patch = repository, None
    if "after the patch" in sys.argv[2:]:
        wanted, patch = f"{repository}.after-the-patch", HERE / "entries" / f"{repository}-repairs.patch"
        subprocess.run(["git", "-C", folder, "apply", "--index", patch], check=True)
    entries = HERE / "entries" / f"{wanted}.toml"
    if "without entries" in sys.argv[2:]:
        entries = HERE / "nothing"
    commit(folder, {LIST: entries.read_text()} if entries.exists() else {})
    print(f"=== a pull request that brings the entries{' and the patch' if patch else ''}", flush=True)
    check(folder, PULL)
    if entries.exists():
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
