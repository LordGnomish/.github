"""What our own question costs for C, once with the library of CodeQL and once with its tables: c_facts5.py."""
import json
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "code-scan"))
import code_scan  # noqa: E402

SUITE = "codeql/cpp-queries:codeql-suites/cpp-security-extended.qls"
PACK = 'name: ours/looks\nversion: 0.0.1\ndependencies:\n  codeql/cpp-all: "*"\n'
LIBRARY = '''/**
 * @id ours/left-out
 * @kind diagnostic
 */
import cpp
import semmle.code.cpp.ir.IR

FunctionDeclarationEntry definition(Function f) {
  result = f.getADeclarationEntry() and result.isDefinition() and
  not f.isFromUninstantiatedTemplate(_) and not exists(IRFunction known | known.getFunction() = f)
}

from Element one, string said
where
  exists(one.getFile().getRelativePath()) and (
    exists(PreprocessorBranch b | one = b and not b.wasTaken() and said = b.toString())
    or
    exists(PreprocessorElse e, PreprocessorBranch b | one = e and b.getIf() = e.getIf() and not b.wasNotTaken() and said = "#else of " + e.getIf().toString())
    or
    exists(Function f, int n | n = count(definition(f)) |
      one = min(FunctionDeclarationEntry d | d = definition(f) | d order by d.getFile().getRelativePath(), d.getLocation().getStartLine()) and
      said = f.getName() + "()" + any(string more | if n = 1 then more = "" else more = ", which is there " + n + " times"))
  )
select one, said
'''
TABLES = '''/**
 * @id ours/left-out
 * @kind diagnostic
 */
predicate place(@location_default at, string path, int line) { exists(@file file | locations_default(at, file, line, _, _, _) and files(file, path)) }

/** A condition that no file fulfils, and an else that is never needed. */
predicate condition(@preprocdirect one, string said) {
  exists(int kind | preprocdirects(one, kind, _) |
    not preproctrue(one) and exists(string head | preproctext(one, head, _) | kind = 0 and said = "#if " + head or kind = 1 and said = "#ifdef " + head or kind = 2 and said = "#ifndef " + head
      or kind = 3 and said = "#elif " + head or kind = 15 and said = "#elifdef " + head or kind = 16 and said = "#elifndef " + head)
    or
    kind = 4 and said = "#else" and exists(@ppd_branch begin, @ppd_branch b | preprocpair(begin, one) and (b = begin or preprocpair(begin, b)) and not preprocfalse(b)))
}

/** A function that is there more than once. */
predicate twice(@fun_decl one, string said) {
  exists(@function f, int n | fun_decls(one, f, _, _, _) and fun_def(one) |
    n = strictcount(@location_default at | exists(@fun_decl d | fun_decls(d, f, _, _, at) and fun_def(d))) and n > 1 and
    exists(string name | fun_decls(one, _, _, name, _) and said = name + "(), which is there " + n.toString() + " times"))
}

class Left extends @element {
  string said;
  Left() { condition(this, said) or twice(this, said) }
  string toString() { result = said }
  predicate hasLocationInfo(string path, int line, int a, int b, int c) {
    exists(@location_default at | preprocdirects(this, _, at) or fun_decls(this, _, _, _, at) | place(at, path, line) and a = 1 and b = line and c = 1)
  }
}
from Left left
select left, left.toString()
'''
with tempfile.TemporaryDirectory() as folder:
    place = Path(folder)
    program = code_scan.fetch(code_scan.BUNDLE, code_scan.CHECKSUM, place)
    ours = place / "ours"
    ours.mkdir()
    (ours / "qlpack.yml").write_text(PACK)
    (ours / "library.ql").write_text(LIBRARY)
    (ours / "tables.ql").write_text(TABLES)
    for name in [], ["library"], ["tables"], []:
        base, answer = place / f"base-{time.monotonic_ns()}", place / f"{time.monotonic_ns()}.sarif"
        code_scan.run_codeql(program, "cpp", "create", base, "--language=cpp", "--build-mode=none", f"--source-root={HERE.parent / 'copy'}")
        begin = time.monotonic()
        try:
            code_scan.run_codeql(program, "cpp", "analyze", base, SUITE, *(ours / f"{one}.ql" for one in name), "--format=sarif-latest", f"--output={answer}")
        except code_scan.Bad as why:
            print(name, *why.args[:1], *why.args[-14:], sep="\n    ", flush=True)
            continue
        print(f"=== {name or 'the suite alone'}: {time.monotonic() - begin:.0f} seconds", flush=True)
        for note in json.loads(answer.read_bytes())["runs"][0]["invocations"][0]["toolExecutionNotifications"]:
            if note["descriptor"]["id"].startswith("ours/") and note.get("locations"):
                spot = note["locations"][0]["physicalLocation"]
                print(f"    {unquote(spot['artifactLocation']['uri'])}:{spot.get('region', {}).get('startLine')} {note['message'].get('text')!r}")
