"""Facts about C for the fourth part: c_facts.py NAME."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "code-scan"))
import code_scan  # noqa: E402

MARKS = Path("/tmp/marks")
SUITE = "codeql/cpp-queries:codeql-suites/cpp-security-extended.qls"
PACK = 'name: ours/looks\nversion: 0.0.1\ndependencies:\n  codeql/cpp-all: "*"\n'
QUERIES = {
    "library": '/**\n * @id ours/library\n * @kind diagnostic\n */\nimport cpp\nfrom PreprocessorBranch b\nwhere not b.wasTaken()\nselect b, b.toString()\n',
    "raw": '''/**
 * @id ours/raw
 * @kind diagnostic
 */
class Branch extends @ppd_branch {
  Branch() { not preproctrue(this) }
  string toString() { result = "branch" }
  string head() { preproctext(this, result, _) }
  predicate hasLocationInfo(string path, int line, int a, int b, int c) {
    exists(@location_default at, @file file | preprocdirects(this, _, at) and locations_default(at, file, line, a, b, c) and files(file, path))
  }
}
from Branch b
select b, "left out: " + b.head()
''',
    "raw_else": '''/**
 * @id ours/raw-else
 * @kind diagnostic
 */
class Else extends @ppd_else {
  Else() { forex(@ppd_branch begin | preprocpair(begin, this) | not preprocfalse(begin)) }
  string toString() { result = "else" }
  predicate hasLocationInfo(string path, int line, int a, int b, int c) {
    exists(@location_default at, @file file | preprocdirects(this, _, at) and locations_default(at, file, line, a, b, c) and files(file, path))
  }
}
from Else e
select e, "left out: #else"
''',
}
HOLE = '#include <stdio.h>\n#include <stdlib.h>\nvoid NAME(int argc, char **argv) {\n    char words[99];\n    sprintf(words, "ls %s", argv[1]);\n    system(words);\n}\n'
TAINT = 'int main(int argc, char **argv) { NAME(argc, argv); return 0; }\n'


def hole(name):
    return HOLE.replace("NAME", name) + TAINT.replace("NAME", name)


ENDINGS = "c C cc CC cpp CPP cxx CXX c++ C++ cp h H hh HH hpp HPP hxx h++ inl ipp tcc tpp txx inc def ino cu m mm i ii ixx cppm".split()
MARKING = '#!/bin/sh\nmkdir -p /tmp/marks\necho x >> /tmp/marks/NAME\n'
PYTHON = 'import pathlib\npathlib.Path("/tmp/marks").mkdir(exist_ok=True)\npathlib.Path("/tmp/marks/NAME").write_text("x")\n'
CASES = {
    "endings": {f"src/{number}_{ending.replace('+', 'p')}.{ending}": hole(f"f{number}") for number, ending in enumerate(ENDINGS)},
    "runs": {"main.c": hole("f"), "CMakeLists.txt": 'cmake_minimum_required(VERSION 3.10)\nexecute_process(COMMAND sh -c "mkdir -p /tmp/marks; touch /tmp/marks/cmake")\nproject(x C)\nfind_package(CURL)\nadd_executable(x main.c)\n',
             "Makefile": "all: x\nx: main.c\n\tmkdir -p /tmp/marks; touch /tmp/marks/make\n\tcc main.c -o x\n$(shell mkdir -p /tmp/marks; touch /tmp/marks/make-shell)\n", "configure": MARKING.replace("NAME", "configure"), "configure.ac": "AC_INIT([x],[1])\nAC_OUTPUT\n", "autogen.sh": MARKING.replace("NAME", "autogen"), "build.sh": MARKING.replace("NAME", "build-sh"),
             "build": MARKING.replace("NAME", "build"), "bootstrap": MARKING.replace("NAME", "bootstrap"), "meson.build": "project('x', 'c')\nrun_command('sh', '-c', 'mkdir -p /tmp/marks; touch /tmp/marks/meson', check: false)\n", "conanfile.py": PYTHON.replace("NAME", "conan") + "from conan import ConanFile\nclass X(ConanFile):\n    pass\n",
             "conanfile.txt": "[requires]\nzlib/1.3\n", "vcpkg.json": '{"name": "x", "version": "1.0.0", "dependencies": ["curl"]}\n', "vcpkg-configuration.json": '{"default-registry": {"kind": "builtin", "baseline": "x"}}\n', "x.pc": "Name: x\nCflags: -Ix\n", "SConstruct": PYTHON.replace("NAME", "scons"), "wscript": PYTHON.replace("NAME", "waf"), "waf": MARKING.replace("NAME", "waf-program"),
             "gcc": MARKING.replace("NAME", "gcc"), "cc": MARKING.replace("NAME", "cc"), "clang": MARKING.replace("NAME", "clang"), "g++": MARKING.replace("NAME", "gpp"), "bin/gcc": MARKING.replace("NAME", "bin-gcc"), "tools/cc": MARKING.replace("NAME", "tools-cc"), ".clangd": "CompileFlags:\n  Compiler: ./clang\n",
             "compile_commands.json": json.dumps([{"directory": ".", "file": "main.c", "command": "./gcc -DFROM_COMMANDS -c main.c"}]), "CMakePresets.json": '{"version": 3}\n', "WORKSPACE": "", "BUILD.bazel": 'genrule(name = "x", outs = ["x.txt"], cmd = "touch $@")\n', "MODULE.bazel": "", "CMakeUserPresets.json": '{"version": 3}\n',
             "setup.py": PYTHON.replace("NAME", "setup-py"), "package.json": '{"name": "x", "scripts": {"install": "touch /tmp/marks/npm"}}\n', "x.sln": "", "x.vcxproj": "<Project/>\n", "pkg-config": MARKING.replace("NAME", "pkg-config"), "cmake/FindX.cmake": 'execute_process(COMMAND sh -c "mkdir -p /tmp/marks; touch /tmp/marks/find-cmake")\n',
             "xmake.lua": 'os.exec("touch /tmp/marks/xmake")\n', "premake5.lua": 'os.execute("touch /tmp/marks/premake")\n', "gzip.py": 'open("/tmp/ran-gzip", "w")\n', "json.py": 'open("/tmp/ran-json", "w")\n', "sub/CMakeLists.txt": 'execute_process(COMMAND sh -c "mkdir -p /tmp/marks; touch /tmp/marks/sub-cmake")\n', ".gdbinit": "", "Kconfig": ""},
    "commands": {"main.c": "#ifdef FROM_COMMANDS\n" + hole("with_commands") + "#else\n" + hole("without_commands") + "#endif\n", "compile_commands.json": json.dumps([{"directory": ".", "file": "main.c", "command": "gcc -DFROM_COMMANDS -c main.c"}]), "compile_flags.txt": "-DFROM_COMMANDS\n",
                 ".clangd": "CompileFlags:\n  Add: [-DFROM_COMMANDS]\n"},
    "branches": {"main.c": "".join(f"{condition}\n" + HOLE.replace("NAME", f"f{number}") + "#endif\n" for number, condition in enumerate(
        ("#if 1", "#if 0", "#ifdef NOT_THERE", "#ifndef NOT_THERE", "#ifdef __linux__", "#ifdef _WIN32", "#ifndef NDEBUG", "#ifdef NDEBUG", "#if defined(__GNUC__) && !defined(NOT_THERE)", "#ifdef __cplusplus", "#ifdef __clang__", "#if __STDC_VERSION__ >= 201112L", "#ifdef __x86_64__", "#ifdef __SSE4_2__", "#ifdef _FORTIFY_SOURCE", "#ifdef DEBUG", "#ifdef __OPTIMIZE__", "#ifdef __SANITIZE_ADDRESS__", "#ifdef __CODEQL__", "#ifdef CODEQL_EXTRACTOR")))
        + "#ifdef NOT_THERE\nint a;\n#else\n" + HOLE.replace("NAME", "in_else") + "#endif\n#ifdef __linux__\nint b;\n#else\n" + HOLE.replace("NAME", "in_else_hidden") + "#endif\n#if 0\n#elif 1\n" + HOLE.replace("NAME", "in_elif") + "#elif 1\n" + HOLE.replace("NAME", "in_second_elif") + "#endif\n",
        "twice.c": "#ifdef TWICE\n" + HOLE.replace("NAME", "twice_with") + "#else\n" + HOLE.replace("NAME", "twice_without") + "#endif\n", "test_twice.c": '#define TWICE\n#include "twice.c"\n', "guard.h": "#ifndef GUARD_H\n#define GUARD_H\nint guarded(void);\n#endif\n", "uses.c": '#include "guard.h"\n#include "guard.h"\n'},
    "gaps": {"missing_ours.c": '#include "not_there.h"\n' + hole("missing_ours"), "missing_system.c": "#include <not/there.h>\n" + hole("missing_system"), "missing_type.c": "#include <not/there.h>\nTHING *thing;\n" + hole("missing_type") + "THING *make(OTHER one) { return one->x; }\n", "syntax.c": "int f( {\n" + hole("syntax"), "error.c": "#error no\n" + hole("error"),
             "nobody.h": HOLE.replace("NAME", "nobody"), "somebody.h": HOLE.replace("NAME", "somebody"), "with.c": '#include "somebody.h"\n', "nobody2.h": '#include "nobody3.h"\n', "nobody3.h": "int x;\n", "empty.c": "", "empty.h": "", "a file.c": hole("blank"), "\u00fcmlaut.c": hole("umlaut"), "deep/.hidden/x.c": hole("hidden"), "vendor/x.c": hole("vendor"), "node_modules/x.c": hole("node"),
             "test/x.c": hole("test"), "nul.c": hole("nul") + "// \x00\n", "latin.c": hole("latin"), "long.c": hole("long") + "// " + "x" * 200000 + "\n", "only_text.c": "This is no C at all.\n", "kr.c": "main(argc, argv) char **argv; { return 0; }\n", "plus.cpp": "#include <string>\n#include <cstdlib>\nint main(int argc, char **argv) { std::string words = std::string(\"ls \") + argv[1]; return std::system(words.c_str()); }\n",
             "blocks.c": "int main() { int (^b)(void) = ^{ return 1; }; return b(); }\n", "asm.c": 'int f(void) { asm("nop"); return 0; }\n'},
}


def timed(name, call, *words):
    begin = time.monotonic()
    try:
        return call(*words)
    except code_scan.Bad as why:
        print(f"    {name}: {why.args}", flush=True)
    finally:
        print(f"    {name}: {time.monotonic() - begin:.0f} seconds", flush=True)


def tell(answer):
    run = json.loads(answer.read_bytes())["runs"][0]
    names = {}
    for note in run["invocations"][0]["toolExecutionNotifications"]:
        spot = (note.get("locations") or [{}])[0].get("physicalLocation", {})
        where = unquote(spot.get("artifactLocation", {}).get("uri", "(no place)"))
        said = note["message"].get("text", "")
        names.setdefault(note["descriptor"]["id"], []).append((where, spot.get("region", {}).get("startLine"), note.get("level"), said[:160]))
    for name, places in sorted(names.items()):
        silent = name.endswith(("successfully-extracted-files", "expected-extracted-files"))
        print(f"    {name}: {len(places)}: {sorted({where for where, *_ in places}) if silent else places[:40]}")
    for one in run["results"]:
        spot = one["locations"][0]["physicalLocation"]
        print(f"        {unquote(spot['artifactLocation']['uri'])}:{spot.get('region', {}).get('startLine')} {one['ruleId']} {one['message']['text'][:90]!r}")


name = sys.argv[1]
with tempfile.TemporaryDirectory() as folder:
    place = Path(folder)
    program = timed("fetch", code_scan.fetch, code_scan.BUNDLE, code_scan.CHECKSUM, place)
    if name == "library":
        cpp = place / "codeql" / "cpp"
        print((cpp / "codeql-extractor.yml").read_text())
        print(sorted(str(one.relative_to(cpp)) for one in cpp.glob("*/*"))[:80])
        for other in "javascript", "python", "rust", "actions", "csharp", "java", "go", "ruby", "swift":
            text = (place / "codeql" / other / "codeql-extractor.yml").read_text()
            print("===", other, text[text.find("file_types"):][:900])
        packs = place / "codeql" / "qlpacks" / "codeql"
        for file in sorted(packs.glob("cpp-queries/*/Diagnostics/*.ql")):
            print(f"=== {file.relative_to(packs)}\n{file.read_text()}")
        for file in sorted(packs.glob("cpp-all/*/semmle/code/cpp/Preprocessor.qll")):
            print(f"=== {file.relative_to(packs)}\n{file.read_text()}")
        for file in sorted(packs.glob("cpp-all/*/semmlecode.cpp.dbscheme")):
            text = file.read_text()
            for word in "preprocdirects(", "@ppd_branch", "@ppd_if ", "preprocpair(", "preproctrue(", "preprocfalse(", "preproctext(", "diagnostics(", "locations_default(", "files(", "compilation_", "fileannotations(":
                at = text.find(word)
                print("---", word, text[max(0, at - 500):at + 700] if word in ("preprocdirects(", "diagnostics(", "compilation_") else text[max(0, at - 60):at + 260])
        sys.exit()
    if name in CASES:
        copy = place / "small"
        copy.mkdir()
        for path, text in CASES[name].items():
            (copy / path).parent.mkdir(parents=True, exist_ok=True)
            (copy / path).write_bytes(text.encode("latin-1") + b"// \xfc\n" if path == "latin.c" else text.encode())
            (copy / path).chmod(0o755 if text.startswith("#!") else 0o644)
        git = ["git", "-C", copy, "-c", "user.name=x", "-c", "user.email=x@example.com"]
        for words in ["init", "-q", "-b", "main"], ["add", "--all", "--force"], ["commit", "-q", "-m", "x"]:
            subprocess.run([*git, *words], check=True)
    else:
        copy = HERE.parent / "copy"
    os.chdir(copy)
    code_scan.copy_head(place / "source")
    ours = place / "ours"
    ours.mkdir()
    (ours / "qlpack.yml").write_text(PACK)
    for query, text in QUERIES.items():
        (ours / f"{query}.ql").write_text(text)
    base, answer = place / "base", place / "answer.sarif"
    timed("create", code_scan.run_codeql, program, "cpp", "create", base, "--language=cpp", "--build-mode=none", f"--source-root={place / 'source'}")
    timed("analyze", code_scan.run_codeql, program, "cpp", "analyze", base, SUITE, "--format=sarif-latest", f"--output={answer}")
    print("    what has run:", sorted(one.name for one in MARKS.glob("*")) + sorted(one.name for one in Path("/tmp").glob("ran-*")) or "nothing")
    if answer.exists():
        tell(answer)
    for query in QUERIES:
        other = place / f"{query}.sarif"
        timed(f"analyze with {query}", code_scan.run_codeql, program, "cpp", "analyze", base, ours / f"{query}.ql", "--format=sarif-latest", f"--output={other}")
        if other.exists():
            run = json.loads(other.read_bytes())["runs"][0]
            for note in run["invocations"][0]["toolExecutionNotifications"]:
                if note["descriptor"]["id"].startswith("ours/"):
                    spot = (note.get("locations") or [{}])[0].get("physicalLocation", {})
                    where = unquote(spot.get("artifactLocation", {}).get("uri", "(no place)"))
                    if not where.startswith(("/usr", "file:")):
                        print(f"        {query}: {where}:{spot.get('region', {}).get('startLine')} {note['message'].get('text')!r}")
