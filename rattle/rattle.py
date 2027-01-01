"""Proves all crates in Rattle of a repository, runs their tests, and compares what it finds with its list tests/native.tests.

    python3 -I rattle.py                         at the top of the repository. It fetches the two files first
    python3 -I rattle.py RELEASE BAZEL FOLDER    the same with two files that are there already

RELEASE is the release of the compiler, and BAZEL is Bazel. Both only run with the checksums below. Rattle itself lies next to the
repository, in ../rattle. action.yml puts it there. Bazel keeps everything in FOLDER, also what it fetches and unpacks. It has to be a
new one, because nobody knows who has proved what lies there already.

Green means: every .rt file is in a crate, the prover reads every .rt and .rs file of a crate, every crate is proved, every library has
a test that ran, and tests/native.tests names exactly the contracts and tests that are there. For each ensures there is a planted mistake
that the prover refuses because of it, and there is at least one. Of requires and #[total] only the number is compared: no mistake shows
that one of them refuses anything. Nobody counts any other promise, such as #[never_panics] or #![total]. Green does not mean that the
contracts are the right ones. The list has these lines:

    src/door.rt has 2 ensures, 0 requires, 1 #[total]
    src/door.rt tests nobody_comes_in
    src/door.rt refuses "wrong text" for "right text" because of only_with_a_key in opens

MODULE.bazel is the one that lies here, with the name of the repository in it. Comments do not count. MODULE.bazel.lock is the one that
lies here, byte for byte. The first line that this prints is the commit that it looks at. It is red when something else lies there too,
and when a file of a crate is a link. The last line says how many .rs files are in no crate. Nobody looks at them here.
"""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # nothing may lie beside the files that checks.toml names
sys.path.append(str(HERE.parent / "tests-stay"))  # one reader for all checks
from read_tests import blanked

ROOT = Path.cwd()
RATTLE = ROOT.parent / "rattle"
COMPILER = RATTLE / "rattle/build/rattle"
RELEASE = "a6bd5c569f2d0d807fcdf1638fa00a08abf07a3fa051013fc587f759c2a55da7"
# Nothing starts with anything else.
RIGHT = {
    "Rattle": "3237c1496bb7566637d2bacf51c67d8c984d4e56",
    "compiler": "f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0",
    "Bazel": "7f775b54bbec487efaf0f49ccda1d2ed02cd34f582edfdd6aeeec76e39ef585c",
}
ADDRESSES = {
    "release": "https://github.com/rattle-tools/rattle-toolchain/releases/download/v0.2.0/rattle-0.2.0-linux-x86_64.tar.gz",
    "bazel": "https://github.com/bazelbuild/bazel/releases/download/9.3.1/bazel-9.3.1-linux-x86_64",
}
# What a crate with a complete proof says of itself. Shims are for foreign code, which the prover can only believe.
COMPLETE = {"proved": True, "proves_on_build": True, "unproved": None, "axioms": None, "shims": None}
# What the list has the number of, in each way to write it.
COUNTED = {"ensures": r"\bensures\b", "requires": r"\brequires\b", "#[total]": r"#\s*\[\s*total\s*\]"}
# What the prover says above the goals that are still open in a function.
OPEN = r"error: `(?:\S+-)?(\w+)` has goals "
# A line of the list with a planted mistake: the file, the wrong text, the right one, and the contract with its function.
MISTAKE = r'(\S+) refuses "(.*)" for "(.+)" because of (\w+ in \w+)'


def red_if(wrong, reason):
    """Ends everything if something is wrong, and shows it if it is a list of lines."""
    if wrong:
        raise SystemExit("\n    ".join([f"red: {reason}", *(wrong if type(wrong) is list else [])]))


def run_program(command, *, timeout, **options):
    """What is built and tested here comes out of a pull request. So it gets no token of the job that calls this, and no setting."""
    return subprocess.run(command, timeout=timeout, env={"PATH": os.environ["PATH"]}, **options)


