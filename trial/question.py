"""Mistakes planted into the question of cpp.py, with the real CodeQL: each of them has to change the answer about this small repository."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "code-scan"))
import code_scan
import cpp

A = """#include "only_c.h"
#include "x.h"
int twice(void);
#if 1
int a1;
#else
int a2;
#endif
#if 0
int a3;
#endif
#ifdef NOT_THERE
int a4;
#endif
#ifdef __linux__
int a5;
#else
int a6;
#endif
#ifndef __linux__
int a7;
#endif
#ifndef NOT_THERE
int a8;
#else
int a9;
#endif
#if defined(NOT_THERE)
#elif defined(__linux__)
int a10;
#else
int a11;
#endif
#if defined(NOT_THERE) || 0
#elif defined(NEITHER)
int a12;
#else
int a13;
#endif
#if defined(__linux__)
int a14;
#elif defined(NOT_THERE)
int a15;
#else
int a16;
#endif
#ifdef NOT_THERE
#elifdef NEITHER
int a17;
#endif
#ifdef NOT_THERE
#elifndef __linux__
int a18;
#endif
#ifdef NOT_THERE
#elifdef __linux__
int a19;
#else
int a20;
#endif
#ifdef NOT_THERE
#elifndef NEITHER
int a21;
#endif
#if 0
#ifdef INNER
int a22;
#else
int a23;
#endif
#endif
"""
B = "%sint twice(void) { return 1; }\nint three(void) { return 1; }\nstatic int own(void) { return 1; }\nint use_%s(void) { return own(); }\n"
FILES = {
    "a.c": A,
    "b.c": B % ('#include "x.h"\nint twice(void);\n', "b") + "int main(void) { return helper(); }\n",
    "c.c": B % ("", "c"),
    "d.c": "int three(void);\nint three(void) { return 3; }\n#ifdef __linux__\nint four(void) { return 1; }\n#else\nint four(void) { return 2; }\n#endif\n",
    "only_c.h": '#ifdef __cplusplus\nextern "C" {\n#endif\nint twice(void);\n',
    "x.h": '#ifndef X_H\n#define X_H\n#ifdef __cplusplus\nextern "C" {\n#endif\nstatic inline int helper(void) { return 1; }\n#ifdef __cplusplus\n}\n#else\nint only_in_c(void);\n#endif\n#endif\n',
    "w.hpp": "#pragma once\nstruct A { int g() { return 1; } A() {} };\nstruct B { int g() { return 2; } B() {} };\ntemplate <class T> T same(T x) { return x; }\ninline int shared(int x) { return x; }\n",
    "y.cpp": '#include "x.h"\n#include "w.hpp"\nint f(int x) { return x; }\nint f(char x) { return x; }\nnamespace n { int f(int x) { return x; } }\nint main() { return same(1) + same(2L) + helper() + shared(1) + A().g() + B().g(); }\n',
    "z.cpp": '#include "w.hpp"\nnamespace { int f(int x) { return x; } }\nint z() { return f(1) + same(1) + shared(2) + A().g(); }\n',
}
WANTED = {
    ("a.c", "#else of #if 1"), ("a.c", "#if 0"), ("a.c", "#ifdef NOT_THERE"), ("a.c", "#else of #ifdef __linux__"), ("a.c", "#ifndef __linux__"),
    ("a.c", "#else of #ifndef NOT_THERE"), ("a.c", "#if defined(NOT_THERE)"), ("a.c", "#else of #if defined(NOT_THERE)"), ("a.c", "#if defined(NOT_THERE) || 0"),
    ("a.c", "#elif defined(NEITHER)"), ("a.c", "#elif defined(NOT_THERE)"), ("a.c", "#else of #if defined(__linux__)"), ("a.c", "#elifdef NEITHER"),
    ("a.c", "#ifdef INNER"), ("a.c", "#else of #ifdef INNER"), ("a.c", "#elifndef __linux__"), ("a.c", "#else of #ifdef NOT_THERE"), ("only_c.h", "#ifdef __cplusplus"), ("d.c", "#else of #ifdef __linux__"),
    ("b.c", "twice(), which is there 2 times"), ("b.c", "three(), which is there 3 times"),
}  # the main in C and the one in C++ are two functions, and CodeQL follows both
KINDS = [(f"{word} does not count", f'kind = {kind} and word = "{word}"', f'kind = -1 and word = "{word}"') for kind, word in
         {0: "#if", 1: "#ifdef", 2: "#ifndef", 3: "#elif", 15: "#elifdef", 16: "#elifndef"}.items()]
CASES = KINDS + [
    ("a condition that is true counts", "said = words(one) and not preproctrue(one)", "said = words(one)"),
    ("a condition is red when it was ever false", "not preproctrue(one)", "preprocfalse(one)"),
    ("every #else counts", " and not preprocfalse(b))\n  or", ")\n  or"),
    ("an #else is red only behind a condition that is true", "not preprocfalse(b)", "preproctrue(b)"),
    ("nobody asks for the condition in front of an #else", "(b = begin or preprocpair(begin, b))", "preprocpair(begin, b)"),
    ("nobody asks for an #elif in front of an #else", "(b = begin or preprocpair(begin, b))", "b = begin"),
    ("an #endif counts", " and one instanceof @ppd_else and", " and"),
    ("the #else says nothing about its condition", '"#else of " + words(begin)', '"#else" and exists(words(begin))'),
    ("a function that is there once counts", "and n > 1 |", "and n > 0 |"),
    ("only three of them count", "and n > 1 |", "and n > 2 |"),
    ("a prototype in the same file counts", "fun_decls(one, f, _, name, _) and fun_def(one) and", "fun_decls(one, f, _, name, _) and"),
    ("prototypes are counted, too", "fun_decls(d, f, _, _, at) and fun_def(d))", "fun_decls(d, f, _, _, at))"),
    ("the first file is one with a prototype", "fun_decls(d, f, _, _, _) and fun_def(d) | path(d)", "fun_decls(d, f, _, _, _) | path(d)"),
    ("every file with it is red", "path(one) = min(@fun_decl d | fun_decls(d, f, _, _, _) and fun_def(d) | path(d)) and\n", "exists(path(one)) and\n"),
    ("the last file is red", "path(one) = min(", "path(one) = max("),
    ("functions with the same name are one", "fun_decls(d, f, _, _, at) and fun_def(d)", "fun_decls(d, _, _, name, at) and fun_def(d)"),
    ("the line is missing", "locations_default(at, file, line, a, b, c)", "line = 1 and locations_default(at, file, _, a, b, c)"),
]


def ask(program, place, base, number, text):
    folder = place / f"ask-{number}"
    folder.mkdir()
    (folder / "question.ql").write_text(text)
    (folder / "qlpack.yml").write_text(json.dumps({"name": f"ours/cpp{number}", "version": "0.0.1", "dependencies": {"codeql/cpp-all": "*"}}))
    code_scan.run_codeql(program, "cpp", "analyze", base, folder / "question.ql", "--format=sarif-latest", f"--output={folder}/answer.sarif")
    return code_scan.read_answer(folder / "answer.sarif")


with tempfile.TemporaryDirectory() as temporary:
    place = Path(temporary)
    for name, text in FILES.items():
        (place / "source").mkdir(exist_ok=True)
        (place / "source" / name).write_text(text)
    os.chdir(place)
    subprocess.run(["gcc", "--version"], check=True)
    program = code_scan.fetch(code_scan.BUNDLE, code_scan.CHECKSUM, place)
    base = place / "base"
    code_scan.run_codeql(program, "cpp", "create", base, "--language=cpp", "--build-mode=none", f"--source-root={place / 'source'}")
    _, _, _, left, _ = ask(program, place, base, 0, cpp.QUESTION)
    print("missing:", sorted(WANTED - left.keys()), "too much:", sorted(left.keys() - WANTED), flush=True)
    print({key: line for key, line in sorted(left.items())}, flush=True)
    green = 0
    for number, (words, old, new) in enumerate(CASES, 1):
        assert cpp.QUESTION.count(old) == 1, (words, cpp.QUESTION.count(old))
        try:
            _, _, _, other, _ = ask(program, place, base, number, cpp.QUESTION.replace(old, new))
            change = f"gone {sorted(left.items() - other.items())[:3]} new {sorted(other.items() - left.items())[:3]}" if other != left else ""
        except code_scan.Bad as why:
            change = f"no answer: {why.args[-3:]}"
        green += not change
        print("red  " if change else "GREEN", words, "|", change[:300], flush=True)
    print(f"{len(CASES) - green} of {len(CASES)} noticed")
    sys.exit(bool(green) or left.keys() != WANTED)
