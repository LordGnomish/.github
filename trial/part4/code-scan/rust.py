"""What is special about Rust: cargo starts code while CodeQL looks, and CodeQL sees only one build.

cargo starts build scripts and macros. One of the repository itself could change what CodeQL says, so without an entry for each of
their files CodeQL does not look at Rust at all:

    [[runs]]
    path = "build.rs"
    sha256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"  # a changed file needs a new entry
    reason = "It writes the version into a file, and nothing else."
    waits_until = 2027-01-20

It says nothing about other files that this one takes in, and nothing about a program that a .cargo/config.toml names. Whoever writes
the entry has to look at them, too. Those of the libraries from outside run as well. The job has no secret and only few rights, so the
worst that they can do is to change this one answer.

CodeQL sees what cargo test --all-features builds on Linux. It leaves out without a word what only another build has, and that needs
an entry for each file and condition. A condition that a macro puts together out of pieces nobody finds here:

    [[hidden]]
    path = "src/main.rs"
    behind = 'cfg(not(any(test,panic="abort")))'  # as the red sentence says it, without blanks
    reason = "It only stops a build with wrong settings."
    waits_until = 2027-01-20

[[unread]] has a path and a sha256, too. It is for a file that CodeQL has not read, or only by half, and for one that no crate has:
CodeQL knows its words, but not what they mean, and finds next to nothing in it.

All this is so in the version of CodeQL that code_scan.py names. Whoever takes a new one tries it again.
"""

import json
import os
import re
import tomllib

PACK = 'name: ours/rust\nversion: 0.0.1\ndependencies:\n  codeql/rust-all: "*"\n'
# CodeQL calls a file read that no crate has, so this asks its tables. Its library knows that too, but it takes half a minute more.
QUERY = """/**
 * @id ours/extraction-warnings
 * @kind diagnostic
 */
class Lonely extends @file {
  Lonely() { exists(@location_default at | diagnostics(_, _, "semantics", _, _, at) and locations_default(at, this, _, _, _, _)) }
  string toString() { files(this, result) }
  predicate hasLocationInfo(string path, int a, int b, int c, int d) { files(this, path) and a = 0 and b = 0 and c = 0 and d = 0 }
}
from Lonely file
select file, "no crate has it"
"""
# The build that CodeQL sees: 1 is yes, and 0 is no. It has all features, too.
WORDS = {"true": 1, "test": 1, "debug_assertions": 1, "unix": 1}
WORDS |= {"false": 0, "windows": 0, "miri": 0, "doc": 0, "doctest": 0, "rust_analyzer": 0}
VALUES = {"target_os": "linux", "target_family": "unix", "target_env": "gnu", "target_arch": "x86_64", "target_endian": "little"}
VALUES |= {"target_pointer_width": "64", "panic": "unwind"}
# Where a condition stands: in an attribute, also behind another condition, and in a macro that chooses between several.
HIDES = re.compile(r"#\s*!?\s*\[\s*(?:cfg_attr\s*\([^]]*?\W)?(cfg)\s*\(|\b(cfg_(?:if|match|select))\s*!")
WORD = re.compile(r'"[^"]*"|\w+|\S')


def write_query(folder):
    """Our own question to CodeQL, because it calls a file read that no crate has."""
    folder.mkdir()
    (folder / "qlpack.yml").write_text(PACK)
    (folder / "no_crate.ql").write_text(QUERY)
    return folder / "no_crate.ql"


def started_by(path, files, source):
    """What cargo starts because of this Cargo.toml: a build script, and all code of a macro. When that is not clear, the file itself."""
    folder = os.path.dirname(path)
    try:
        about = tomllib.loads((source / path).read_bytes().decode())
        build = (about.get("package") or about.get("project", {})).get("build", True)
        script = os.path.normpath(os.path.join(folder, "build.rs" if isinstance(build, bool) else build))
        found = {script}.intersection(files) if build else set()
        if isinstance(build, str) and not found:
            found.add(path)
        if re.search(r'"proc[-_]macro"(?!: false)', json.dumps(about.get("lib", {}))):
            found |= {path, *(one for one in files if one.endswith(".rs") and one.startswith(os.path.join(folder, "")))}
        return found
    except (ValueError, TypeError, AttributeError):
        return {path}


def started(files, source):
    """The files that cargo starts when CodeQL looks at Rust, and the settings that can name a program."""
    found = {path for path in files if path.endswith((".cargo/config.toml", ".cargo/config", "rust-project.json"))}
    for path in files:
        if os.path.basename(path) == "Cargo.toml":
            found |= started_by(path, files, source)
    return sorted(found)


def is_seen(words):
    """Takes one condition from the front of these words. Does it hold in the build that CodeQL sees? 0.5 means that nobody knows."""
    word, after = words.pop(0), words[:1]
    if after == ["="]:
        value = words[1].strip('"')
        del words[:2]
        return 1 if word == "feature" else int(VALUES[word] == value) if word in VALUES else 0.5
    if after != ["("]:
        return WORDS.get(word, 0.5)
    parts = []
    while words and words.pop(0) != ")":
        if words and words[0] != ")":  # there can be a comma at the end, or no part at all
            parts.append(is_seen(words))
    if word == "not" and parts:
        return 1 - parts[0]
    return max(parts, default=0) if word == "any" else min(parts, default=1) if word in ("all", "cfg") else 0.5


def hidden(text):
    """The conditions in this text that CodeQL leaves out, without blanks, each with the first line where it stands."""
    found = {}
    for start in (one.start(one.lastindex) for one in HIDES.finditer(text)):
        words = WORD.findall(text[start:start + 2000])
        rest = [*words, ""]
        if is_seen(rest) != 1 or not rest:  # when nothing is left, this condition is longer than that
            found.setdefault("".join(words[:len(words) + 1 - len(rest)]), text.count("\n", 0, start) + 1)
    return found
