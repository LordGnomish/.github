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

.github/protected.toml has to name this list in files. Then a new entry needs two pull requests, like every protected file.

Red is a place without an entry, an entry without its place, one that is over, and a list that nothing protects. Comments, documents,
tests and files that only name libraries do not count. It reads names in HEAD and nothing else. So it does not see a key that a
program chooses without naming a kind, nor what a library or a service uses inside, such as the signing of GitHub. A number that
stands for a kind, a name that is put together while the program runs, and the kind of a key that lies in a file are not seen either.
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
PROTECTED = ".github/protected.toml"
MOST_DAYS = 400
NAMES = """P-256 P-384 P-521 secp256r1 secp384r1 secp521r1 secp256k1 prime256v1 Curve25519 X25519 X448 Ed25519 Ed448
ES256 ES384 ES512 RS256 RS384 RS512 PS256 PS384 PS512 RSA DSA ECDSA EdDSA ECDHE ECDH Diffie-Hellman""".split()
USES = ("agree", "sign", "check an old signature", "keep a file closed", "a device decides", "only the name")
FIELDS = {"path": str, "names": list, "for": str, "reason": str, "owner": str, "look_again": datetime.date, "ends": datetime.date}

# Other words for some of them. 25519 and 448 stand for a key only in a name of Noise, such as Noise_XX_25519_ChaChaPoly_SHA256.
ALSO = {"P-256": ["nistP256"], "P-384": ["nistP384"], "P-521": ["nistP521"], "secp256k1": ["ES256K"],
        "RSA": [r"RSA\d+", "RSAPSS", "RSASSA", "RSAES", "genrsa"], "X25519": [r"Noise_[\w+-]*_25519"], "X448": [r"Noise_[\w+-]*_448"]}

RUN = re.compile(r"Noise_[\w+-]+|[\w-]+", re.IGNORECASE)  # Noise writes a pair of an old and a new kind with a +
SAFE = re.compile(r"(?:ML[-_]?KEM|Kyber)(?:[-_]?(?:512|768|1024))?|(?:ML|SLH|FN)[-_]?DSA|Dilithium|SNTRUP(?:761)?|SPHINCS", re.IGNORECASE)
# Blank only the post-quantum piece where it stands. A classical name beside it still counts; a mixed name is no excuse by itself and needs its reviewed entry.
# A name is a whole word, also inside of a longer one: newX25519, RSAKey, EcdsaP256. In NAMES the longer of two stands first: ECDHE, ECDH.
FORMS = "|".join(f"({'|'.join([name.replace('-', '[-_]?'), *ALSO.get(name, [])])})" for name in NAMES)  # a group for each name
WORD = re.compile(rf"(?:(?<![^\W_])|(?<=[^\W_A-Z])(?=[A-Z]))(?ai:{FORMS})(?:(?![^\W_])|(?=[A-Z][^\W\d_A-Z])|(?<=[a-z])(?=[A-Z]))")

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


def git(*words, say=None):
    return subprocess.run(["git", *words], input=say, stdout=subprocess.PIPE, check=True).stdout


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
        # A post-quantum-looking piece hides only itself, not a classical name in the same token.
        for hit in WORD.finditer(" ".join(SAFE.sub(" ", run) for run in RUN.findall(line))):
            found.setdefault(NAMES[hit.lastindex - 1], number)
    return found


def look():
    """Both lists, the content of each file that is looked at, and which files are not."""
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
    lists = [raws.pop(path, b"") for path in (LIST, PROTECTED)]  # the reasons in them can name a kind
    unread += [path for path, raw in raws.items() if b"\0" in raw]
    return lists, {path: raw for path, raw in raws.items() if b"\0" not in raw}, left, unread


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


def is_protected(raw):
    """Does this .github/protected.toml name the list?"""
    try:
        files = tomllib.loads(raw.decode()).get("files")
    except ValueError:
        return False
    return type(files) is list and LIST in files


def judge(entries, places, protected, today):
    """The red sentences, and a path and a sentence for each entry that somebody has to look at again."""
    excused = {(entry["path"], name) for entry in entries for name in entry["names"]}
    red = [f"{path}:{line} names {name}, and {LIST} does not say why"
           for path, names in places.items() for name, line in names.items() if (path, name) not in excused]
    if not places:
        red.append("No file was looked at. So nobody knows which kinds of keys there are")
    if entries and not protected:
        red.append(f"{PROTECTED} does not name {LIST}. Put it into files there, so that a new entry needs two pull requests")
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
            again.append((path, f"LOOK AGAIN: {place}, since {entry['look_again']}. {entry['owner']} answers for it"))
    return red, again


def plain(text):
    """The text as it may stand in the log. It can come from anywhere, and it brings no line, no colour and no command."""
    text = "".join(sign if sign.isprintable() else ascii(sign)[1:-1] for sign in text)
    return text.replace("##[", "## [").replace("::", ": :")  # GitHub takes both for the beginning of a command


def escaped(text, more=""):
    """The text in the form that GitHub wants inside of a command. There %0A is a line end."""
    return text.translate({ord(sign): f"%{ord(sign):02X}" for sign in "%\r\n" + more})


def main():
    (raw_list, raw_protected), raws, left, unread = look()
    places = {path: names_in(path, raw) for path, raw in raws.items()}
    entries, wrong_list = [], []
    try:
        entries = entries_of(raw_list)
    except ValueError as error:
        wrong_list = [f"{LIST} is not right: {error}"]
    red, again = judge(entries, places, is_protected(raw_protected), datetime.date.today())
    for sentence in wrong_list + red:
        print(plain(f"RED: {sentence}"))
    for path, sentence in again:
        print(plain(sentence))
        print(f"::warning file={escaped(path, ':,')}::{escaped(plain(sentence))}")  # this one stands at the pull request
    for entry in entries:
        print(plain(f"{entry['path']}: {', '.join(entry['names'])}, for: {entry['for']}, until {entry['ends']}"))
    if left:
        print("Not looked at:", ", ".join(f"{count} {what}" for what, count in sorted(left.items())))
    if unread:
        print(plain(f"Could not read, because of a zero byte or because it is no ordinary file: {', '.join(unread)}"))
    print(f"Looked at {len(places)} files. {sum(map(bool, places.values()))} of them name such a kind of key")
    return bool(wrong_list or red)


if __name__ == "__main__":
    sys.exit(main())
