#!/usr/bin/env python3
"""CodeQL reads all code of this repository. Every finding is red, and so is every file that it has not read.

It looks at a fresh copy of HEAD. A language that has a file here and is not in SCANNED is red. In a private repository every
language is, because CodeQL may only look at public code. An action that CodeQL has not read is only named. The exceptions of a
repository stand in its .github/code-scan.toml:

    [[finding]]
    rule = "py/bad-thing"
    path = "a.py"
    place = "ff14f8f0bce2ce28:1"  # it stands at the end of the red sentence, and changes with the line
    reason = "The value comes from us, and from nobody else."
    waits_until = 2027-01-20

    [[elsewhere]]
    language = "swift"
    reason = "The job app scans it on a machine with Xcode."
    waits_until = 2027-01-20

[[unread]], [[hidden]] and [[runs]] are for Rust, and rust.py says what they need. [[hidden]] is for C and C++, too, see cpp.py. An
entry counts only when exactly the same one stands in the base too. That is HEAD^1 for a pull request, and otherwise HEAD. So it comes
first, in a pull request of its own, and waits until the day that it names, at most 30 days away. After that day it is red when nothing
needs it. One entry is for one finding, and a second one with the same place stays red.

A comment or a file with settings hides nothing from this version of CodeQL. Try that again with a new one.
"""

import argparse
import contextlib
import datetime
import hashlib
import http.client
import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True  # nothing may lie beside the files that checks.toml names
sys.path.append(str(Path(__file__).resolve().parent))  # python3 -I leaves this folder out
import cpp
import rust

BUNDLE = "https://github.com/github/codeql-action/releases/download/codeql-bundle-v2.27.7/codeql-bundle-linux64.tar.gz"
CHECKSUM = "3305b7323394d5a0e31b1804bdb6869ecb79417d14b8a7d1ae66e5fdc347ff60"
SCANNED = {"actions", "cpp", "javascript", "python", "rust"}
ENDINGS = {"javascript": ".js .mjs .cjs .jsx .ts .mts .cts .tsx", "python": ".py", "rust": ".rs", "go": ".go", "swift": ".swift"}
ENDINGS |= {"csharp": ".cs", "java-kotlin": ".java .kt", "ruby": ".rb"}
ENDINGS |= {"cpp": ".c .cc .cpp .cxx .c++ .h .hh .hpp .hxx .h++ .inl .ipp .tpp .tcc .ino .ixx .cppm"}
LANGUAGES = {ending: language for language, endings in ENDINGS.items() for ending in endings.split()}
WORKFLOW = re.compile(r"\.github/workflows/[^/]+\.ya?ml")
# Without these CodeQL stops at a file name with an umlaut, it passes over a JavaScript file with long lines and calls it read, and
# it starts a gzip.py that lies in the repository. The last one is for Rust: cargo test sets the first word, and no build the second.
SETTINGS = {"LC_ALL": "C.UTF-8", "CODEQL_EXTRACTOR_JAVASCRIPT_ALLOW_MINIFIED_FILES": "true", "PYTHONSAFEPATH": "1"}
SETTINGS |= {"CODEQL_EXTRACTOR_RUST_OPTION_CARGO_CFG_OVERRIDES": "debug_assertions,-rust_analyzer"}
LIST = ".github/code-scan.toml"
MEANS = {"finding": ("rule", "path", "place"), "elsewhere": ("language",)}  # what an entry is for
MEANS |= {"unread": ("path", "sha256"), "hidden": ("path", "behind"), "runs": ("path", "sha256")}
MOST_DAYS = 30
NOTES = "/successfully-extracted-files", "/extraction-warnings", ("/syntax-error", "/parse-error", "/extraction-errors")
QUESTIONS = {"cpp": cpp.QUESTION, "rust": rust.QUESTION}  # what we ask CodeQL besides, because it does not say it by itself
NEW = ". The entry for it is new here. It counts as soon as the base has it"
SECOND = ". Its entry is for one finding, and another one has the same place. Give each of them a line of its own"


class Bad(Exception):
    """Why CodeQL has no whole answer, in words. What stands behind them gets lines of its own."""


def git(*words):
    return subprocess.run(["git", "--no-replace-objects", *words], check=True, stdout=subprocess.PIPE).stdout


