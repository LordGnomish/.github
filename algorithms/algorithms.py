#!/usr/bin/env python3
"""Where does the code name an old kind of key, RSA or an elliptic curve, and who answers for it? A large quantum computer could
compute the secret half of such a key. So one that we choose ourselves, and that is not made yet, is never of these kinds alone.
Where a standard or a device still asks for one, the place stands in .github/algorithms.toml, with a reason and an end:

    [[place]]
    path = "src/door.rs"
    names = ["ES256", "P-256"]  # as they stand in NAMES
    for = "a device decides"    # one of USES
    reason = "The phones that sign in here make no other kind of key."  # whoever reviews the entry decides whether it is good
    owner = "architect"         # who answers for it: a role, and never the name of a person
    look_again = 2027-06-30     # after this day the check says so, and stays green
    ends = 2027-12-31           # after this day it is red. It is at most 400 days away

Red is a place without an entry, an entry without its place, and one that is over. Comments, documents, tests and files that only
name libraries do not count. It reads names in HEAD and nothing else. So it cannot see a library that uses such a kind by itself, a
number that stands for one, a name that is put together while the program runs, and the kind of a key or a certificate in a file.
"""

import ast
import collections
import datetime
import io
import itertools
import re
import subprocess
import sys
import tomllib

LIST = ".github/algorithms.toml"
MOST_DAYS = 400
NAMES = """P-256 P-384 P-521 secp256r1 secp384r1 secp521r1 secp256k1 prime256v1 Curve25519 X25519 X448 Ed25519 Ed448
ES256 ES384 ES512 RS256 RS384 RS512 PS256 PS384 PS512 RSA DSA ECDSA EdDSA ECDHE ECDH Diffie-Hellman""".split()
USES = ("agree", "sign", "check an old signature", "keep a file closed", "a device decides", "only the name")
FIELDS = {"path": str, "names": list, "for": str, "reason": str, "owner": str, "look_again": datetime.date, "ends": datetime.date}

RUN = re.compile(r"[\w-]+")
SAFE = re.compile(r"ML[-_]?KEM|(ML|SLH|FN)[-_]?DSA|Kyber|Dilithium|SNTRUP|SPHINCS", re.IGNORECASE)
# A name is a whole word, also inside of a longer one: newX25519, RSAKey, EcdsaP256. In NAMES the longer of two stands first: ECDHE, ECDH.
WORD = re.compile(rf"(?:(?<![^\W_])|(?<=[^\W_A-Z])(?=[A-Z]))((?ai:{'|'.join(NAMES).replace('-', '[-_]?')}))"
                  r"(?:(?![^\W_])|(?=[A-Z][^\W\d_A-Z])|(?<=[a-z])(?=[A-Z]))")
SPELLED = {name.replace("-", "").lower(): name for name in NAMES}

DOCUMENT = re.compile(r".*\.(md|markdown|rst|adoc|txt)|(licen[cs]e|notice|copying).*", re.IGNORECASE | re.DOTALL)
LIBRARIES = (".lock", ".lockb", ".lockfile", ".sum", "-lock.json", ".lock.json", "-lock.yaml", "/npm-shrinkwrap.json", "/Package.resolved",
             "/Cargo.toml", "/package.json", "/pyproject.toml", "/go.mod", "/Package.swift", "/MODULE.bazel")
TEST_FOLDERS = {"test", "tests", "__tests__", "testdata", "fixtures", "e2e"}
TEST = re.compile(r"tests?|test_.*|.*(_tests?|\.test|\.spec|Tests?)", re.DOTALL)

