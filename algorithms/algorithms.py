#!/usr/bin/env python3
"""Where does the code name an old kind of key, RSA or an elliptic curve, and who answers for it? A large quantum computer could
compute the secret half of such a key. So one that we choose ourselves, and that is not made yet, is never of these kinds alone.
Where a standard or a device still asks for one, the place stands in .github/algorithms.toml, with a reason and an end:

    [[place]]
    path = "src/door.rs"
    names = ["ES256", "P-256"]  # as they stand in NAMES, or "a key" for a key that does not say its kind
    count = 1                   # how often each of them stands there. Two entries for two purposes add up
    for = "a device decides"    # one of USES. "beside a new kind" is for the old half of a pair such as X25519MLKEM768
    reason = "The phones that sign in here make no other kind of key."  # whoever reviews the entry decides whether it is good
    owner = "architect"         # who answers for it, one of ROLES
    look_again = 2027-06-30     # after this day the check says so, and stays green
    ends = 2027-12-31           # after this day it is red. It is at most 400 days away

    [[unread]]                  # a link, a submodule, a file with a zero byte, or one of more than 5 MB
    path = "page/icon.ico"
    sha256 = "..."              # as the red line says it
    reason = "It is the icon of the page."

.github/protected.toml has to name this list in files, in the base too as soon as there is one. So a new entry needs two pull requests.

Red is a name without an entry, one that stands there more or less often than its count, an entry that is over or that nothing needs,
something that nobody can read, and a list that is not protected. Comments, documents, tests and files that only name libraries do
not count, but a file that is a key or a certificate does, wherever it lies.

It reads names in HEAD, and a name does not prove what it is used for. When a use takes the place of another one and the count stays
the same, only the reviewer can see it. It does not see a key that a program chooses without naming a kind, nor what a library or a
service uses inside, such as the signing of GitHub. A number that stands for a kind, a name that is put together while the program
runs, and a key in the middle of another file are not seen either.
"""

import ast
import base64
import collections
import datetime
import hashlib
import io
import itertools
import os
import re
import subprocess
import sys
import tomllib

LIST = ".github/algorithms.toml"
PROTECTED = ".github/protected.toml"
MOST_DAYS = 400
MOST_BYTES = 5_000_000
NAMES = """P-256 P-384 P-521 secp256r1 secp384r1 secp521r1 secp256k1 prime256v1 Curve25519 X25519 X448 Ed25519 Ed448
ES256 ES384 ES512 RS256 RS384 RS512 PS256 PS384 PS512 RSA DSA ECDSA EdDSA ECDHE ECDH Diffie-Hellman""".split()
A_KEY = "a key"
BESIDE = "beside a new kind"
USES = ("agree", "sign", "check an old signature", "keep a file closed", "a device decides", "only the name", BESIDE)
ROLES = ("owner", "architect", "platform", "auditor")
FIELDS = {"place": {"path": str, "names": list, "count": int, "for": str, "reason": str, "owner": str,
                    "look_again": datetime.date, "ends": datetime.date},
          "unread": {"path": str, "sha256": str, "reason": str}}

# Other words for some of them. 25519 and 448 stand for a key only in a name of Noise, such as Noise_XX_25519_ChaChaPoly_SHA256.
ALSO = {"P-256": ["nistP256"], "P-384": ["nistP384"], "P-521": ["nistP521"], "secp256k1": ["ES256K"],
        "RSA": [r"RSA\d+", "RSAPSS", "RSASSA", "RSAES", "genrsa"], "X25519": [r"Noise_[\w+-]*_25519"], "X448": [r"Noise_[\w+-]*_448"]}

RUN = re.compile(r"Noise_[\w+-]+|[\w-]+", re.IGNORECASE)  # Noise writes a pair of an old and a new kind with a +
NEW = re.compile(r"((?<!X)ML[-_]?(KEM|DSA)|(SLH|FN)[-_]?DSA|Kyber|Dilithium|SNTRUP|SPHINCS)\d*", re.IGNORECASE)  # XmlDsa is a DSA
# A name is a whole word, also inside of a longer one: newX25519, RSAKey, EcdsaP256. In NAMES the longer of two stands first: ECDHE, ECDH.
FORMS = "|".join(f"({'|'.join([name.replace('-', '[-_]?'), *ALSO.get(name, [])])})" for name in NAMES)  # a group for each name
WORD = re.compile(rf"(?:(?<![^\W_])|(?<=[^\W_A-Z])(?=[A-Z]))(?ai:{FORMS})(?:(?![^\W_])|(?=[A-Z][^\W\d_A-Z])|(?<=[a-z])(?=[A-Z]))")

