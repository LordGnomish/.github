"""Edge cases for the real CodeQL. Each one is a small repository, and code_scan.py looks at it. The answers are shown, too."""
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

PY = '''import subprocess

from flask import Flask
from flask import request

app = Flask(__name__)


@app.route("/list")
def listing():
    folder = request.args.get("folder")
    subprocess.call("ls " + folder, shell=True)
    return "done"
'''
TWICE = PY.replace('subprocess.call("ls " + folder, shell=True)', 'subprocess.call("ls " + folder, shell=True); subprocess.call("cat " + folder, shell=True)')
COMMENT = PY.replace("    subprocess.call(", "    # codeql[py/command-line-injection]\n    subprocess.call(").replace("shell=True)", "shell=True)  # lgtm[py/command-line-injection]  # nosec")
JS = '''const express = require("express");
const cp = require("child_process");
const app = express();
app.get("/list", (req, res) => { cp.exec("ls " + req.query.folder); res.send("done"); });
'''
RUST = '''fn main() {
    let password = std::env::var("PASSWORD").unwrap();
    println!("the password is {}", password);
}
'''
CARGO = '[package]\nname = "small"\nversion = "0.1.0"\nedition = "2021"\n'
MODEL = '''extensions:
  - addsTo:
      pack: codeql/python-all
      extensible: barrierModel
    data:
      - ["flask", "Member[request].Member[args].Member[get].ReturnValue", "command-injection"]
      - ["subprocess", "Member[call].Argument[0]", "command-injection"]
'''
PACK = 'name: ours/models\nversion: 0.0.1\nlibrary: true\nextensionTargets:\n  codeql/python-all: "*"\ndataExtensions:\n  - "*.model.yml"\n'
CONFIG = 'name: nothing\ndisable-default-queries: true\npaths-ignore:\n  - "**"\nquery-filters:\n  - exclude:\n      id: py/command-line-injection\n'
SETTINGS = {".github/codeql/codeql-config.yml": CONFIG, ".github/codeql-config.yml": CONFIG, "codeql-config.yml": CONFIG, ".lgtm.yml": 'path_classifiers:\n  test: "**"\n'}
SETTINGS |= {".github/codeql/extensions/ours/codeql-pack.yml": PACK, ".github/codeql/extensions/ours/all.model.yml": MODEL}
SETTINGS |= {"qlpack.yml": "name: codeql/python-queries\nversion: 99.0.0\n", "codeql-workspace.yml": 'provide:\n  - "**/qlpack.yml"\n'}
SETTINGS |= {"env/pyvenv.cfg": "home = /usr/bin\n", "env/lib/x.py": PY, "setup.cfg": "[tool:x]\nexclude = *\n", ".gitattributes": "*.py linguist-vendored linguist-generated\n"}
LONG = {"web.js": JS, "long.js": JS + "// " + "x" * 5000 + "\n", "sum.js": JS + "var x = 1" + " + 1" * 5000 + ";\n", "x_min.js": JS, "y.min.ts": JS}


def entry(rule, path, place):
    return f'[[finding]]\nrule = "{rule}"\npath = "{path}"\nplace = "{place}"\nreason = "Only a trial."\nwaits_until = {code_scan.datetime.date.today()}\n'


def look(name, files, change=None):
    print(f"\n=== {name}", flush=True)
    with tempfile.TemporaryDirectory() as folder:
        for path, text in files.items():
            Path(folder, path).parent.mkdir(parents=True, exist_ok=True)
            Path(folder, path).write_text(text)
        git = ["git", "-C", folder, "-c", "user.name=x", "-c", "user.email=x@example.com"]
        for words in ["init", "-q", "-b", "main"], ["add", "--all"], ["commit", "-q", "-m", "x"]:
            subprocess.run([*git, *words], check=True)
        os.chdir(folder)
        begin = time.monotonic()
        code = code_scan.main()
        print(f"ended with {int(code)} after {time.monotonic() - begin:.0f} seconds", flush=True)
        os.chdir(HERE)


def shown(file):
    """What stands in the answer about each file, before the program looks at it."""
    names = defaultdict(set)
    for note in json.loads(file.read_bytes())["runs"][0]["invocations"][0]["toolExecutionNotifications"]:
        places = note.get("locations") or [{}]
        path = places[0].get("physicalLocation", {}).get("artifactLocation", {}).get("uri", "(no place)")
        text = note["message"].get("text", "")[:110].replace("\n", " ") if file.name.startswith("rust") and "warning" in note["descriptor"]["id"] else ""
        names[unquote(path)].add(note["descriptor"]["id"] + (f" [{text}]" if text else ""))
    for path, kinds in sorted(names.items()):
        print(f"    answer: {path[:80]!r}: {sorted(kinds)}")
    return read_answer(file)


read_answer, code_scan.read_answer = code_scan.read_answer, shown
PLACE = Path(tempfile.mkdtemp())
PROGRAM = code_scan.fetch(code_scan.BUNDLE, code_scan.CHECKSUM, PLACE)
code_scan.fetch = lambda address, checksum, place: PROGRAM
sys.argv = ["code_scan.py"]

look("Python: every setting that a repository could bring, and comments that switch a rule off", {"web.py": PY, "comment.py": COMMENT} | SETTINGS)
look("Python: two findings in one line, and one entry", {"twice.py": TWICE, ".github/code-scan.toml": entry("py/command-line-injection", "twice.py", "c458ac66e96ea89f:1")})
look("JavaScript with long lines", LONG)
kept = code_scan.SETTINGS.pop("CODEQL_EXTRACTOR_JAVASCRIPT_ALLOW_MINIFIED_FILES")
look("JavaScript with long lines, WITHOUT the variable", LONG)
code_scan.SETTINGS["CODEQL_EXTRACTOR_JAVASCRIPT_ALLOW_MINIFIED_FILES"] = kept
look("Rust: a crate", {"Cargo.toml": CARGO, "src/main.rs": RUST})
look("Rust: the same file without a Cargo.toml", {"loose/main.rs": RUST})
look("Rust: a crate with a library that nobody has", {"Cargo.toml": CARGO + '[dependencies]\nnothing-has-this-name-at-all = "99"\n', "src/main.rs": RUST})
code_scan.MOST_SECONDS = 12
look("It takes too long", {"web.py": PY})
time.sleep(1)
print("what is still running:", subprocess.run(["pgrep", "-af", "codeql|java"], capture_output=True, text=True, check=False).stdout or "nothing")
print("what is left:", [str(one) for one in Path(tempfile.gettempdir()).glob("codeql*")], [str(one) for one in Path.home().glob(".codeql*")])
shutil.rmtree(PLACE)