HASHES = tuple(""".py .sh .bash .toml .yml .yaml .cfg .conf .ini .service .socket .timer .rb .tf .bzl .bazel .mk .nix
/Dockerfile /Containerfile /Makefile /Caddyfile /Justfile""".split())
SLASHES = tuple(".rs .swift .js .mjs .cjs .jsx .ts .mts .cts .tsx .c .cc .cpp .cs .h .hh .hpp .go .java .kt .proto .css .m".split())
# What does not count in which files. Behind an odd number of these quotes it perhaps stands inside of a text, and then it counts.
COMMENTS = (
    (HASHES, re.compile(r"(?<!\S)#.*"), "\"'"),
    (SLASHES, re.compile(r"(?<![^\s;{}(),])(//.*|/\*[\s\S]*?\*/)"), '"'),
    ((".html", ".htm", ".xml", ".svg", ".plist", ".vue"), re.compile(r"<!--[\s\S]*?-->"), ""),
    ((".rs",), re.compile(r"^#\[cfg\(test\)\]\n(#\[.*\n)*(pub )?mod \w+ \{\n[\s\S]*?^\} *$", re.MULTILINE), ""),
)


def git(*words, say=None):
    return subprocess.run(["git", *words], input=say, stdout=subprocess.PIPE, check=True).stdout


def left_out(path):
    """What a file is that nobody looks at, by its name alone."""
    *folders, name = path.split("/")
    if DOCUMENT.fullmatch(name) and not name.endswith(HASHES + SLASHES):  # license.rs is a program
        return "documents"
    if f"/{name}".endswith(LIBRARIES):
        return "lists of libraries"
    if TEST_FOLDERS.intersection(folder.lower() for folder in folders) or TEST.fullmatch(name.rsplit(".", 1)[0]):
        return "tests"
    return None


def without(text, comment, quotes):
    """The text without these comments, and with all of its lines."""
    kept, done, at = [], 0, 0
    while found := comment.search(text, at):
        line = text.rfind("\n", 0, found.start()) + 1
        if any(text.count(quote, line, found.start()) % 2 for quote in quotes):
            at = found.start() + 1
            continue
        kept += [text[done:found.start()], " ", "\n" * found[0].count("\n")]
        done = at = found.end()
    return "".join(kept) + text[done:]


def without_texts(text):
    """A file in Python without the texts that are a whole statement. One that ast cannot read keeps them."""
    try:
        nodes = ast.walk(ast.parse(text))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return text
    raw = bytearray(text.encode())  # ast counts bytes
    lines = [0, *itertools.accumulate(len(line) + 1 for line in raw.split(b"\n"))]
    for node in nodes:
        if isinstance(node, ast.Expr) and isinstance(getattr(node.value, "value", None), str):
            place = slice(lines[node.lineno - 1] + node.col_offset, lines[node.end_lineno - 1] + node.end_col_offset)
            raw[place] = re.sub(rb"[^\n]", b" ", raw[place])
    return raw.decode()


def names_in(path, raw):
    """Each name that counts in a file, with the first line in which it stands."""
    text = re.sub(r"\r\n?", "\n", raw.decode(errors="replace"))
    if path.endswith(".py"):
        text = without_texts(text)
    for endings, comment, quotes in COMMENTS:
        if f"/{path}".endswith(endings):
            text = without(text, comment, quotes)
    found = {}
    for number, line in enumerate(text.split("\n"), 1):
        for word in WORD.findall(" ".join(run for run in RUN.findall(line) if not SAFE.search(run))):
            found.setdefault(SPELLED[re.sub("[-_]", "", word).lower()], number)
    return found


def look():
    """The list, the names in each file that was looked at, and which files were not."""
    listing = git("ls-tree", "-r", "-z", "--full-tree", "HEAD").decode(errors="backslashreplace")
    files, left, unread = {}, collections.Counter(), []
    for mode, number, path in re.findall(r"(\d+) \w+ (\w+)\t([^\0]+)\0", listing):
        if mode not in ("100644", "100755"):
            unread.append(path)
        elif why := left_out(path):
            left[why] += 1
        else:
            files[path] = number
    # git is asked only once. For each content it says a line with the size at the end, then the content, and one more line end.
    answer = io.BytesIO(git("cat-file", "--batch", say="".join(f"{number}\n" for number in files.values()).encode()))
    raws = {path: answer.read(int(answer.readline().split()[2]) + 1)[:-1] for path in files}
    raw_list = raws.pop(LIST, b"")
    unread += [path for path, raw in raws.items() if b"\0" in raw]
    return raw_list, {path: names_in(path, raw) for path, raw in raws.items() if b"\0" not in raw}, left, unread