def is_private():
    """What the event says, or None when nobody knows it."""
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        private = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["repository"]["private"]
        return private if isinstance(private, bool) else None


def tracked_files():
    """The ordinary files of HEAD, in the order of git."""
    lines = os.fsdecode(git("ls-tree", "-r", "-z", "--full-tree", "HEAD")).split("\0")
    return [line.partition("\t")[2] for line in lines if line.startswith("100")]


def by_language(files):
    groups = {}
    for path in files:
        name = path.rpartition("/")[2]
        is_action = name in ("action.yml", "action.yaml") or WORKFLOW.fullmatch(path)
        language = "actions" if is_action else LANGUAGES.get(name[name.rfind("."):].lower())
        if language:
            groups.setdefault(language, []).append(path)
    return groups


def entries_of(commit):
    """What the list of a commit excuses, each with its entry. When the list is not right, a ValueError says why."""
    if not git("ls-tree", "--full-tree", commit, LIST):
        return {}
    entries = {}
    for kind, items in tomllib.loads(git("cat-file", "blob", f"{commit}:{LIST}").decode()).items():
        if kind not in MEANS or not isinstance(items, list):
            raise ValueError(f"{kind} is none of {', '.join(f'[[{one}]]' for one in MEANS)}")
        form = dict.fromkeys((*MEANS[kind], "reason"), str) | {"waits_until": datetime.date}
        for item in items:  # a text with nothing in it has no type here, so it fits nowhere
            if not isinstance(item, dict) or {field: str(value).strip() and type(value) for field, value in item.items()} != form:
                raise ValueError(f"[[{kind}]] has {', '.join(form)}, and nothing else. The last one is a day, and the others are texts")
            key = kind, *(item[field] for field in MEANS[kind])
            if key in entries:
                raise ValueError(f"it has two entries for {' '.join(key[1:])}")
            entries[key] = item
    return entries


class Report:
    """What there is to say, and what the list excuses."""

    def __init__(self):
        self.red, self.notes, self.summaries, self.needed, self.entries, self.base = [], [], [], set(), {}, {}
        try:
            self.entries = entries_of("HEAD")
        except (ValueError, subprocess.CalledProcessError) as error:
            self.add_red(f"{LIST} is not right: {error}")
        with contextlib.suppress(ValueError, subprocess.CalledProcessError):  # a list that cannot be read has no entry
            self.base = entries_of("HEAD^1" if os.environ.get("GITHUB_REF", "").startswith("refs/pull/") else "HEAD")

    def add_red(self, sentence, *behind):
        self.red += [f"RED: {sentence}", *behind]

    def needs(self, sentence, *key):
        """The sentence is red when no entry counts for it. When one counts, every run shows that."""
        if key not in self.entries:
            self.add_red(sentence)
        elif key in self.needed:
            self.add_red(sentence + SECOND)
        elif self.entries[key] != self.base.get(key):
            self.add_red(sentence + NEW)
        else:
            self.notes.append(f"{LIST}: the entry for {' '.join(key[1:])} is used: {self.entries[key]['reason']}")
        self.needed.add(key)

    def needs_for_this_content(self, sentence, kind, path):
        """The same for an entry that has the checksum of the file, so a changed file needs a new one."""
        checksum = hashlib.sha256(git("cat-file", "blob", f"HEAD:{path}")).hexdigest()
        self.needs(f"{sentence}. Its SHA-256 is {checksum}", kind, path, checksum)

    def is_left_out(self, path, line, behind):
        self.needs(f"{path}:{line} CodeQL leaves out what stands behind {behind}", "hidden", path, behind)

    def look_at_rust(self, files, source):
        """Red is code that CodeQL leaves out, and what would run while it looks. Says whether CodeQL may start."""
        for path in [path for path in files if path.endswith(".rs")]:
            for behind, line in rust.hidden((source / path).read_bytes().decode(errors="replace")).items():
                self.is_left_out(path, line, behind)
        before = len(self.red)
        for path in rust.started(files, source):
            self.needs_for_this_content(f"{path} runs while CodeQL looks, so its answer proves nothing", "runs", path)
        return len(self.red) == before

    def look_at_answer(self, language, files, read, half, broken, left, findings):
        for (path, behind), line in sorted(left.items()):
            self.is_left_out(path, line, behind)
        for path in [path for path in files if path not in read]:
            why = (half | broken).get(path, "").rpartition(" with message ")[2]
            sentence = f"CodeQL has not read {path}" + (f": {why}" if why else "")
            if language == "rust" and path not in broken:
                self.needs_for_this_content(sentence, "unread", path)
            elif language == "actions" and not WORKFLOW.fullmatch(path):  # an action need not be read
                self.notes.append(sentence)
            else:
                self.add_red(sentence)
        for (kind, rule, path, place), line, message in findings:
            self.needs(f"{path}:{line} {rule}: {message} Its place is {place}", kind, rule, path, place)

    def look_at_entries(self, is_whole):
        """Says which entries nothing needs. When an answer is missing, only those for a language are sure."""
        today = datetime.datetime.now(datetime.UTC).date()
        for key, entry in self.entries.items():
            if key in self.needed or key[0] != "elsewhere" and not is_whole:
                continue
            name, left = f"{LIST}: the entry for {' '.join(key[1:])}", (entry["waits_until"] - today).days
            if left < 0:
                self.add_red(f"{name} is not needed. Delete it")
            elif left > MOST_DAYS:
                self.add_red(f"{name} may wait for {MOST_DAYS} days at most")
            else:
                self.notes.append(f"{name} waits until {entry['waits_until']}")


