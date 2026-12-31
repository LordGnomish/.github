"""One look for each program in C: c_facts3.py. The other files with a main are not there in that look."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "code-scan"))
import code_scan  # noqa: E402

SUITE = "codeql/cpp-queries:codeql-suites/cpp-security-extended.qls"
PACK = 'name: ours/looks\nversion: 0.0.1\ndependencies:\n  codeql/cpp-all: "*"\n'
LEFT = '''/**
 * @id ours/left-out
 * @kind diagnostic
 */
class Branch extends @preprocdirect {
  Branch() { this instanceof @ppd_branch and not preproctrue(this) or this instanceof @ppd_else and forex(@ppd_branch begin | preprocpair(begin, this) | not preprocfalse(begin)) }
  string toString() { exists(string head | preproctext(this, head, _) and result = head) or not preproctext(this, _, _) and result = "#else" }
  predicate hasLocationInfo(string path, int line, int a, int b, int c) {
    exists(@location_default at, @file file | preprocdirects(this, _, at) and locations_default(at, file, line, a, b, c) and files(file, path))
  }
}
from Branch b
select b, b.toString()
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
select t, t.toString()
'''


def look(program, place, name, files, source):
    """Which findings CodeQL has in these files alone, what it leaves out, and which functions it has twice."""
    folder, base, answer = place / f"{name}-source", place / f"{name}-base", place / f"{name}.sarif"
    for path in files:
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source / path, folder / path)
    begin = time.monotonic()
    try:
        code_scan.run_codeql(program, "cpp", "create", base, "--language=cpp", "--build-mode=none", f"--source-root={folder}")
        middle = time.monotonic()
        code_scan.run_codeql(program, "cpp", "analyze", base, SUITE, place / "ours" / "left.ql", place / "ours" / "twice.ql", "--format=sarif-latest", f"--output={answer}")
    except code_scan.Bad as why:
        return [f"    {why.args[0]}", *[f"        {line}" for line in why.args[-10:]]]
    run = json.loads(answer.read_bytes())["runs"][0]
    lines = [f"    create {middle - begin:.0f} s, analyze {time.monotonic() - middle:.0f} s, {len(files)} files, {len(run['results'])} findings"]
    for note in run["invocations"][0]["toolExecutionNotifications"]:
        if note["descriptor"]["id"].startswith("ours/"):
            spot = (note.get("locations") or [{}])[0].get("physicalLocation", {})
            path = unquote(spot.get("artifactLocation", {}).get("uri", ""))
            if path and (folder / path).exists():
                lines.append(f"      {note['descriptor']['id']}: {path}:{spot.get('region', {}).get('startLine')} {note['message'].get('text')!r}")
    for one in run["results"]:
        spot = one["locations"][0]["physicalLocation"]
        lines.append(f"      FOUND {unquote(spot['artifactLocation']['uri'])}:{spot.get('region', {}).get('startLine')} {one['ruleId']} {one['message']['text'][:140]!r}")
    return lines


copy = HERE.parent / "copy"
listed = subprocess.run(["git", "-C", copy, "ls-files"], capture_output=True, text=True, check=True).stdout.splitlines()
files = [path for path in listed if path.endswith((".c", ".h"))]
mains = [path for path in files if re.search(r"(?m)^\s*(static\s+)?int\s+main\s*\(", (copy / path).read_text())]
with tempfile.TemporaryDirectory() as folder:
    place = Path(folder)
    program = code_scan.fetch(code_scan.BUNDLE, code_scan.CHECKSUM, place)
    (place / "ours").mkdir()
    (place / "ours" / "qlpack.yml").write_text(PACK)
    (place / "ours" / "left.ql").write_text(LEFT)
    (place / "ours" / "twice.ql").write_text(TWICE)
    print("=== all files together", *look(program, place, "all", files, copy), sep="\n", flush=True)
    others = [path for path in files if path not in mains]
    begin = time.monotonic()
    for number, one in enumerate(mains):
        print(f"=== {one}", *look(program, place, f"alone{number}", [*others, one], copy), sep="\n", flush=True)
    print(f"one after the other: {time.monotonic() - begin:.0f} seconds for {len(mains)} programs", flush=True)
    begin = time.monotonic()
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda number: look(program, place, f"together{number}", [*others, mains[number]], copy), range(len(mains))))
    print(f"four at the same time: {time.monotonic() - begin:.0f} seconds", *(answer[0] for answer in answers), sep="\n", flush=True)