def checksum(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def read(file):
    return (ROOT / file).read_text(encoding="utf-8")


def code(file):
    """The same with blanks in place of every comment and every text, because the words in them promise nothing."""
    return blanked(read(file), "Rust")


def fetch():
    """RELEASE, BAZEL and FOLDER, next to the repository. Both files are looked at before one of them runs."""
    for name, address in ADDRESSES.items():
        run_program(["curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https", "--retry", "3",
                     "--output", str(ROOT.parent / name), address], check=True, timeout=600)
    (ROOT.parent / "bazel").chmod(0o700)
    return [ROOT.parent / name for name in ("release", "bazel", "proved")]


def unpack(release):
    red_if(checksum(release) != RELEASE, "this is another release of the compiler")
    with tarfile.open(release) as files:
        content = files.extractfile("rattle-0.2.0-linux-x86_64/rattle/build/rattle").read()
    COMPILER.parent.mkdir(exist_ok=True)
    COMPILER.write_bytes(content)
    COMPILER.chmod(0o700)


def module_lines(folder):
    """The lines of its MODULE.bazel that count. If there is no such file, there is none."""
    file = folder / "MODULE.bazel"
    return [line for line in file.read_text(encoding="utf-8").splitlines() if line and line[0] != "#"] if file.is_file() else []


def other_module_files():
    """MODULE.bazel says where Rattle lies, its lock file what Bazel fetches. Bazel itself does not notice every change in that one."""
    name, *lines = module_lines(ROOT) or [""]
    if lines != module_lines(HERE)[1:] or not re.fullmatch(r'module\(name = "[a-z][a-z0-9_]*"\)', name):
        yield "another MODULE.bazel than the one of this check"
    lock = ROOT / "MODULE.bazel.lock"
    if not lock.is_file() or lock.read_bytes() != (HERE / "MODULE.bazel.lock").read_bytes():
        yield "another MODULE.bazel.lock than the one of this check"


def commit_in(folder):
    """The commit that lies there, and below it everything that is not as in it. What git replace has put there does not count."""
    git = [shutil.which("git"), "--no-replace-objects", "-C", str(folder)]
    commit, changes = (run_program([*git, *words], check=True, capture_output=True, text=True, timeout=60).stdout
                       for words in (["rev-parse", "HEAD"], ["status", "--porcelain"]))
    return (commit + changes).strip()


def check_tools(bazel):
    here = {
        "Rattle": commit_in(RATTLE),
        "compiler": checksum(COMPILER),
        "Bazel": checksum(bazel),
    }
    wrong = [f"another {name}: {here[name]}" for name in RIGHT if here[name] != RIGHT[name]]
    red_if([*wrong, *other_module_files()], "nothing starts")


def start(bazel, way, *words, folder=None, **options):
    done = run_program([*bazel, way, "--lockfile_mode=error", *words], cwd=str(folder or ROOT), timeout=4 * 3600, **options)
    red_if(done.returncode, f"bazel {way} failed, so a proof, a test or a BUILD file is wrong\n{done.stderr or ''}")
    return done.stdout


def ask_for_rules(bazel):
    """Everything that the BUILD files declare, also what is tagged manual: each label with its facts."""
    rules = {}
    for line in start(bazel, "query", "--output=streamed_jsonproto", "//...", capture_output=True, text=True).splitlines():
        rule = json.loads(line)["rule"]
        facts = {it["name"]: it.get("stringListValue", it.get("booleanValue", it.get("stringValue"))) for it in rule["attribute"]}
        rules[rule["name"]] = {**facts, "kind": rule["ruleClass"]}
    return rules


def path(label):
    return label.replace(":", "/").strip("/")


def sources(rule):
    """The files of this repository that a crate is made of. Only a crate has a root."""
    return [path(label) for label in rule.get("srcs") or [] if "root" in rule and label.startswith("//")]


def code_of(rule):
    return [file for file in sources(rule) if file.endswith((".rt", ".rs"))]


def in_crates(rules):
    return {file for rule in rules.values() for file in sources(rule)}


def in_no_crate(rules, ending):
    return sorted({str(file.relative_to(ROOT)) for file in ROOT.glob(f"**/*{ending}")} - in_crates(rules))


def links(rules):
    """The files of the crates that are links, or lie behind one. Those for the contracts and for the proofs count too."""
    crates = [rule for rule in rules.values() if "root" in rule]
    files = {path(label) for rule in crates for kind in ("srcs", "specs", "proofs") for label in rule.get(kind) or []}
    return sorted(file for file in files if (ROOT / file).resolve() != ROOT.resolve() / file)


def libraries(rules):
    """The libraries of this repository. For each crate NAME Bazel makes NAME.tests by itself, and that one is none of ours."""
    made = {f"{label}.tests" for label, rule in rules.items() if rule["kind"] in ("_library", "_binary")}
    return [label for label, rule in rules.items() if rule["kind"] == "_library" and sources(rule) and label not in made]


def tests_in(text):
    """The functions after #[test]. If a macro makes them, each name stands alone in a line, with a colon behind it."""
    names = re.findall(r"#\[test\][^{;]*?\bfn (\$?\w+)", text)
    if any(name.startswith("$") for name in names):
        names += re.findall(r"^\s*(\w+):[ \t]*$", text, re.M)
    return [name for name in names if not name.startswith("$")]


def contracts_in(text):
    """Each contract with its function. Nobody can name one that has no name, so that is always red."""
    contracts, function = [], ""
    for new_function, name in re.findall(r"\bfn\s+(\w+)|\bensures\b\s*(\w*)", text):
        if new_function:
            function = new_function
        else:
            contracts.append(f"{name or 'a contract without a name'} in {function}")
    return contracts


def lines_of_the_sources(rules):
    red_if(in_no_crate(rules, ".rt"), "these files are in no crate, so nobody proves them")
    red_if(links(rules), "these files of a crate are links, so this commit does not say what is in them")
    lines = []
    for file in sorted(in_crates(rules)):
        text = code(file)
        numbers = ", ".join(f"{len(re.findall(form, text))} {word}" for word, form in COUNTED.items())
        lines.append(f"{file} has {numbers}")
        lines += [f"{file} tests {name}" for name in tests_in(text)]
        lines += [f"{file} needs a mistake because of {it}" for it in contracts_in(text)]
    return lines


def tests_that_ran(rules, folder):
    """Each test that ran, as the list names it, so with a file of its own crate. A library without one is red. A log in bazel-testlogs
    may lie in the repository, so none counts."""
    ran = {}
    for label, rule in rules.items():
        if rule["kind"].endswith("_test"):
            files = {name: file for file in sources(rules.get(rule.get("crate"), {})) for name in tests_in(code(file))}
            for log in folder.glob(f"base/execroot/*/bazel-out/*/testlogs/{path(label)}/test.log"):
                text = log.read_text(encoding="utf-8")
                names = re.findall(r"^ok +\S+::(\w+)$", text, re.M)
                red_if(not text.endswith(f"\n{len(names)} passed, 0 failed\n"), f"the log of {label} names other tests than it has counted")
                ran.setdefault(rule.get("crate"), []).extend(f"{files.get(name, label)} tests {name}" for name in names)
    red_if([label for label in libraries(rules) if not ran.get(f"{label}.tests")], "no test of these libraries ran")
    return [test for tests in ran.values() for test in tests]


def compare(listed, found, where):
    """Both have to be the same, name by name. An equal number is not enough."""
    wrong = [f"only in tests/native.tests: {it}" for it in (Counter(listed) - Counter(found)).elements()]
    wrong += [f"only in {where}: {it}" for it in (Counter(found) - Counter(listed)).elements()]
    red_if(wrong, f"tests/native.tests and {where} are not the same")


def look(program):
    """Whether the prover ends without an error, what it leaves open (the file, and the contract with its function), and every other error
    with the place right below it."""
    done = run_program([program], capture_output=True, text=True, timeout=1800)
    said, goals, file, function = done.stdout + done.stderr, [], "", ""
    errors = [" ".join(it[0].split()) for it in re.finditer(rf"^(?!{OPEN})error.*(?:\n +-->.*)?", said, re.M)]
    for line in said.splitlines():
        if line.startswith(("error", "warning")):
            file, function = "", ""  # What stands below belongs to this one, and to nothing above.
        if found := re.match(OPEN, line):
            function = found[1]
        elif found := re.match(r" +--> (.+):\d+:\d+$", line):
            file = found[1]
        # The goal of a contract starts with "returns". Any other goal keeps its whole name.
        elif found := re.match(r" +goal (?:returns\S*-clause-)?([^\s,]+)(?:, line \d+)? : ", line):
            goals.append((file, f"{found[1]} in {function}"))
    return done.returncode == 0, goals, errors


def every_file_is_compiled(bazel, rules):
    """A target can name a file that no `mod` pulls in. So in a copy each file gets a bracket too many, and the prover has to find it."""
    left = {file for rule in rules.values() for file in code_of(rule)}
    with tempfile.TemporaryDirectory() as folder:
        copy, program = Path(folder, "copy"), str(Path(folder, "look"))
        Path(folder, "rattle").symlink_to(RATTLE)
        shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "bazel-*"))
        for label, rule in rules.items():
            # Only this kind of target also compiles the files that have nothing but tests.
            if rule["kind"] != "_dev" or not label.endswith(".tests.dev") or not code_of(rule):
                continue
            start(bazel, "run", f"--script_path={program}", label, folder=copy, capture_output=True, text=True)
            red_if(look(program) != (True, [], []), f"the prover refuses {label} before anything is changed")
            for file in code_of(rule):
                right = (copy / file).read_bytes()
                (copy / file).write_bytes(right + b"\n}\n")
                line, said = right.count(b"\n") + 2, look(program)
                if said != (False, [], [f"error: expected an item --> {file}:{line}:1"]):
                    red_if(said[2] or True, f"nobody compiles {file}, although it stands in {label}")
                (copy / file).write_bytes(right)
                left.discard(file)
    red_if(sorted(left), "the name of their crate has a dot, so nobody can see whether these files are compiled")


