"""When does CodeQL not follow a function in C? c_facts4.py library | contexts."""
import json
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "code-scan"))
import code_scan  # noqa: E402

SUITE = "codeql/cpp-queries:codeql-suites/cpp-security-extended.qls"
PACK = 'name: ours/looks\nversion: 0.0.1\ndependencies:\n  codeql/cpp-all: "*"\n'
FOLLOWED = '''/**
 * @id ours/not-followed
 * @kind diagnostic
 */
import cpp
import semmle.code.cpp.ir.IR
from Function f, Location at
where f.hasDefinition() and not exists(IRFunction i | i.getFunction() = f) and at = f.getADeclarationEntry().getLocation() and f.getADeclarationEntry().isDefinition()
select f, "not followed: " + f.getName() + " " + count(f.getBlock()).toString() + " blocks, " + count(FunctionDeclarationEntry e | e = f.getADeclarationEntry() and e.isDefinition()).toString() + " definitions"
'''
TWICE = '''/**
 * @id ours/twice
 * @kind diagnostic
 */
class Twice extends @fun_decl {
  @function function;
  Twice() { fun_decls(this, function, _, _, _) and fun_def(this) and strictcount(@location_default at | exists(@fun_decl other | fun_decls(other, function, _, _, at) and fun_def(other))) > 1 }
  string toString() { fun_decls(this, _, _, result, _) }
  predicate hasLocationInfo(string path, int line, int a, int b, int c) {
    exists(@location_default at, @file file | fun_decls(this, _, _, _, at) and locations_default(at, file, line, a, b, c) and files(file, path))
  }
}
from Twice t
select t, "twice: " + t.toString()
'''
LIB = '#include <stdio.h>\n#include <stdlib.h>\nint lib(void) {\n    char words[99];\n    sprintf(words, "ls %s", getenv("X"));\nMIDDLE    return system(words);\n}\n'
INSIDE = "#ifdef X\n    words[0] = 'x';\n#endif\n"
CASES = {
    "one file": {"lib.c": LIB.replace("MIDDLE", "")},
    "included once more, the same": {"lib.c": LIB.replace("MIDDLE", ""), "uses.c": '#include "lib.c"\n'},
    "included once more, another inside": {"lib.c": LIB.replace("MIDDLE", INSIDE), "uses.c": '#define X\n#include "lib.c"\n'},
    "included twice more, both ways": {"lib.c": LIB.replace("MIDDLE", INSIDE), "uses.c": '#define X\n#include "lib.c"\n', "again.c": '#include "lib.c"\n'},
    "two bodies in one file, one for each way": {"lib.c": "#ifdef X\n" + LIB.replace("MIDDLE", "") + "#else\nint lib(void) { return 0; }\n#endif\n", "uses.c": '#define X\n#include "lib.c"\n'},
    "a function in a header": {"lib.h": LIB.replace("MIDDLE", "").replace("int lib", "static inline int lib"), "a.c": '#include "lib.h"\nint a(void) { return lib(); }\n', "b.c": '#include "lib.h"\nint b(void) { return lib(); }\n'},
    "a function in a header, and not static": {"lib.h": LIB.replace("MIDDLE", ""), "a.c": '#include "lib.h"\nint a(void) { return lib(); }\n', "b.c": '#include "lib.h"\nint b(void) { return lib(); }\n'},
    "two files with one name": {"a.c": LIB.replace("MIDDLE", ""), "b.c": LIB.replace("MIDDLE", "")},
    "two files with one name, one of them empty": {"a.c": LIB.replace("MIDDLE", ""), "b.c": "int lib(void) { return 0; }\n"},
    "C++, two files with one name and other parameters": {"a.cpp": LIB.replace("MIDDLE", ""), "b.cpp": LIB.replace("MIDDLE", "").replace("lib(void)", "lib(int x)")},
    "C++, a class with one name in two files": {"a.cpp": "class T { public: int lib(void); };\n" + LIB.replace("MIDDLE", "").replace("int lib(void)", "int T::lib(void)"), "b.cpp": "class T { public: int lib(void); };\n" + LIB.replace("MIDDLE", "").replace("int lib(void)", "int T::lib(void)")},
    "C and C++ with one name": {"a.c": LIB.replace("MIDDLE", ""), "b.cpp": LIB.replace("MIDDLE", "")},
    "a nested condition that is left out": {"lib.c": "#ifdef X\n#ifdef Y\nint y;\n#else\nint z;\n#endif\n#endif\n" + LIB.replace("MIDDLE", "")},
    "an elif, and the else behind it": {"lib.c": "#if 0\nint a;\n#elif 1\nint b;\n#else\nint c;\n#endif\n#if 1\nint d;\n#elif Z\nint e;\n#else\nint f;\n#endif\n#ifdef NOT\n#elifdef ALSO_NOT\nint g;\n#elifndef ALSO_NOT\nint h;\n#endif\n"},
}
LEFT = '''/**
 * @id ours/left-out
 * @kind diagnostic
 */
class Left extends @preprocdirect {
  string words;
  Left() {
    exists(string head | preproctext(this, head, _) and (this instanceof @ppd_ifdef and words = "#ifdef " + head or this instanceof @ppd_ifndef and words = "#ifndef " + head or this instanceof @ppd_if and words = "#if " + head
      or this instanceof @ppd_elif and words = "#elif " + head or this instanceof @ppd_elifdef and words = "#elifdef " + head or this instanceof @ppd_elifndef and words = "#elifndef " + head)) and not preproctrue(this)
    or
    this instanceof @ppd_else and words = "#else" and exists(@ppd_branch begin, @ppd_branch one | preprocpair(begin, this) and (one = begin or preprocpair(begin, one)) and not preprocfalse(one))
  }
  string toString() { result = words }
  predicate hasLocationInfo(string path, int line, int a, int b, int c) {
    exists(@location_default at, @file file | preprocdirects(this, _, at) and locations_default(at, file, line, a, b, c) and files(file, path))
  }
}
from Left left
select left, left.toString()
'''
with tempfile.TemporaryDirectory() as folder:
    place = Path(folder)
    program = code_scan.fetch(code_scan.BUNDLE, code_scan.CHECKSUM, place)
    if sys.argv[1] == "library":
        root = next((place / "codeql" / "qlpacks" / "codeql" / "cpp-all").iterdir())
        for file in sorted((root / "semmle" / "code" / "cpp" / "ir").rglob("*.qll")):
            lines = file.read_text().splitlines()
            for number, line in enumerate(lines):
                if re.search(r"multiple (definitions|bod|entry|block|function)|more than one (definition|body|block)|isInvalidFunction|getEntryPoint\(\) and|shouldTranslate|hasIR|functionHasIR", line):
                    print(f"--- {file.relative_to(root)}:{number + 1}")
                    print("\n".join(lines[max(0, number - 2):number + 14]))
        sys.exit()
    ours = place / "ours"
    ours.mkdir()
    (ours / "qlpack.yml").write_text(PACK)
    for name, text in {"followed": FOLLOWED, "twice": TWICE, "left": LEFT}.items():
        (ours / f"{name}.ql").write_text(text)
    for number, (words, files) in enumerate(CASES.items()):
        source, base, answer = place / f"source{number}", place / f"base{number}", place / f"{number}.sarif"
        for path, text in files.items():
            (source / path).parent.mkdir(parents=True, exist_ok=True)
            (source / path).write_text(text)
        print(f"=== {words}", flush=True)
        try:
            code_scan.run_codeql(program, "cpp", "create", base, "--language=cpp", "--build-mode=none", f"--source-root={source}")
            code_scan.run_codeql(program, "cpp", "analyze", base, SUITE, *(ours / f"{name}.ql" for name in ("followed", "twice", "left")), "--format=sarif-latest", f"--output={answer}")
        except code_scan.Bad as why:
            print("   ", *why.args[:1], *why.args[-12:], sep="\n    ", flush=True)
            continue
        run = json.loads(answer.read_bytes())["runs"][0]
        for note in run["invocations"][0]["toolExecutionNotifications"]:
            spot = (note.get("locations") or [{}])[0].get("physicalLocation", {})
            path = unquote(spot.get("artifactLocation", {}).get("uri", ""))
            if note["descriptor"]["id"].startswith("ours/") and path in files:
                print(f"    {note['descriptor']['id']}: {path}:{spot.get('region', {}).get('startLine')} {note['message'].get('text', '')[:200]!r}")
        found = {}
        for one in run["results"]:
            spot = one["locations"][0]["physicalLocation"]
            found.setdefault(unquote(spot["artifactLocation"]["uri"]), []).append(f"{spot.get('region', {}).get('startLine')} {one['ruleId']}")
        for path in files:
            print(f"    {path}: {found.get(path, 'NOTHING FOUND')}", flush=True)