def wrong(entry):
    """Why an entry is not right, or nothing."""
    if type(entry) is not dict or {name: type(value) for name, value in entry.items()} != FIELDS:
        return "it has not exactly these fields, each with its kind of value: " + ", ".join(FIELDS)
    if not all(entry[name].strip() for name in ("path", "reason", "owner")):
        return "a text is empty"
    if not entry["names"] or any(name not in NAMES for name in entry["names"]):
        return "names is empty, or one of them does not stand in NAMES"
    if entry["for"] not in USES:
        return "for is not one of USES"
    return "look_again is after ends" if entry["look_again"] > entry["ends"] else None


def entries_of(raw):
    """All entries of the list. A ValueError says why it is not right."""
    table = tomllib.loads(raw.decode())
    entries = table.pop("place", [])
    if table or type(entries) is not list:
        raise ValueError("it has something else than [[place]]")
    for number, entry in enumerate(entries, 1):
        if why := wrong(entry):
            raise ValueError(f"entry {number}: {why}")
    uses = [(entry["path"], name, entry["for"]) for entry in entries for name in entry["names"]]
    if len(uses) != len(set(uses)):
        raise ValueError("a name stands there twice for the same file and the same purpose")
    return entries


def judge(entries, places, today):
    """The red sentences, and those that only remind."""
    excused = {(entry["path"], name) for entry in entries for name in entry["names"]}
    red = [f"{path}:{line} names {name}, and {LIST} does not say why"
           for path, names in places.items() for name, line in names.items() if (path, name) not in excused]
    again = []
    for entry in entries:
        path, names, ends = entry["path"], entry["names"], entry["ends"]
        place = f"{', '.join(names)} in {path}"
        red += [f"{LIST}: {name} does not stand in {path} any more. Delete it there" for name in names if name not in places.get(path, ())]
        if ends < today:
            red.append(f"{LIST}: the time of {place} has ended on {ends}")
        if ends > today + datetime.timedelta(days=MOST_DAYS):
            red.append(f"{LIST}: the time of {place} is longer than {MOST_DAYS} days")
        if entry["look_again"] < today <= ends:
            again.append(f"{place}, since {entry['look_again']}. {entry['owner']} answers for it")
    return red, again


def main():
    raw, places, left, unread = look()
    entries, red = [], []
    try:
        entries = entries_of(raw)
    except ValueError as error:
        red.append(f"{LIST} is not right: {error}")
    if not places:
        red.append("No file was looked at. So nobody knows which kinds of keys there are")
    more, again = judge(entries, places, datetime.date.today())
    lines = [f"RED: {sentence}" for sentence in red + more] + [f"LOOK AGAIN: {sentence}" for sentence in again]
    lines += [f"{entry['path']}: {', '.join(entry['names'])}, for: {entry['for']}, until {entry['ends']}" for entry in entries]
    if left:
        lines.append("Not looked at: " + ", ".join(f"{count} {what}" for what, count in sorted(left.items())))
    if unread:
        lines.append(f"Could not read, because of a zero byte or because it is no ordinary file: {', '.join(unread)}")
    lines.append(f"Looked at {len(places)} files. {sum(map(bool, places.values()))} of them name such a kind of key")
    for line in lines:
        print(" ".join(line.splitlines()))  # the name of a file can have a line end in it
    return bool(red or more)


if __name__ == "__main__":
    sys.exit(main())