def plant(bazel, rules, mistakes):
    """Plants one mistake after the other in a copy of the repository. The prover has to refuse each of them."""
    with tempfile.TemporaryDirectory() as folder:
        copy, program, ready = Path(folder, "copy"), str(Path(folder, "look")), None
        Path(folder, "rattle").symlink_to(RATTLE)
        for mistake in mistakes:
            file, wrong, right, contract = mistake.groups()
            if file != ready:
                shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "bazel-*"), dirs_exist_ok=True)
                # Bazel writes a program that has the prover look at one crate. That takes seconds, a proof takes minutes.
                crate = next(label for label, rule in rules.items() if rule["kind"] == "_dev" and file in sources(rule))
                start(bazel, "run", f"--script_path={program}", crate, folder=copy, capture_output=True, text=True)
                red_if(look(program) != (True, [], []), f"the prover refuses {file} before a mistake is planted")
                ready = file
            (copy / file).write_text(read(file).replace(right, wrong), encoding="utf-8")
            fine, goals, errors = look(program)
            red_if(errors, f"this mistake does not even compile, so it says nothing about the contract\n    {mistake[0]}")
            red_if(fine or (file, contract) not in goals,
                   f"the prover does not refuse this mistake because of this contract\n    {mistake[0]}")
            others = sorted({goal for _, goal in goals} - {contract})
            print(f"{mistake[0]}. Also open: {', '.join(others) or 'nothing'}", flush=True)