def fetch(address, checksum, place):
    """Puts CodeQL into a folder, piece by piece, because it is big. With another checksum it is not even unpacked."""
    archive, digest = place / "bundle.tar.gz", hashlib.sha256()
    try:
        with urllib.request.urlopen(address, timeout=60) as answer, archive.open("wb") as file:
            while piece := answer.read(1 << 20):
                digest.update(piece)
                file.write(piece)
        if digest.hexdigest() != checksum:
            raise Bad(f"CodeQL does not start, because its checksum is {digest.hexdigest()} and not {checksum}")
        with tarfile.open(archive) as packed:
            packed.extractall(place, filter="data")
    except (OSError, ValueError, http.client.HTTPException, tarfile.TarError) as error:
        raise Bad(f"{address} could not be fetched: {error!r}") from error
    return place / "codeql" / "codeql"


def copy_head(folder):
    """Puts the ordinary files of HEAD into a folder as they are. A link would give one a second name that nobody here looks at."""
    # The .gitattributes of HEAD could leave files out or change them, so an empty tree says which attributes count.
    empty, archive = git("hash-object", "-t", "tree", os.devnull).decode().strip(), f"{folder}.tar"
    git(f"--attr-source={empty}", "archive", "--worktree-attributes", f"--output={archive}", "HEAD")
    with tarfile.open(archive) as packed:
        packed.extractall(folder, filter=lambda one, place: None if one.issym() else tarfile.data_filter(one, place))


