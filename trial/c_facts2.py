"""More facts about C: many tiny repositories, one after the other, each with a database of its own: c_facts2.py GROUP."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "code-scan"))
import code_scan  # noqa: E402

SUITE = "codeql/cpp-queries:codeql-suites/cpp-security-extended.qls"
PACK = 'name: ours/looks\nversion: 0.0.1\ndependencies:\n  codeql/cpp-all: "*"\n'
QUERY = '''/**
 * @id ours/problems
 * @kind diagnostic
 */
class Problem extends @diagnostic {
  string toString() { exists(string tag, string said, int bad | diagnostics(this, bad, tag, said, _, _) and result = bad.toString() + " " + tag + " " + said) }
  predicate hasLocationInfo(string path, int line, int a, int b, int c) {
    exists(@location_default at, @file file | diagnostics(this, _, _, _, _, at) and locations_default(at, file, line, a, b, c) and files(file, path))
  }
}
from Problem p
select p, p.toString()
'''
FLOW = '#include <stdio.h>\n#include <stdlib.h>\nvoid NAME(int argc, char **argv) {\n    char words[99];\n    sprintf(words, "ls %s", argv[1]);\n    system(words);\n}\nint main(int argc, char **argv) { NAME(argc, argv); return 0; }\n'
IN_MAIN = '#include <stdio.h>\n#include <stdlib.h>\nint main(int argc, char **argv) {\n    char words[99];\n    sprintf(words, "ls %s", argv[1]);\n    system(words);\n    return 0;\n}\n'
GETS = '#include <stdio.h>\nchar *gets(char *);\nint main(void) {\n    char words[99];\n    gets(words);\n    return words[0];\n}\n'
HELPER = '#include <stdio.h>\n#include <stdlib.h>\nSTATICint helper(char *name) {\n    char words[99];\n    sprintf(words, "ls %s", getenv(name));\n    return system(words);\n}\nint NAME(void) { return helper("X"); }\n'


def flow(name):
    return FLOW.replace("NAME", name)


GROUPS = {
    "mains": {
        "one main": {"a.c": flow("a")},
        "two mains, the hole in a function that main calls": {"a.c": flow("a"), "b.c": flow("b")},
        "two mains, the hole in main": {"a.c": IN_MAIN, "b.c": IN_MAIN},
        "three mains in three folders": {"x/a.c": flow("a"), "y/b.c": flow("b"), "z/c.c": flow("c")},
        "two mains with gets": {"a.c": GETS, "b.c": GETS},
        "two mains, one without a hole": {"a.c": "int main(void) { return 0; }\n", "b.c": flow("b")},
        "two mains with other parameters": {"a.c": "int main(int count, char *words[]) { return 0; }\n", "b.c": flow("b")},
        "one name twice": {"a.c": HELPER.replace("STATIC", "").replace("NAME", "a"), "b.c": HELPER.replace("STATIC", "").replace("NAME", "b")},
        "one static name twice": {"a.c": HELPER.replace("STATIC", "static ").replace("NAME", "a"), "b.c": HELPER.replace("STATIC", "static ").replace("NAME", "b")},
        "two mains in C++": {"a.cpp": flow("a"), "b.cpp": flow("b")},
    },
    "gaps": {
        "a header of ours that is not there": {"a.c": '#include "not_there.h"\n' + flow("a")},
        "a header of the system that is not there": {"a.c": "#include <not/there.h>\n" + flow("a")},
        "a type that nobody knows, in the function": {"a.c": "#include <not/there.h>\n" + flow("a").replace("    char words[99];\n", "    char words[99];\n    THING *thing = make_it(argv);\n")},
        "a type that nobody knows, as a parameter": {"a.c": "#include <not/there.h>\n" + FLOW.replace("void NAME(int argc, char **argv) {", "void a(int argc, char **argv, THING *thing) {").replace("NAME(argc, argv)", "a(argc, argv, 0)")},
        "a type that nobody knows, as the result": {"a.c": "#include <not/there.h>\n" + flow("a").replace("void a(", "THING a(")},
        "#error": {"a.c": "#error no\n" + flow("a")},
        "a mistake before it": {"a.c": "int f( {\n" + flow("a")},
        "a mistake in the function": {"a.c": flow("a").replace("    char words[99];\n", "    char words[99];\n    int = 5 + ;\n")},
        "a brace too many before it": {"a.c": "void f(void) { }\n}\n" + flow("a")},
        "a brace too few before it": {"a.c": "void f(void) { if (1) { \n" + flow("a")},
        "this is no C": {"a.c": "This is no C at all.\n"},
        "an umlaut and a blank": {"\u00fc b.c": flow("a")},
        "latin-1": {"a.c": flow("a") + "// \xfc LATIN\n"},
        "a K&R function": {"a.c": flow("a").replace("void a(int argc, char **argv) {", "void a(argc, argv) int argc; char **argv; {")},
        "C++ in a .c": {"a.c": "#include <string>\nclass X { public: int a; };\n" + flow("a")},
        "C++ in a .h": {"a.cpp": '#include "a.h"\n', "a.h": "#include <string>\nclass X { public: int a; };\n" + FLOW.replace("NAME", "a")},
    },
}
with tempfile.TemporaryDirectory() as folder:
    place = Path(folder)
    program = code_scan.fetch(code_scan.BUNDLE, code_scan.CHECKSUM, place)
    ours = place / "ours"
    ours.mkdir()
    (ours / "qlpack.yml").write_text(PACK)
    (ours / "problems.ql").write_text(QUERY)
    for number, (words, files) in enumerate(GROUPS[sys.argv[1]].items()):
        source, base, answer = place / f"source{number}", place / f"base{number}", place / f"{number}.sarif"
        for path, text in files.items():
            (source / path).parent.mkdir(parents=True, exist_ok=True)
            (source / path).write_bytes(text.replace("LATIN", "").encode("latin-1") if "LATIN" in text else text.encode())
        print(f"=== {words}", flush=True)
        try:
            code_scan.run_codeql(program, "cpp", "create", base, "--language=cpp", "--build-mode=none", f"--source-root={source}")
            code_scan.run_codeql(program, "cpp", "analyze", base, SUITE, ours / "problems.ql", "--format=sarif-latest", f"--output={answer}")
        except code_scan.Bad as why:
            print("   ", *why.args[:1], *why.args[-8:], sep="\n    ", flush=True)
            continue
        run = json.loads(answer.read_bytes())["runs"][0]
        for note in run["invocations"][0]["toolExecutionNotifications"]:
            name = note["descriptor"]["id"]
            if name.startswith("ours/") or name.startswith("cpp/diagnostics/") and not name.endswith("successfully-extracted-files"):
                spot = (note.get("locations") or [{}])[0].get("physicalLocation", {})
                print(f"    {name}: {unquote(spot.get('artifactLocation', {}).get('uri', '(no place)'))}:{spot.get('region', {}).get('startLine')} {note['message'].get('text', '')[:200]!r}")
        found = {}
        for one in run["results"]:
            spot = one["locations"][0]["physicalLocation"]
            found.setdefault(unquote(spot["artifactLocation"]["uri"]), []).append(f"{spot.get('region', {}).get('startLine')} {one['ruleId']}")
        for path in files:
            print(f"    {path}: {found.get(path, 'NOTHING FOUND')}", flush=True)