def prove(release, program, folder):
    commit, *changes = commit_in(ROOT).splitlines()
    print(f"commit {commit}", flush=True)
    red_if(changes, "something here is not as in this commit")
    red_if(folder.exists(), "FOLDER has to be a new one, because nobody knows who has proved what lies there")
    unpack(release)
    check_tools(program)
    bazel = [str(program), "--batch", "--ignore_all_rc_files", f"--output_user_root={folder}", f"--output_base={folder}/base"]
    rules = ask_for_rules(bazel)
    # A crate has to say each of these facts itself. One that is missing is as red as a wrong one.
    incomplete = [label for label, rule in rules.items()
                  if any(rule.get(fact, "missing" if "root" in rule else it) != it for fact, it in COMPLETE.items())]
    red_if(incomplete, "the proof of these would not be complete")

    lines = [line for line in read("tests/native.tests").splitlines() if line and not line.startswith("#")]
    mistakes = [it for it in (re.fullmatch(MISTAKE, line) for line in lines) if it]
    listed = [line for line in lines if not re.fullmatch(MISTAKE, line)]
    tests = [line for line in listed if " tests " in line]
    names = [line.split()[-1] for line in tests]
    listed += sorted({f"{it[1]} needs a mistake because of {it[4]}" for it in mistakes})
    compare(listed, lines_of_the_sources(rules), "the sources")
    red_if(not mistakes, "tests/native.tests has no planted mistake, so nothing shows that the prover refuses anything")
    red_if([it[0] for it in mistakes if read(it[1]).count(it[3]) != 1], "the text that a mistake replaces stands exactly once in its file")
    red_if([name for name in names if names.count(name) > 1], "the name of a test stands only once in the whole repository")

    # One step at a time: a proof of Rattle's own library needs most of the memory of a machine.
    start(bazel, "test", "--jobs=1", "--keep_going", "--nocache_test_results", "--test_output=errors",
          *(label for label, rule in rules.items() if rule["kind"] != "_dev"))
    compare(tests, tests_that_ran(rules, folder), "the run")
    every_file_is_compiled(bazel, rules)
    plant(bazel, rules, mistakes)
    print(f"green: all crates are proved, {len(names)} tests ran, and the prover refused {len(mistakes)} planted mistakes")
    if others := in_no_crate(rules, ".rs"):
        print(f".rs files in no crate, so nobody looks at them here: {len(others)}, the first one is {others[0]}")


if __name__ == "__main__":
    files = [Path(word).absolute() for word in sys.argv[1:]] or fetch()
    if len(files) != 3:
        raise SystemExit(__doc__)
    prove(*files)
