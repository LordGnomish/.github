"""A codeql that is played: it reads every file, finds nothing by itself, and writes down its words. And a small repository for it."""
import datetime
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECK = HERE / "code_scan.py"
LIST = ".github/code-scan.toml"
# Nothing of this computer comes in: no setting of git, and no pull request that these tests run for.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
# Every test runs where it is another day than in UTC, because the day of UTC counts.
ENVIRONMENT["TZ"] = "<+14>-14" if datetime.datetime.now(datetime.UTC).hour >= 10 else "<-12>12"
CODEQL = r'''#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

outside = Path("OUTSIDE")
plan = json.loads((outside / "plan.json").read_text())
_, step, base, *words = sys.argv[1:]
base = Path(base)
given = dict(word[2:].split("=", 1) for word in words if word.startswith("--"))
if step == "create":
    root = Path(given["source-root"])
    texts = {str(path.relative_to(root)): path.read_text(errors="replace") for path in sorted(root.rglob("*")) if path.is_file()}
    base.mkdir()
    (base / "about.json").write_text(json.dumps({"language": given["language"], "texts": texts}))
    subprocess.run([sys.executable, "-S", "-c", "import gzip"], cwd=root, check=False)  # the real one does that, too
about = json.loads((base / "about.json").read_text())
language, files = about["language"], sorted(about["texts"])
about |= {"words": sys.argv[1:], "files": files, "environment": dict(os.environ)}
with (outside / "asked").open("a") as asked:
    asked.write(json.dumps(about) + "\n")
if f"{step} {language}" in plan.get("hangs", []):
    with (outside / "alive").open("w") as alive:
        subprocess.Popen(["sleep", "60"], stdout=alive)
    time.sleep(60)


def note(name, path=None, said="", level="none", line=1):
    where = {"locations": [{"physicalLocation": {"artifactLocation": {"uri": quote(path)}, "region": {"startLine": line}}}]} if path else {}
    return where | {"descriptor": {"id": name}, "level": level, "message": {"text": said}}


if step == "analyze":
    endings = {"rust": ".rs", "python": ".py", "actions": ".yml .yaml", "javascript": ".js .mjs .cjs .jsx .ts .mts .cts .tsx"}
    endings |= {"cpp": ".c .cc .cpp .cxx .c++ .h .hh .hpp .hxx .h++"}
    read = [path for path in files if path.endswith(tuple(endings[language].split())) and path not in plan.get("unread", [])]
    notes = [note(f"{language}/diagnostics/successfully-extracted-files", path) for path in read]
    notes += [note(f"{language}/baseline/expected-extracted-files", path) for path in files]
    notes += [note("cli/platform"), note(f"{language}/extractor/summary", level="note")]
    notes += [note(*one, level="warning") for one in plan.get("notes", [])]
    for question in [Path(word) for word in words if word.endswith(".ql")]:  # the one for Rust has one sentence for all of its files
        assert f'"codeql/{language}-all"' in question.with_name("qlpack.yml").read_text()
        name, sentence = re.search(r'@id (\S+).*select \w+, (.*)', question.read_text(), re.S).groups()
        notes += [note(name, path, json.loads(sentence)) for path in plan.get("lonely", [])]
        notes += [note(name, path, said, line=line) for path, line, said in plan.get("left", [])]
    invocation = {"toolExecutionNotifications": notes, "executionSuccessful": True}
    run = {"tool": {"driver": {"name": "CodeQL"}}, "invocations": [invocation], "results": plan.get("findings", {}).get(language, [])}
    answer = {"version": "2.1.0", "runs": [run]}
    for way, value in plan.get("set", []):
        place = answer
        for part in way[:-1]:
            place = place[part]
        place[way[-1]] = value
    text = plan.get("raw", json.dumps(answer))
    if text is not None:
        Path(given["output"]).write_text(text)
sys.stderr.buffer.write(plan.get("says", {}).get(f"{step} {language}", "").encode(errors="surrogateescape"))
print(f"{step} {language} is done")
sys.exit(plan.get("ends", {}).get(f"{step} {language}", 0))
'''


def finding(path="a.py", line=3, rule="py/bad-thing", message="This is bad.", place="0123456789abcdef:1"):
    """One finding, as it comes from the real program."""
    where = {"artifactLocation": {"uri": path.replace(" ", "%20")}, "region": {"startLine": line, "startColumn": 1}}
    return {"ruleId": rule, "message": {"text": message}, "locations": [{"physicalLocation": where}],
            "partialFingerprints": {"primaryLocationLineHash": place}}


def days(number):
    """The date this many days from today."""
    return str(datetime.datetime.now(datetime.UTC).date() + datetime.timedelta(days=number))


def entry(kind, *words, wait=10, reason="It has to be."):
    """One entry for the list, with these words for what it is about."""
    names = {"finding": ("rule", "path", "place"), "elsewhere": ("language",), "unread": ("path", "sha256")}
    names |= {"hidden": ("path", "behind"), "runs": ("path", "sha256")}
    texts = [f"{name} = {json.dumps(word)}\n" for name, word in zip((*names[kind], "reason"), (*words, reason), strict=True)]
    return f"[[{kind}]]\n{''.join(texts)}waits_until = {days(wait)}\n"


class Played(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.outside = Path(folder.name)
        self.repo = self.outside / "repo"
        self.repo.mkdir()
        (self.outside / "tmp").mkdir()
        self.archive = self.outside / "bundle.tar.gz"
        self.pack("codeql/codeql")
        self.git("init", "-q", "-b", "main")

    def pack(self, *names):
        """The archive that is fetched, and the played codeql lies in it under each of these names."""
        program = CODEQL.replace("OUTSIDE", str(self.outside)).encode()
        with tarfile.open(self.archive, "w:gz") as packed:
            for name in names:
                about = tarfile.TarInfo(name)
                about.size, about.mode = len(program), 0o755
                packed.addfile(about, io.BytesIO(program))

    def git(self, *words):
        subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True)

    def commit(self, files):
        """These files in a new commit. None takes a file away."""
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)
            if text is not None:
                path.write_bytes(text if isinstance(text, bytes) else text.encode())
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def start(self, plan=None, *, event='{"repository": {"private": false}}', ref="refs/heads/main", sha256=None, check=CHECK, repo="repo"):
        """Starts the check in this folder. It gives back all lines that it has said, with 0 for each number of seconds, and it has to end
        with a 1 when one of them is red, and otherwise with a 0. With event=None there is no event."""
        (self.outside / "asked").unlink(missing_ok=True)
        (self.outside / "plan.json").write_text(json.dumps(plan or {}))
        environment = ENVIRONMENT | {"GITHUB_REF": ref, "TMPDIR": str(self.outside / "tmp")}
        if event is not None:
            (self.outside / "event.json").write_text(event)
            environment["GITHUB_EVENT_PATH"] = str(self.outside / "event.json")
        checksum = sha256 or hashlib.sha256(self.archive.read_bytes()).hexdigest()
        command = [sys.executable, "-I", check, "--bundle", self.archive.as_uri(), "--sha256", checksum]
        done = subprocess.run(command, cwd=self.outside / repo, env=environment, capture_output=True, text=True, timeout=60, check=False)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(os.listdir(self.outside / "tmp"), [], "something temporary is still there")
        lines = [re.sub(r"\d+ seconds$", "0 seconds", line) for line in done.stdout.split("\n")[:-1]]
        self.assertEqual(done.returncode, any(line.startswith("RED: ") for line in lines), lines)
        return lines

    def asked(self):
        """Each start of codeql: its words, the language, its environment, and the files that lay in the source folder with their texts."""
        path = self.outside / "asked"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