def run_codeql(program, language, step, *words):
    """Starts CodeQL. When it takes too long, it stops with everything that it has started: that is its process group."""
    name, command = f"{language}: codeql database {step}", [program, "database", step, *words, "--threads=0"]
    environment = os.environ | SETTINGS | {"PYTHONPATH": str(program.parent / "python" / "tools")}  # PYTHONSAFEPATH needs that
    with subprocess.Popen(command, env=environment, start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as started:
        try:
            said, _ = started.communicate(timeout=30 * 60)
        except subprocess.TimeoutExpired as error:
            os.killpg(started.pid, signal.SIGKILL)
            raise Bad(f"{name} took longer than 30 minutes") from error
    if started.returncode:
        raise Bad(f"{name} ended with {started.returncode}", *said.decode(errors="replace").splitlines()[-20:])


def read_answer(file):
    """The files that CodeQL has read, those that it has read by half and those with a mistake, each with its reason, what it leaves out
    with its first line, and its findings."""
    def spot_of(one):
        spot = one["locations"][0]["physicalLocation"]
        return urllib.parse.unquote(spot["artifactLocation"]["uri"]), spot.get("region", {}).get("startLine", 1)
    answer = json.loads(file.read_bytes())
    [run] = answer["runs"]
    [call] = run["invocations"]
    notes, results, findings = call["toolExecutionNotifications"], run["results"], []
    is_good = answer["version"] == "2.1.0" and run["tool"]["driver"]["name"] == "CodeQL" and call["executionSuccessful"] is True
    if not is_good or not isinstance(notes, list) or not isinstance(results, list):
        raise ValueError("this is no whole run of CodeQL in SARIF 2.1.0")
    for one in results:
        (path, line), message = spot_of(one), one["message"]["text"]
        key = "finding", one["ruleId"], path, one.get("partialFingerprints", {}).get("primaryLocationLineHash", "-")
        if not all(isinstance(text, str) and text for text in (*key, message)):
            raise ValueError("a finding without a rule, a path or a message")
        findings.append((key, line, message.splitlines()[0]))
    placed = [(note["descriptor"]["id"], *spot_of(note), note["message"].get("text", "")) for note in notes if note.get("locations")]
    good, half, broken = ({path: said for name, path, _, said in placed if name.endswith(endings)} for endings in NOTES)
    left = {(path, " ".join(said.split())): line for name, path, line, said in sorted(placed, reverse=True) if name.endswith("/left-out")}
    return good.keys() - (half | broken), half, broken, left, findings


def scan_one(program, language, source, place):
    """What CodeQL says about one language."""
    base, answer = place / f"{language}-base", place / f"{language}.sarif"
    questions = [f"codeql/{language}-queries:codeql-suites/{language}-security-extended.qls"]
    if language in QUESTIONS:
        questions.append(place / f"{language}-ours" / "question.ql")
        questions[-1].parent.mkdir()
        questions[-1].write_text(QUESTIONS[language])
        about = {"name": f"ours/{language}", "version": "0.0.1", "dependencies": {f"codeql/{language}-all": "*"}}
        questions[-1].with_name("qlpack.yml").write_text(json.dumps(about))
    try:
        run_codeql(program, language, "create", base, f"--language={language}", "--build-mode=none", f"--source-root={source}")
        run_codeql(program, language, "analyze", base, *questions, "--format=sarif-latest", f"--output={answer}")
        return read_answer(answer)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        raise Bad(f"{language}: the answer of CodeQL is not whole: {error!r}") from error


def scan_all(report, files, groups, address, checksum):
    """One language after the other. When one of them has no whole answer, the next one goes on."""
    with tempfile.TemporaryDirectory() as folder:
        place = Path(folder)
        try:
            program = fetch(address, checksum, place)
        except Bad as why:
            report.add_red(*why.args)
            return
        copy_head(place / "source")
        for language, paths in sorted(groups.items()):
            if language == "rust" and not report.look_at_rust(files, place / "source"):
                continue
            begin = time.monotonic()
            try:
                answer = scan_one(program, language, place / "source", place)
            except Bad as why:
                report.add_red(*why.args)
                continue
            report.look_at_answer(language, paths, *answer)
            report.summaries.append(f"{language}: {len(paths)} files, {len(answer[-1])} findings, {time.monotonic() - begin:.0f} seconds")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bundle", default=BUNDLE, help="another address of CodeQL, only for the tests")
    parser.add_argument("--sha256", default=CHECKSUM, help="and its checksum")
    given = parser.parse_args()
    private = is_private()
    if private is None:
        print("RED: CodeQL may only look at public code")
        return True
    report, files = Report(), tracked_files()
    groups = by_language(files)
    if not groups:
        report.add_red("there is nothing to scan")
    for language in sorted(groups.keys() - (set() if private else SCANNED)):
        report.needs(f"{language}: this check does not scan it, for example {groups.pop(language)[0]}", "elsewhere", language)
    if private:
        report.notes.append("CodeQL did not look, because this repository is private, and it may only look at public code")
    if groups:
        scan_all(report, files, groups, given.bundle, given.sha256)
    report.look_at_entries(not private and len(report.summaries) == len(groups))  # every language with a whole answer has its line
    for line in report.red + report.notes + report.summaries:  # a name or a message may bring a sign that begins a line or hides one
        print("".join(sign if sign.isprintable() else repr(sign)[1:-1] for sign in line))
    return bool(report.red)


if __name__ == "__main__":
    sys.exit(main())