KEY_FILES = (".pem", ".der", ".key", ".crt", ".cer", ".p12", ".pfx", ".p8", ".pub")
BLOCK = re.compile(rb"-----BEGIN ([A-Z0-9 ]+)-----(.*?)-----END", re.DOTALL)
# How a key or a certificate says its kind: numbers out of RFC 3279, 5480 and 8410. The first three are what all of theirs begin with.
NUMBERS = {"RSA": "2a864886f70d0101", "DSA": "2a8648ce3804", "ECDSA": "2a8648ce3d04", "Diffie-Hellman": "2a864886f70d010301",
           "P-256": "2a8648ce3d030107", "P-384": "06052b81040022", "P-521": "06052b81040023", "secp256k1": "06052b8104000a",
           "X25519": "06032b656e", "X448": "06032b656f", "Ed25519": "06032b6570", "Ed448": "06032b6571"}

ODD = {"120000": "a link", "160000": "a repository of its own"}
# LICENSE-MIT is a document, and license.rs is a program, in whatever language.
DOCUMENT = re.compile(r".*\.(md|markdown|rst|adoc|txt)|(licen[cs]e|notice|copying)[^.]*", re.IGNORECASE | re.DOTALL)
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


class Bad(Exception):
    """Why this is red, in words."""


def git(*words, say=None):
    """What git says. Something that was put in the place of a commit, a tree or a file with git replace does not count."""
    done = subprocess.run(["git", *words], env=os.environ | {"GIT_NO_REPLACE_OBJECTS": "1"}, input=say, capture_output=True, check=False)
    if done.returncode:
        raise Bad(f"git {words[0]} does not work: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def commit_here():
    """The commit, its tree and its parents, as its own text names them, also when the history here was cut off behind it."""
    commit = git("rev-parse", "HEAD^{commit}").decode().strip()
    head = git("cat-file", "commit", commit).decode(errors="replace").split("\n\n")[0]
    return commit, *re.findall(r"^(?:tree|parent) (\w+)$", head, re.MULTILINE)


def files_of(commit):
    """Every file of a commit, with its mode and the number that git has for its content."""
    listing = git("ls-tree", "-r", "-z", "--full-tree", commit).decode(errors="backslashreplace")
    return {path: (mode, number) for mode, number, path in re.findall(r"(\d+) \w+ (\w+)\t([^\0]+)\0", listing)}


def contents(files):
    """Each path and its content. git is asked only once. A submodule has no content here, so it gets the number of its commit."""
    numbers = "".join(f"{number}\n" for mode, number in files.values() if mode != "160000")
    answer = io.BytesIO(git("cat-file", "--batch", say=numbers.encode()))
    for path, (mode, number) in files.items():
        # For each content git says a line with the size at the end, then the content, and one more line end.
        yield path, number.encode() if mode == "160000" else answer.read(int(answer.readline().split()[2]) + 1)[:-1]


def read(files, path):
    """The content of a file. One that is not there has none."""
    return git("cat-file", "blob", files[path][1]) if path in files else b""


def left_out(path):
    """What a file is that nobody looks at, by its name alone."""
    *folders, name = path.split("/")
    if DOCUMENT.fullmatch(name):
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


def hits(text):
    """Each name in a text, and whether a new kind stands beside it in the same word."""
    old = NEW.sub(lambda new: " " * len(new[0]), text)
    for run in RUN.finditer(text) if WORD.search(old) else ():
        beside = bool(NEW.search(run[0]))
        for hit in WORD.finditer(old, run.start(), run.end()):
            yield NAMES[hit.lastindex - 1], beside


def names_in(path, raw):
    """Each name that counts in a file, once with a new kind beside it and once without, with every line in which it stands."""
    text = re.sub(r"\r\n?", "\n", raw.decode(errors="replace"))
    if path.endswith(".py"):
        text = without_texts(text)
    for endings, comment, quotes in COMMENTS:
        if f"/{path}".endswith(endings):
            text = without(text, comment, quotes)
    found = collections.defaultdict(list)
    for number, line in enumerate(text.split("\n"), 1):
        for hit in hits(line):
            found[hit].append(number)
    return found


def decoded(text):
    try:
        return base64.b64decode(text)
    except ValueError:
        return b""


def kinds_of(raw):
    """The kinds that a key or a certificate says, each one once for every block, with the line where the block begins."""
    blocks = [(raw.count(b"\n", 0, block.start()) + 1, block[1] + b" " + decoded(block[2])) for block in BLOCK.finditer(raw)]
    found = collections.defaultdict(list)
    for line, inside in blocks or [(1, raw)]:
        said = {name for name, _ in hits(inside.decode("latin-1"))}
        said |= {name for name, number in NUMBERS.items() if bytes.fromhex(number) in inside}
        for name in sorted(said) or [A_KEY]:
            found[name, False].append(line)
    return found


def why_unread(mode, raw, is_key):
    """What keeps everybody from reading a file here, or nothing."""
    if mode in ODD:
        return ODD[mode]
    if len(raw) > MOST_BYTES:
        return "a file of more than 5 MB"
    if b"\0" in raw and not is_key:
        return "a file with a zero byte"
    return None


def look(files):
    """What stands in each file that counts, how many files of each other kind there are, and what nobody can read."""
    places, left, unread = {}, collections.Counter(), {}
    for path, raw in contents(files):
        mode, is_key = files[path][0], path.lower().endswith(KEY_FILES) or raw[:99].lstrip().startswith(b"-----BEGIN ")
        if mode not in ODD and not is_key and (what := left_out(path)):
            left[what] += 1
        elif why := why_unread(mode, raw, is_key):
            unread[path] = why, hashlib.sha256(raw).hexdigest()
        elif is_key:
            places[path] = kinds_of(raw)
        elif path not in (LIST, PROTECTED):  # the reasons in them can name a kind
            places[path] = names_in(path, raw)
    return places, left, unread


def wrong(kind, entry):
    """Why an entry is not right, or nothing."""
    if type(entry) is not dict or {name: type(value) for name, value in entry.items()} != FIELDS[kind]:
        return "it has not exactly these fields, each with its kind of value: " + ", ".join(FIELDS[kind])
    if not all(value.strip() for value in entry.values() if type(value) is str):
        return "a text is empty"
    if kind == "unread":
        return None
    if not entry["names"] or any(name not in [*NAMES, A_KEY] for name in entry["names"]):
        return "names is empty, or one of them does not stand in NAMES"
    if entry["count"] < 1:
        return "count is less than 1"
    if entry["for"] not in USES:
        return "for is not one of USES"
    if entry["owner"] not in ROLES:
        return "owner is not one of ROLES"
    return "look_again is after ends" if entry["look_again"] > entry["ends"] else None


def entries_of(raw):
    """All entries of the list, under place and unread. A ValueError says why it is not right."""
    table = {"place": [], "unread": []} | tomllib.loads(raw.decode())
    if table.keys() != FIELDS.keys() or not all(type(entries) is list for entries in table.values()):
        raise ValueError("it has something else than [[place]] and [[unread]]")
    for kind, entries in table.items():
        for number, entry in enumerate(entries, 1):
            if why := wrong(kind, entry):
                raise ValueError(f"[[{kind}]] {number}: {why}")
    uses = [(entry["path"], name, entry["for"]) for entry in table["place"] for name in entry["names"]]
    uses += [entry["path"] for entry in table["unread"]]
    if len(uses) != len(set(uses)):
        raise ValueError("a name stands there twice for the same file and the same purpose, or a path twice in [[unread]]")
    return table


def is_protected(raw):
    """Does this .github/protected.toml name the list?"""
    try:
        files = tomllib.loads(raw.decode()).get("files")
    except ValueError:
        return False
    return type(files) is list and LIST in files


def protection_problems(base, head):
    """Is the list a protected file? One that is new comes in together with its protection."""
    if LIST not in head:
        return
    if not is_protected(read(head, PROTECTED)):
        yield f"{PROTECTED} does not name {LIST}. Put it into files there, so that a new entry needs two pull requests"
    if base.get(LIST, head[LIST]) != head[LIST] and not is_protected(read(base, PROTECTED)):
        yield (f"{LIST} has changed, and {PROTECTED} of the base does not name it. First put it into files there, "
               "in a pull request that leaves the list as it is")


def count_problems(entries, places):
    """Each name that stands somewhere more or less often than the entries say."""
    wanted = collections.Counter()
    for entry in entries:
        for name in entry["names"]:
            wanted[entry["path"], name, entry["for"] == BESIDE] += entry["count"]
    found = {(path, *hit): lines for path, names in places.items() for hit, lines in names.items()}
    for path, name, beside in dict.fromkeys([*found, *wanted]):
        lines, count = found.get((path, name, beside), []), wanted[path, name, beside]
        what = f"{name} {BESIDE}" if beside else name
        if not count:
            yield f"{path}:{lines[0]} names {what}, and {LIST} does not say why"
        elif not lines:
            yield f"{LIST}: {what} does not stand in {path} any more. Delete it there"
        elif len(lines) != count:
            where = ", ".join(map(str, lines[:20])) + (" and more" if len(lines) > 20 else "")
            yield f"{path} names {what} {len(lines)} times, and {LIST} says {count}. It stands in the lines {where}"


def unread_problems(entries, unread):
    """What nobody can read and no entry names as it is now, and each entry that nothing needs."""
    named = {entry["path"]: entry["sha256"] for entry in entries}
    for path, (what, number) in unread.items():
        if named.get(path) != number:
            yield f"{path} is {what}, so nobody can read it here. {LIST} needs an [[unread]] for it with the sha256 {number}"
    for path in sorted(named.keys() - unread.keys()):
        yield f"{LIST}: {path} does not need its [[unread]] any more. Delete it there"


def day_problems(entries, today):
    """Each entry that is over, or that is for too long."""
    for entry in entries:
        place, ends = f"{', '.join(entry['names'])} in {entry['path']}", entry["ends"]
        if ends < today:
            yield f"{LIST}: the time of {place} has ended on {ends}"
        if ends > today + datetime.timedelta(days=MOST_DAYS):
            yield f"{LIST}: the time of {place} is longer than {MOST_DAYS} days"


def plain(text):
    """The text as it may stand in the log. It can come from anywhere, and it brings no line, no colour and no command."""
    text = "".join(sign if sign.isprintable() else ascii(sign)[1:-1] for sign in text)
    return text.replace("##[", "## [").replace("::", ": :")  # GitHub takes both for the beginning of a command


def escaped(text, more=""):
    """The text in the form that GitHub wants inside of a command. There %0A is a line end."""
    return text.translate({ord(sign): f"%{ord(sign):02X}" for sign in "%\r\n" + more})


def reminders(entries, today):
    """A path and a sentence for each entry that somebody has to look at again."""
    for entry in entries:
        if entry["look_again"] < today <= entry["ends"]:
            place = f"{', '.join(entry['names'])} in {entry['path']}"
            yield entry["path"], f"LOOK AGAIN: {place}, since {entry['look_again']}. {entry['owner']} answers for it"


def problems(base, head, places, unread, today):
    """Every red sentence, and the entries of the list."""
    entries, red = {"place": [], "unread": []}, []
    try:
        entries = entries_of(read(head, LIST))
    except ValueError as error:
        red.append(f"{LIST} is not right: {error}")
    if not places:
        red.append("No file was looked at. So nobody knows which kinds of keys there are")
    red += [*protection_problems(base, head), *count_problems(entries["place"], places), *day_problems(entries["place"], today)]
    return red + [*unread_problems(entries["unread"], unread)], entries


def main():
    try:
        commit, tree, *parents = commit_here()
        print(f"Looked at: commit {commit}, tree {tree}, parents {' and '.join(parents) or 'none'}")
        head, today = files_of(commit), datetime.datetime.now(datetime.UTC).date()
        places, left, unread = look(head)
        red, entries = problems(files_of(parents[0]) if parents else {}, head, places, unread, today)
    except Bad as why:
        print(plain(f"RED: {why}"))
        return True
    for sentence in red:
        print(plain(f"RED: {sentence}"))
    for path, sentence in reminders(entries["place"], today):
        print(plain(sentence))
        print(f"::warning file={escaped(path, ':,')}::{escaped(plain(sentence))}")  # this one stands at the pull request
    for entry in entries["place"]:
        print(plain(f"{entry['path']}: {', '.join(entry['names'])}, for: {entry['for']}, until {entry['ends']}"))
    for entry in entries["unread"]:
        print(plain(f"{entry['path']} is not read, with a reason: {entry['reason']}"))
    if left:
        print("Not looked at:", ", ".join(f"{count} {what}" for what, count in sorted(left.items())))
    print(f"Looked at {len(places)} files. {sum(map(bool, places.values()))} of them name such a kind of key")
    return bool(red)


if __name__ == "__main__":
    sys.exit(main())
